"""Ask Codex for an account's live usage and remaining usage-limit resets.

Runs `codex app-server` over stdio in a temporary CODEX_HOME holding a copy of the account's
auth.json and sends one read-only request (`account/rateLimits/read`). It never sends
`account/rateLimitResetCredit/consume`, which would spend a reset.
"""

from __future__ import annotations

import json
import os
import select
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from .auth import read_bytes
from .store import AccountStore

TIMEOUT_SECONDS = 30.0


class ProbeError(Exception):
    pass


def to_rate_limits(snapshot: dict) -> dict:
    """App-server camelCase snapshot -> the rollout `rate_limits` shape used by limits.py."""

    def window(w: dict | None) -> dict | None:
        if not w:
            return None
        return {
            "used_percent": w.get("usedPercent"),
            "window_minutes": w.get("windowDurationMins"),
            "resets_at": w.get("resetsAt"),
        }

    return {
        "limit_id": snapshot.get("limitId"),
        "primary": window(snapshot.get("primary")),
        "secondary": window(snapshot.get("secondary")),
        "rate_limit_reached_type": snapshot.get("rateLimitReachedType"),
    }


def _request(codex_bin: str, home: Path, timeout: float) -> dict:
    messages = [
        {
            "id": 1,
            "method": "initialize",
            "params": {"clientInfo": {"name": "codex-rotate", "title": None, "version": "0.1.0"}},
        },
        {"method": "initialized"},
        {"id": 2, "method": "account/rateLimits/read", "params": {}},
    ]
    proc = subprocess.Popen(
        [codex_bin, "app-server"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env={**os.environ, "CODEX_HOME": str(home)},
        cwd=home,
    )
    assert proc.stdin and proc.stdout
    try:
        proc.stdin.write(b"".join(json.dumps(m).encode() + b"\n" for m in messages))
        proc.stdin.flush()
        fd, buffer, deadline = proc.stdout.fileno(), b"", time.monotonic() + timeout
        while (left := deadline - time.monotonic()) > 0:
            if not select.select([fd], [], [], left)[0]:
                break
            chunk = os.read(fd, 65536)
            if not chunk:
                raise ProbeError("codex app-server 提前結束")
            *lines, buffer = (buffer + chunk).split(b"\n")
            for raw in lines:
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if "error" in msg and msg.get("id") in (1, 2):
                    raise ProbeError(str(msg["error"].get("message"))[:200])
                if msg.get("id") == 2 and "result" in msg:
                    return msg["result"]
        raise ProbeError("查詢逾時")
    except BrokenPipeError as e:
        raise ProbeError("codex app-server 提前結束") from e
    finally:
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdin.close()
        proc.stdout.close()


def query(store: AccountStore, name: str, timeout: float = TIMEOUT_SECONDS) -> dict:
    """Return the raw `account/rateLimits/read` result and record the usage it reports."""
    raw = read_bytes(store.account_file(name))
    home = Path(tempfile.mkdtemp(prefix="probe-", dir=store.dir))
    try:
        (home / "config.toml").write_text('cli_auth_credentials_store = "file"\n')
        auth = home / "auth.json"
        auth.touch(mode=0o600)
        auth.write_bytes(raw)
        try:
            result = _request(store.paths.codex_bin, home, timeout)
        finally:
            # Codex may have rotated the refresh token; losing it would log the account out.
            store.save_refreshed(name, raw, read_bytes(auth))
    except OSError as e:
        raise ProbeError(str(e)) from e
    finally:
        shutil.rmtree(home, ignore_errors=True)
    by_id = result.get("rateLimitsByLimitId") or {}
    snapshot = by_id.get("codex") or result.get("rateLimits") or {}
    if snapshot.get("primary") or snapshot.get("secondary"):
        store.record_usage(name, to_rate_limits(snapshot))
    return result
