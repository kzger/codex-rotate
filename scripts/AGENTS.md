# scripts

## Purpose

- 需要真實 Codex 與帳號的手動驗證腳本；不屬於 pytest，不在 CI 執行

## Ownership

- `verify_subagent.py`：在 pty 中執行真實的 `codex --no-daemon`，要求建立一個 subagent，檢查未連 daemon、subagent 隸屬主對話、所有回合結束、所有對話使用目前 auth.json 的帳號

## Local Contracts

- 會消耗目前帳號少量額度，並在 Codex 歷史留下一筆測試對話；執行前需告知使用者
- 只讀取 `~/.codex`，不修改 auth.json 或 codex-rotate 的帳號資料
- 判斷 rollout 檔所屬對話時以檔案第一筆 `session_meta` 為準（subagent 檔案會內嵌上層對話的 meta）
- 退出碼 0 = 全部 PASS，1 = 有 FAIL

## Work Guidance

- 只用標準函式庫，以 `uv run scripts/<名稱>.py` 執行

## Verification

- `uv run ruff check .`；行為需以真實 Codex 手動執行確認

## Child DOX Index

- 無子文件
