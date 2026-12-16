"""Turns rollout events and terminal output into "switch account now" decisions."""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .limits import max_used
from .owner import ThreadOwner
from .sessions import Event, SessionMeta, meta_from_payload, read_meta, session_id_from_path
from .store import AccountStore

ANSI_RE = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")
LIMIT_TEXT_RE = re.compile(rb"hit your usage limit", re.IGNORECASE)
# A soft switch waits until the session has been idle this long after a turn ends.
IDLE_GRACE_SECONDS = 2.0
# How long to wait for Codex to log which process owns a thread before guessing from session ids.
OWNER_WAIT_SECONDS = 15.0
# With no account to switch to, look again this often (windows reset during long sessions).
RETRY_SECONDS = 60.0


@dataclass
class Decision:
    reason: str
    hard: bool  # True: the limit was already hit (the current turn failed)


class Monitor:
    def __init__(
        self,
        store: AccountStore,
        account: str | None,
        settings: dict,
        launch_cwd: str,
        session_id: str | None = None,
        require_turn_for_output: bool = True,
        clock: Callable[[], float] = time.time,
        owner: ThreadOwner | None = None,
    ):
        self.store = store
        self.account = account
        self.threshold = float(settings["threshold"])
        self.output_scan = bool(settings["output_scan"])
        self.launch_cwd = launch_cwd
        self.session_id = session_id
        self.require_turn_for_output = require_turn_for_output
        self.clock = clock
        self.owner = owner
        # Events of threads whose owner is not known yet: path -> (first seen, events).
        self.pending: dict[Path, tuple[float, list[Event]]] = {}
        self.files: dict[Path, SessionMeta] = {}
        # Rollout files (main thread and its subagents) with a turn in progress.
        self.active_turns: set[Path] = set()
        self.turn_seen = False
        self.idle_since = clock()
        self.soft: str | None = None
        self.hard: str | None = None
        self.suppressed_until = 0.0
        self.last_used: float | None = None
        self._tail = b""

    @property
    def busy(self) -> bool:
        return bool(self.active_turns)

    def _meta(self, path: Path) -> SessionMeta:
        meta = self.files.get(path)
        if meta is None:  # file existed before launch (e.g. a resumed session)
            meta = read_meta(path)
            if meta is None:
                sid = session_id_from_path(path) or ""
                meta = SessionMeta(id=sid, root=sid, cwd=None, subagent=False)
            self.files[path] = meta
        return meta

    def _is_ours(self, path: Path, waited: float) -> bool | None:
        """Does this rollout belong to the Codex we launched? None: ask again later.

        Other Codex processes write to the same sessions directory, usually on another account;
        their usage must never be attributed to ours.
        """
        meta = self._meta(path)
        if self.session_id and self.session_id in (meta.id, meta.root):
            return True
        if self.owner and self.owner.available:
            verdict = self.owner(meta.id)
            if verdict is not None:
                return verdict
            if waited < OWNER_WAIT_SECONDS:
                return None
        # No process information: adopt the first session in our directory, then stick to it.
        return self.session_id is None and meta.cwd in (None, self.launch_cwd)

    def feed(self, events: list[Event], final: bool = False) -> None:
        """Apply new rollout events. `final`: Codex has exited, do not wait for ownership."""
        now = self.clock()
        for ev in events:
            # A subagent rollout also embeds its parent's session_meta after its own;
            # the first one in a file describes that file's thread.
            if ev.kind == "session_meta" and ev.path not in self.files:
                self.files[ev.path] = meta_from_payload(ev.payload)
            self.pending.setdefault(ev.path, (now, []))[1].append(ev)
        for path, (since, queued) in list(self.pending.items()):
            ours = self._is_ours(path, OWNER_WAIT_SECONDS if final else now - since)
            if ours is None:
                continue
            del self.pending[path]
            if ours:
                self._adopt(path, queued)
                for ev in queued:
                    self._apply(ev)

    def _adopt(self, path: Path, events: list[Event]) -> None:
        """Keep session_id on the main thread in use (it changes on /new, /resume, /fork)."""
        meta = self._meta(path)
        if not meta.subagent:
            if any(ev.kind in ("session_meta", "task_started") for ev in events):
                self.session_id = meta.id
        elif self.session_id is None:
            self.session_id = meta.root

    def _apply(self, ev: Event) -> None:
        if ev.kind == "token_count":
            self._on_rate_limits(ev.payload.get("rate_limits"))
        elif ev.kind == "task_started":
            self.active_turns.add(ev.path)
            self.turn_seen = True
        elif ev.kind in ("task_complete", "turn_aborted"):
            error = ev.payload.get("error")
            if isinstance(error, dict) and error.get("codex_error_info") == "usage_limit_exceeded":
                self._set_hard("Codex 回報 usage_limit_exceeded")
            if ev.path in self.active_turns:
                self.active_turns.discard(ev.path)
                if not self.active_turns:
                    self.idle_since = self.clock()

    def _set_hard(self, reason: str) -> None:
        if not self.hard:
            self.hard = reason
            self.suppressed_until = 0.0  # worth an immediate look even after a soft miss

    def suppress(self) -> None:
        """No account to switch to: stay, and reconsider later."""
        self.suppressed_until = self.clock() + RETRY_SECONDS

    def _on_rate_limits(self, rl: object) -> None:
        if not isinstance(rl, dict):
            return
        main_limit = rl.get("limit_id") in (None, "codex")
        if self.account and main_limit:
            self.store.record_usage(self.account, rl, self.clock())
        used = max_used(rl)
        self.last_used = used
        if rl.get("rate_limit_reached_type"):
            self._set_hard(f"已達用量上限（{rl['rate_limit_reached_type']}）")
        elif not main_limit:
            return
        elif used >= self.threshold:
            self.soft = f"用量 {used:.0f}% ≥ 門檻 {self.threshold:.0f}%"
        elif rl.get("primary") or rl.get("secondary"):
            self.soft = self.hard = None  # our own window has reset

    def feed_output(self, data: bytes) -> None:
        if not self.output_scan:
            return
        text = ANSI_RE.sub(b"", self._tail + data)
        # History replayed on resume can contain the message; only trust it after a new turn.
        if LIMIT_TEXT_RE.search(text) and (self.turn_seen or not self.require_turn_for_output):
            self._set_hard("畫面出現 usage limit 訊息")
        self._tail = text[-256:]

    def decision(self) -> Decision | None:
        if self.clock() < self.suppressed_until:
            return None
        if self.hard:
            return Decision(self.hard, True)
        if self.soft and not self.busy and self.clock() - self.idle_since >= IDLE_GRACE_SECONDS:
            return Decision(self.soft, False)
        return None
