# tests

## Purpose

- codex_rotate 的 pytest 測試

## Ownership

- `conftest.py`：`make_auth()` 產生假 ChatGPT auth.json；`paths`／`store` fixture 把所有路徑隔離在 tmp_path
- `fake_codex.py`：假 codex 執行檔；寫出與 Codex 相同格式的 rollout，`FAKE_CODEX_EXHAUSTED` 列出的使用者會撞上限，每次呼叫記錄到 `$CODEX_HOME/calls.jsonl`
- `test_limits.py`、`test_store.py`、`test_monitor.py`、`test_exec.py`

## Local Contracts

- 測試絕不讀寫真實的 `~/.codex` 或 `~/.codex-accounts`；一律經由 fixture
- `fake_codex.py` 的 rollout 格式需與 `src/codex_rotate/AGENTS.md` 列出的 Codex 格式一致

## Work Guidance

## Verification

- `uv run pytest`

## Child DOX Index

- 無子文件
