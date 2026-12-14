import base64
import json
import sys
from pathlib import Path

import pytest

from codex_rotate.paths import Paths
from codex_rotate.store import AccountStore


def make_auth(user: str, account: str = "acct-1", refresh: str = "r0") -> bytes:
    """Build a fake ChatGPT-mode auth.json for `user`."""
    claims = {
        "email": f"{user}@example.com",
        "sub": f"sub-{user}",
        "https://api.openai.com/auth": {
            "chatgpt_user_id": f"user-{user}",
            "chatgpt_account_id": account,
            "chatgpt_plan_type": "plus",
        },
    }
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    auth = {
        "auth_mode": "chatgpt",
        "OPENAI_API_KEY": None,
        "tokens": {
            "id_token": f"h.{body}.s",
            "access_token": "a",
            "refresh_token": refresh,
            "account_id": account,
        },
    }
    return json.dumps(auth).encode()


FAKE_CODEX = Path(__file__).parent / "fake_codex.py"


@pytest.fixture
def paths(tmp_path, monkeypatch) -> Paths:
    codex_home = tmp_path / "codex"
    (codex_home / "sessions").mkdir(parents=True)
    wrapper = tmp_path / "codex-bin"
    wrapper.write_text(f'#!/bin/sh\nexec {sys.executable} {FAKE_CODEX} "$@"\n')
    wrapper.chmod(0o755)
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    return Paths(codex_home=codex_home, store_dir=tmp_path / "accounts", codex_bin=str(wrapper))


@pytest.fixture
def store(paths) -> AccountStore:
    return AccountStore(paths)
