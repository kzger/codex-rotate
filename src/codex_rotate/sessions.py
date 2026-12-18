"""Incremental reader for Codex rollout files (~/.codex/sessions/**/rollout-*.jsonl).

Only lines appended after the watcher was created are reported, so history is never replayed.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

UUID_RE = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl$")


@dataclass
class Event:
    path: Path
    kind: str  # payload type for event_msg lines, otherwise the line type (e.g. session_meta)
    payload: dict


@dataclass
class SessionMeta:
    id: str
    root: str  # top-level thread id (parent for subagent threads)
    cwd: str | None
    subagent: bool


def meta_from_payload(payload: dict) -> SessionMeta:
    sid = payload.get("id") or ""
    subagent = payload.get("thread_source") == "subagent" or bool(payload.get("parent_thread_id"))
    root = (payload.get("parent_thread_id") or sid) if subagent else sid
    return SessionMeta(id=sid, root=root, cwd=payload.get("cwd"), subagent=subagent)


def session_id_from_path(path: Path) -> str | None:
    m = UUID_RE.search(path.name)
    return m.group(1) if m else None


def read_meta(path: Path) -> SessionMeta | None:
    """The thread's own session_meta: the first line of its rollout."""
    try:
        with open(path, "rb") as f:
            obj = json.loads(f.readline())
        if obj.get("type") == "session_meta" and isinstance(obj.get("payload"), dict):
            return meta_from_payload(obj["payload"])
    except (OSError, ValueError, AttributeError):
        pass
    return None


def stopped_by_limit(sessions_dir: Path, session_id: str) -> bool:
    """Did the last turn of this session end because the account ran out of usage?"""
    # A resumed thread may continue in another file: rollout-<ts>-<session>_<segment>.jsonl
    paths = [
        p
        for p in sessions_dir.rglob(f"rollout-*{session_id}*.jsonl")
        if (meta := read_meta(p)) is None or meta.id == session_id
    ]
    if not paths:
        return False
    stopped = False
    try:
        with open(max(paths, key=lambda p: p.stat().st_mtime), "rb") as f:
            for raw in f:
                if b'"task_' not in raw and b'"turn_aborted"' not in raw:
                    continue
                try:
                    obj = json.loads(raw)
                except ValueError:
                    continue
                payload = obj.get("payload")
                if obj.get("type") != "event_msg" or not isinstance(payload, dict):
                    continue
                if payload.get("type") in ("task_started", "task_complete", "turn_aborted"):
                    error = payload.get("error")
                    stopped = (
                        isinstance(error, dict) and error.get("codex_error_info") == "usage_limit_exceeded"
                    )
    except OSError:
        return False
    return stopped


@dataclass
class RolloutWatcher:
    sessions_dir: Path
    scan_interval: float = 1.0
    offsets: dict[Path, int] = field(default_factory=dict)
    new_files: set[Path] = field(default_factory=set)
    _partial: dict[Path, bytes] = field(default_factory=dict)
    _last_scan: float = 0.0

    def __post_init__(self) -> None:
        for path, size in self._scan().items():
            self.offsets[path] = size

    def _scan(self) -> dict[Path, int]:
        found: dict[Path, int] = {}
        if not self.sessions_dir.is_dir():
            return found
        for path in self.sessions_dir.rglob("rollout-*.jsonl"):
            try:
                found[path] = path.stat().st_size
            except OSError:
                continue
        return found

    def poll(self, force: bool = False) -> list[Event]:
        now = time.monotonic()
        if not force and now - self._last_scan < self.scan_interval:
            return []
        self._last_scan = now
        events: list[Event] = []
        for path, size in self._scan().items():
            if path not in self.offsets:
                self.offsets[path] = 0
                self.new_files.add(path)
            if size < self.offsets[path]:  # truncated or replaced
                self.offsets[path] = 0
                self._partial.pop(path, None)
            if size > self.offsets[path]:
                events.extend(self._read(path))
        return events

    def _read(self, path: Path) -> list[Event]:
        try:
            with open(path, "rb") as f:
                f.seek(self.offsets[path])
                chunk = f.read()
        except OSError:
            return []
        self.offsets[path] += len(chunk)
        data = self._partial.pop(path, b"") + chunk
        lines = data.split(b"\n")
        if lines[-1]:
            self._partial[path] = lines[-1]
        events = []
        for line in lines[:-1]:
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            payload = obj.get("payload")
            if not isinstance(payload, dict):
                continue
            kind = payload.get("type") if obj.get("type") == "event_msg" else obj.get("type")
            if kind:
                events.append(Event(path=path, kind=kind, payload=payload))
        return events
