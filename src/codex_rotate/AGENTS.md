# codex_rotate 套件

## Purpose

- codex-rotate 的全部程式碼：帳號儲存、用量判斷、rollout 監測、Codex 監管執行、CLI

## Ownership

- `paths.py`：路徑與環境變數（`CODEX_HOME`、`CODEX_ROTATE_HOME`、`CODEX_ROTATE_CODEX_BIN`）
- `auth.py`：解析 auth.json 身分（`Identity.key = chatgpt_user_id:account_id`）、0600 原子寫入
- `store.py`：`~/.codex-accounts/` 的帳號檔、`state.json`、`rotate.log`；只有 `activate()` 與 `save_refreshed()` 會寫入 live auth.json
- `limits.py`：用量計算與 `choose_next()` 選帳號規則（純函式）
- `sessions.py`：`RolloutWatcher` 只回報啟動後新增的 rollout 行
- `monitor.py`：事件 → `Decision`（soft／hard）；軟觸發要等主對話與所有 subagent 的回合都結束（`active_turns` 逐一追蹤）
- `owner.py`：`ThreadOwner` 唯讀查詢 Codex log DB，判斷 thread 是否屬於我們啟動的行程
- `probe.py`：在暫存 CODEX_HOME 以 `codex app-server`（stdio）送出唯讀的 `account/rateLimits/read`，取得即時用量與 `rateLimitResetCredits`；不得呼叫 `account/rateLimitResetCredit/consume`（會用掉重置次數）。查詢中若 token 被更新，由 `store.save_refreshed()` 存回
- `runner.py`：`Rotator` 的 pty 互動模式與 exec 模式、切換流程；`launch_argv()` 組第一次啟動的指令列、`interactive_argv()` 組切換後的 `resume <id>`
- `codexargs.py`：解析 `run` 之後的原版 codex 指令列（`resume`/`fork`/選項/提示詞），非 TUI 子指令標為 passthrough；codex 新增帶值選項或子指令時要更新 `VALUE_OPTIONS`/`OTHER_SUBCOMMANDS`
- `wizard.py`：`config` 的逐項引導；新增設定時要同步更新 `QUESTIONS`
- `cli.py`：argparse 指令；`run` 不經 argparse，整段交給 `codexargs.parse`；其他指令 `--` 之後的參數原樣傳給 codex

## Local Contracts

- 切換前必須先把 live auth.json 存回所屬帳號檔（Codex 會輪替 refresh token），再寫入新帳號；不屬於任何已登記帳號的 live auth.json 先備份到 `backup/`
- `sessions/` 由所有 Codex 行程共用，各行程可能使用不同帳號；未確認歸屬的 rollout 事件不得計入用量或觸發切換
- 帳號檔以原始 bytes 複製，不重新序列化
- 依賴的 Codex 0.177.x 格式（升級 Codex 後需重新確認）：
  - rollout 路徑 `sessions/**/rollout-*.jsonl`，檔名結尾 UUID 等於 `session_meta.payload.id`
  - `event_msg` 的 `token_count.rate_limits`：`primary`/`secondary` 的 `used_percent`、`resets_at`，以及 `rate_limit_reached_type`、`limit_id`
  - 回合事件 `task_started`、`task_complete`、`turn_aborted`
  - subagent 的 `session_meta` 帶 `thread_source: "subagent"` 與 `parent_thread_id`；subagent rollout 在自己的 meta 之後會內嵌上層對話的 meta，以檔案第一筆為準
  - `thread_source: "guardian_review"`（自動審核）同樣帶 `parent_thread_id`，與 subagent 一樣歸到上層對話
  - `codex resume` 會接著寫入舊 rollout 檔、不會再寫 `session_meta`，session id 由檔名取得
  - 額度用完時回合以 `task_complete.error.codex_error_info = "usage_limit_exceeded"` 結束（所有方案）；team 方案另附 `limit_id: "premium"`、視窗為 null 的 `rate_limits`
  - `$CODEX_HOME/logs_<n>.sqlite` 的 `logs(ts, thread_id, process_uuid)`，`process_uuid` 為 `pid:<pid>:<uuid>`；讀不到時退回以 session id 與 cwd 判斷
  - TUI 預設連共用 app-server daemon，daemon 只在啟動時讀 auth.json；`run` 啟動的 TUI 必須帶 `--no-daemon`（設定 `no_daemon`），否則切換不生效。`codex exec` 不經過 daemon
  - 指令 `codex [--no-daemon]`、`codex resume [--no-daemon] [OPTIONS] <ID> [PROMPT]`、`codex exec [OPTIONS] resume <ID> [PROMPT]`、`codex login [--device-auth]`
- `add` 在暫時的 CODEX_HOME 登入，並寫入 `cli_auth_credentials_store = "file"` 確保產生 auth.json
- 使用者可見訊息為繁體中文；程式碼與註解為英文

## Work Guidance

- 不要從終端機畫面文字判斷額度用完：resume 會重播歷史，對話內容也可能含有相同文字，曾造成誤切與帳號被誤標為用完
- 執行期只用標準函式庫
- 互動模式的 stdout 在 raw mode；Codex 執行中不要寫入終端機，改寫 `rotate.log`

## Verification

- `uv run pytest`（`tests/`）
- pty 互動模式沒有自動化測試；修改 `runner.py` 互動流程後，用假 codex 在 `script -qec` 下手動驗證

## Child DOX Index

- 無子文件
