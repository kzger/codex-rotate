"""Account store: saved auth.json copies, state.json, and swapping the live auth.json."""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import time
from collections.abc import Iterator
from pathlib import Path

from . import limits
from .auth import AuthError, Identity, identity_of, read_bytes, write_private_atomic
from .paths import Paths

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$")

DEFAULT_SETTINGS: dict = {
    "threshold": 95.0,
    "auto_continue": False,
    "continue_prompt": "剛才因用量限制中斷，請繼續完成未完成的工作。",
    "on_all_exhausted": "stay",  # stay | wait
    "no_daemon": True,
}
SETTING_TYPES = {
    "threshold": float,
    "auto_continue": bool,
    "continue_prompt": str,
    "on_all_exhausted": str,
    "no_daemon": bool,
}


class StoreError(Exception):
    pass


def parse_setting(key: str, value: str):
    if key not in SETTING_TYPES:
        raise StoreError(f"未知的設定：{key}（可用：{', '.join(SETTING_TYPES)}）")
    kind = SETTING_TYPES[key]
    if kind is bool:
        if value.lower() in ("1", "true", "y", "yes", "on"):
            return True
        if value.lower() in ("0", "false", "n", "no", "off"):
            return False
        raise StoreError(f"{key} 需要 true/false 或 y/n")
    if kind is float:
        try:
            v = float(value)
        except ValueError:
            raise StoreError(f"{key} 需要數字") from None
        if not 0 < v <= 100:
            raise StoreError("threshold 需介於 0 與 100 之間")
        return v
    if key == "on_all_exhausted" and value not in ("stay", "wait"):
        raise StoreError("on_all_exhausted 只能是 stay 或 wait")
    return value


class AccountStore:
    def __init__(self, paths: Paths):
        self.paths = paths
        self.dir = paths.store_dir

    # ---- files -------------------------------------------------------------

    @property
    def state_path(self) -> Path:
        return self.dir / "state.json"

    @property
    def log_path(self) -> Path:
        return self.dir / "rotate.log"

    def account_file(self, name: str) -> Path:
        return self.dir / f"{name}.json"

    def ensure_dir(self) -> None:
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.dir, 0o700)

    @contextlib.contextmanager
    def lock(self) -> Iterator[None]:
        self.ensure_dir()
        with open(self.dir / ".lock", "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    def log(self, message: str) -> None:
        self.ensure_dir()
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(self.log_path, "a") as f:
            f.write(f"{stamp} {message}\n")

    # ---- state ---------------------------------------------------------------

    def load_state(self) -> dict:
        if not self.state_path.exists():
            return {"version": 1, "active": None, "settings": dict(DEFAULT_SETTINGS), "accounts": {}}
        state = json.loads(self.state_path.read_text())
        state["settings"] = {
            k: state.get("settings", {}).get(k, default) for k, default in DEFAULT_SETTINGS.items()
        }
        state.setdefault("accounts", {})
        state.setdefault("active", None)
        return state

    def save_state(self, state: dict) -> None:
        self.ensure_dir()
        data = json.dumps(state, indent=2, ensure_ascii=False).encode()
        write_private_atomic(self.state_path, data)

    def settings(self) -> dict:
        return self.load_state()["settings"]

    def set_setting(self, key: str, raw_value: str) -> None:
        value = parse_setting(key, raw_value)
        with self.lock():
            state = self.load_state()
            state["settings"][key] = value
            self.save_state(state)

    def usages(self) -> dict[str, dict | None]:
        return {n: a.get("usage") for n, a in self.load_state()["accounts"].items()}

    @staticmethod
    def find_by_identity(state: dict, ident: Identity) -> str | None:
        for name, acc in state["accounts"].items():
            if acc.get("identity") == ident.key:
                return name
        return None

    # ---- registration --------------------------------------------------------

    def register(self, name: str, raw: bytes) -> tuple[str, bool]:
        """Save auth bytes under `name`. Returns (name actually used, created?).

        If the same account is already registered under another name, that entry is refreshed.
        """
        if not NAME_RE.match(name):
            raise StoreError("名稱只能用英數字、_ . -，最長 32 字元")
        ident = identity_of(raw)
        with self.lock():
            state = self.load_state()
            existing = self.find_by_identity(state, ident)
            if existing is None and name in state["accounts"]:
                raise StoreError(f"名稱 {name} 已被另一個帳號使用")
            target = existing or name
            write_private_atomic(self.account_file(target), raw)
            entry = state["accounts"].setdefault(target, {"added_at": time.time(), "usage": None})
            entry.update(identity=ident.key, email=ident.email, plan=ident.plan)
            self.save_state(state)
        self.log(f"register {target} ({ident.email})")
        return target, existing is None

    def remove(self, name: str) -> None:
        with self.lock():
            state = self.load_state()
            if name not in state["accounts"]:
                raise StoreError(f"沒有名為 {name} 的帳號")
            del state["accounts"][name]
            if state.get("active") == name:
                state["active"] = None
            self.save_state(state)
            with contextlib.suppress(FileNotFoundError):
                self.account_file(name).unlink()
        self.log(f"remove {name}")

    # ---- live auth.json ------------------------------------------------------

    def current(self) -> str | None:
        """Registered name of the account in the live auth.json, if any."""
        try:
            ident = identity_of(read_bytes(self.paths.live_auth))
        except AuthError:
            return None
        return self.find_by_identity(self.load_state(), ident)

    def _sync_live_locked(self, state: dict) -> str | None:
        """Copy live auth.json back into its account file (Codex rotates refresh tokens)."""
        try:
            raw = read_bytes(self.paths.live_auth)
            ident = identity_of(raw)
        except AuthError:
            return None
        name = self.find_by_identity(state, ident)
        if name is None:
            return None
        path = self.account_file(name)
        if not path.exists() or path.read_bytes() != raw:
            write_private_atomic(path, raw)
        return name

    def sync_live(self) -> str | None:
        with self.lock():
            return self._sync_live_locked(self.load_state())

    def _backup_unregistered(self, state: dict) -> Path | None:
        """Keep a copy of a live auth.json that belongs to no registered account."""
        try:
            raw = read_bytes(self.paths.live_auth)
        except AuthError:
            return None
        try:
            if self.find_by_identity(state, identity_of(raw)):
                return None
        except AuthError:
            pass
        backup = self.dir / "backup" / f"auth-{time.strftime('%Y%m%d-%H%M%S')}.json"
        backup.parent.mkdir(mode=0o700, exist_ok=True)
        write_private_atomic(backup, raw)
        return backup

    @contextlib.contextmanager
    def _codex_auth_lock(self, timeout: float = 5.0) -> Iterator[None]:
        """Best-effort cooperation with Codex's own auth.json.lock."""
        lock_path = self.paths.live_auth_lock
        if not lock_path.exists():
            yield
            return
        with open(lock_path, "a") as f:
            deadline = time.monotonic() + timeout
            locked = False
            while True:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = True
                    break
                except BlockingIOError:
                    if time.monotonic() > deadline:
                        break
                    time.sleep(0.1)
            try:
                yield
            finally:
                if locked:
                    fcntl.flock(f, fcntl.LOCK_UN)

    def activate(self, name: str) -> None:
        """Make `name` the live account: save the outgoing account's tokens, then swap."""
        with self.lock():
            state = self.load_state()
            if name not in state["accounts"]:
                raise StoreError(f"沒有名為 {name} 的帳號")
            raw = read_bytes(self.account_file(name))
            with self._codex_auth_lock():
                previous = self._sync_live_locked(state)
                backup = self._backup_unregistered(state)
                write_private_atomic(self.paths.live_auth, raw)
            state["active"] = name
            self.save_state(state)
        if backup:
            self.log(f"backup unregistered auth.json -> {backup}")
        self.log(f"activate {previous or '?'} -> {name}")

    def save_refreshed(self, name: str, before: bytes, after: bytes) -> None:
        """Store tokens that Codex refreshed in an isolated copy of `name`'s auth.json.

        Files that no longer hold `before` were updated by someone else and are left alone.
        """
        if after == before:
            return
        with self.lock():
            if identity_of(after).key != self.load_state()["accounts"].get(name, {}).get("identity"):
                return
            with self._codex_auth_lock():
                for path in (self.account_file(name), self.paths.live_auth):
                    if path.exists() and path.read_bytes() == before:
                        write_private_atomic(path, after)

    # ---- usage -----------------------------------------------------------------

    def record_usage(self, name: str, rate_limits: dict, now: float | None = None) -> None:
        now = time.time() if now is None else now
        with self.lock():
            state = self.load_state()
            if name in state["accounts"]:
                state["accounts"][name]["usage"] = limits.usage_from_rate_limits(rate_limits, now)
                self.save_state(state)

    def mark_exhausted(self, name: str, now: float | None = None) -> None:
        now = time.time() if now is None else now
        with self.lock():
            state = self.load_state()
            if name in state["accounts"]:
                acc = state["accounts"][name]
                acc["usage"] = limits.mark_exhausted(acc.get("usage"), now)
                self.save_state(state)
