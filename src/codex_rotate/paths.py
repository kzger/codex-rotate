"""Filesystem locations used by codex-rotate, overridable through environment variables."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Paths:
    codex_home: Path
    store_dir: Path
    codex_bin: str

    @property
    def live_auth(self) -> Path:
        return self.codex_home / "auth.json"

    @property
    def live_auth_lock(self) -> Path:
        return self.codex_home / "auth.json.lock"

    @property
    def sessions_dir(self) -> Path:
        return self.codex_home / "sessions"


def default_paths() -> Paths:
    codex_home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
    store_dir = Path(os.environ.get("CODEX_ROTATE_HOME") or Path.home() / ".codex-accounts").expanduser()
    codex_bin = os.environ.get("CODEX_ROTATE_CODEX_BIN") or shutil.which("codex") or "codex"
    return Paths(codex_home=codex_home, store_dir=store_dir, codex_bin=codex_bin)
