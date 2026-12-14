"""Reading Codex auth.json files and writing credential files safely.

auth.json bytes are copied verbatim; we only parse them to learn which account they hold.
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path


class AuthError(Exception):
    pass


@dataclass(frozen=True)
class Identity:
    user_id: str
    account_id: str
    email: str | None
    plan: str | None

    @property
    def key(self) -> str:
        return f"{self.user_id}:{self.account_id}"


def _jwt_claims(token: str) -> dict:
    try:
        payload = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError) as e:
        raise AuthError(f"無法解析 id_token：{e}") from e


def parse_auth(raw: bytes) -> dict:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise AuthError(f"auth.json 不是有效的 JSON：{e}") from e
    if not isinstance(data, dict):
        raise AuthError("auth.json 格式不正確")
    return data


def identity_of(raw: bytes) -> Identity:
    auth = parse_auth(raw)
    tokens = auth.get("tokens") or {}
    id_token = tokens.get("id_token")
    if not id_token:
        raise AuthError("auth.json 沒有 ChatGPT 登入資訊（可能是 API key 模式），不支援輪換")
    claims = _jwt_claims(id_token)
    oa = claims.get("https://api.openai.com/auth") or {}
    user_id = oa.get("chatgpt_user_id") or oa.get("user_id") or claims.get("sub")
    account_id = tokens.get("account_id") or oa.get("chatgpt_account_id")
    if not user_id or not account_id:
        raise AuthError("auth.json 缺少 user_id 或 account_id")
    return Identity(
        user_id=user_id,
        account_id=account_id,
        email=claims.get("email"),
        plan=oa.get("chatgpt_plan_type"),
    )


def read_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError as e:
        raise AuthError(f"找不到 {path}") from e


def write_private_atomic(path: Path, data: bytes) -> None:
    """Write data to path with mode 0600 via temp file + rename, so readers never see half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise
