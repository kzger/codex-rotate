"""Decide whether a Codex thread runs in the process we launched.

Rollout files do not name their process, but Codex logs every thread with
`process_uuid = "pid:<pid>:<uuid>"` in $CODEX_HOME/logs_<n>.sqlite. Read-only, best effort:
any problem yields None ("unknown") and the caller falls back to session ids.
"""

from __future__ import annotations

import contextlib
import sqlite3
from pathlib import Path


def _parent_pid(pid: int) -> int | None:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        return int(stat.rsplit(")", 1)[1].split()[1])
    except (OSError, ValueError, IndexError):
        return None


class ThreadOwner:
    def __init__(self, codex_home: Path, pid: int, since: float):
        self.codex_home = codex_home
        self.pid = pid
        self.since = int(since)
        self._family: dict[int, bool] = {pid: True}

    def _database(self) -> Path | None:
        found = [p for p in self.codex_home.glob("logs_*.sqlite") if p.stem[5:].isdigit()]
        return max(found, key=lambda p: int(p.stem[5:]), default=None)

    @property
    def available(self) -> bool:
        return self._database() is not None

    def _is_ours(self, pid: int) -> bool:
        """True for our process and its descendants (codex may be a launcher script)."""
        if pid not in self._family:
            seen: set[int] = set()
            cur: int | None = pid
            while cur and cur > 1 and cur != self.pid and cur not in seen:
                seen.add(cur)
                cur = _parent_pid(cur)
            self._family[pid] = cur == self.pid
        return self._family[pid]

    def __call__(self, thread_id: str) -> bool | None:
        """True: our process; False: only other processes; None: not logged yet or unreadable."""
        db = self._database()
        if db is None:
            return None
        try:
            with contextlib.closing(sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True, timeout=0.2)) as c:
                rows = c.execute(
                    "SELECT DISTINCT process_uuid FROM logs WHERE thread_id = ? AND ts >= ?",
                    (thread_id, self.since),
                ).fetchall()
        except sqlite3.Error:
            return None
        pids = []
        for (value,) in rows:
            parts = str(value).split(":")
            if len(parts) >= 2 and parts[0] == "pid" and parts[1].isdigit():
                pids.append(int(parts[1]))
        return any(self._is_ours(p) for p in pids) if pids else None
