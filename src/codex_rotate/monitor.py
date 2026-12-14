"""Turns rollout events and terminal output into "switch account now" decisions."""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .limits import max_used
from .sessions import Event, SessionMeta, meta_from_payload, session_id_from_path
from .store import AccountStore

ANSI_RE = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")
LIMIT_TEXT_RE = re.compile(rb"hit your usage limit", re.IGNORECASE)
# A soft switch waits until the session has been idle this long after a turn ends.
IDLE_GRACE_SECONDS = 2.0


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
    ):
        self.store = store
        self.account = account
        self.threshold = float(settings["threshold"])
        self.output_scan = bool(settings["output_scan"])
        self.launch_cwd = launch_cwd
        self.session_id = session_id
        self.require_turn_for_output = require_turn_for_output
        self.clock = clock
        self.files: dict[Path, SessionMeta] = {}
        # Rollout files (main thread and its subagents) with a turn in progress.
        self.active_turns: set[Path] = set()
        self.turn_seen = False
        self.idle_since = clock()
        self.soft: str | None = None
        self.hard: str | None = None
        self.suppressed = False
        self.last_used: float | None = None
        self._tail = b""

    @property
    def busy(self) -> bool:
        return bool(self.active_turns)

    def _meta(self, path: Path) -> SessionMeta:
        meta = self.files.get(path)
        if meta is None:  # file existed before launch (e.g. a resumed session)
            sid = session_id_from_path(path) or ""
            meta = SessionMeta(id=sid, root=sid, cwd=None, subagent=False)
        return meta

    def _is_ours(self, path: Path) -> bool:
        meta = self._meta(path)
        if self.session_id is None:
            self.session_id = meta.root
        return meta.root == self.session_id

    def feed(self, events: list[Event]) -> None:
        for ev in events:
            if ev.kind == "session_meta":
                # A subagent rollout also embeds its parent's session_meta after its own;
                # the first one in a file describes that file's thread.
                if ev.path in self.files:
                    continue
                meta = meta_from_payload(ev.payload)
                self.files[ev.path] = meta
                if not meta.subagent and meta.cwd == self.launch_cwd:
                    self.session_id = meta.id
            elif ev.kind == "token_count":
                self._on_rate_limits(ev.payload.get("rate_limits"))
            elif ev.kind == "task_started":
                if self._is_ours(ev.path):
                    self.active_turns.add(ev.path)
                    self.turn_seen = True
            elif ev.kind in ("task_complete", "turn_aborted"):
                if self._is_ours(ev.path) and ev.path in self.active_turns:
                    self.active_turns.discard(ev.path)
                    if not self.active_turns:
                        self.idle_since = self.clock()

    def _on_rate_limits(self, rl: object) -> None:
        if not isinstance(rl, dict):
            return
        if self.account and rl.get("limit_id") in (None, "codex"):
            self.store.record_usage(self.account, rl, self.clock())
        used = max_used(rl)
        self.last_used = used
        if rl.get("rate_limit_reached_type"):
            self.hard = f"已達用量上限（{rl['rate_limit_reached_type']}）"
        elif used >= self.threshold:
            self.soft = f"用量 {used:.0f}% ≥ 門檻 {self.threshold:.0f}%"

    def feed_output(self, data: bytes) -> None:
        if not self.output_scan:
            return
        text = ANSI_RE.sub(b"", self._tail + data)
        # History replayed on resume can contain the message; only trust it after a new turn.
        if LIMIT_TEXT_RE.search(text) and (self.turn_seen or not self.require_turn_for_output):
            self.hard = "畫面出現 usage limit 訊息"
        self._tail = text[-256:]

    def decision(self) -> Decision | None:
        if self.suppressed:
            return None
        if self.hard:
            return Decision(self.hard, True)
        if self.soft and not self.busy and self.clock() - self.idle_since >= IDLE_GRACE_SECONDS:
            return Decision(self.soft, False)
        return None
