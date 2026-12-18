# codex-rotate

Codex CLI 的帳號輪換工具：監測 ChatGPT 帳號的 Codex 用量，快用完或已用完時自動切換到另一個帳號，並用 `codex resume` 接回同一段對話（含 subagent）。

> 多帳號輪換以規避用量限制可能違反 OpenAI 使用條款，風險由使用者自行承擔。

- 依 Codex CLI 0.177.x 開發，在 Linux 上實測；需要 pty／termios，不支援 Windows
- 執行期只用 Python 標準函式庫；帳號資料只存在本機。本工具不直接呼叫外部 API；`resets` 透過官方 `codex app-server` 查詢

## 安裝

需要 [uv](https://docs.astral.sh/uv/)、Python ≥ 3.11，以及已安裝的 Codex CLI。

```bash
git clone https://github.com/kzger/codex-rotate.git ~/codex-rotate
cd ~/codex-rotate
uv tool install --editable .     # 安裝 codex-rotate 指令到 ~/.local/bin
```

`--editable` 讓程式碼修改（含 `git pull`）立即生效；移除用 `uv tool uninstall codex-rotate`。

## 登記帳號

```bash
codex-rotate import acc1              # 把目前 ~/.codex/auth.json 登記為 acc1
codex-rotate add acc2                 # 在暫時的 CODEX_HOME 登入新帳號（不影響執行中的 Codex）
codex-rotate add acc3 --device-auth   # 無瀏覽器環境改用裝置碼
codex-rotate list                     # 查看帳號、用量與重置時間
```

- 同一帳號重複登記時會更新既有項目
- 同一 Team workspace 的不同使用者視為不同帳號（以 `chatgpt_user_id` + `account_id` 辨識）
- 用量欄要等該帳號在 `codex-rotate run` 下跑過一輪對話後才會有數字

## 使用

用 `codex-rotate run` 取代 `codex`，後面接的參數和原版 codex 一模一樣：

| 原本 | 改成 |
|---|---|
| `codex` | `codex-rotate run` |
| `codex resume`（選單） | `codex-rotate run resume` |
| `codex resume --last` / `codex resume <id>` | `codex-rotate run resume --last` / `codex-rotate run resume <id>` |
| `codex fork ...` | `codex-rotate run fork ...` |
| `codex -m X "修好測試"` | `codex-rotate run -m X "修好測試"` |
| `codex exec "..."` | `codex-rotate exec "..."`（額度用完時換帳號並 `exec resume` 重試） |

- 選項（`-m`、`-c`、`-s`、`--search` 等）會在每次切換後的 `codex resume <id>` 中重複使用；`--last`、`--all` 這類只用來挑 session 的選項不會。
- 從選單接續時，codex-rotate 會從第一個新回合的 rollout 檔認出是哪個 session，切換後直接 `resume <id>` 接回去。
- 其他子指令（`login`、`exec`、`mcp`、`--help`、`--version` 等）會原樣交給 codex，不做監測。
- 舊寫法 `run --last`、`run --resume <id>`、`run --prompt "..."`、`run -- <codex 選項>` 仍可使用。

想照舊輸入 `codex`，可加 alias（需要原版時用 `command codex`）：

```bash
echo "alias codex='codex-rotate run'" >> ~/.bashrc && source ~/.bashrc
```

alias 只對**之後新開**或已執行 `source ~/.bashrc` 的 shell 生效。用 `type codex` 確認：應顯示 `codex is aliased to 'codex-rotate run'`。若顯示的是檔案路徑，該 shell 跑的就是原版 codex，不會自動切換。

### 切換規則

| 觸發 | 來源 | 動作 |
|---|---|---|
| 軟觸發：5h 或週用量 ≥ 門檻 | rollout jsonl 的 `rate_limits` | 等主對話與所有 subagent 的回合都結束、閒置 2 秒後，切換並 resume |
| 硬觸發：已達上限 | `rate_limit_reached_type`、或回合以 `usage_limit_exceeded` 錯誤結束 | 立即切換並 resume；`auto_continue` 開啟時自動送出接續提示 |

- 下一個帳號：排除目前帳號，選「目前仍有效的用量」最低者（已過重置時間的視窗視為 0%）
- 全部達門檻時依 `on_all_exhausted` 處理；`stay` 會每 60 秒重新檢查，有帳號可用時就切換
- 可同時在多個終端機執行：只採計自己啟動的 Codex 的用量（以 Codex 的 `logs_*.sqlite` 記錄的 PID 判斷），其他 session 的用量不會算進來
- 切換步驟：結束 Codex → 把 `~/.codex/auth.json` 存回原帳號（refresh token 會輪替）→ 換上新帳號的 auth → `codex resume <id>`
- 切換紀錄寫在 `~/.codex-accounts/rotate.log`

### 其他指令

```bash
codex-rotate use acc2              # 手動切換；之後 codex-rotate run 即套用
codex-rotate resets                # 查詢各帳號剩餘的用量重置次數與到期日，並更新 list 的用量
codex-rotate sync                  # 把目前 auth.json 存回對應帳號
codex-rotate remove acc3
codex-rotate config                # 逐項引導設定（Enter 保留原值，Ctrl-C 取消）
codex-rotate config --list         # 只列出目前設定（JSON）
codex-rotate config threshold 90   # 直接修改單一項目
codex-rotate config auto_continue true
```

## 設定

| 鍵 | 預設 | 說明 |
|---|---|---|
| `threshold` | `95` | 軟觸發的用量 % |
| `auto_continue` | `false` | 因額度用完而中斷後，是否自動送出 `continue_prompt`：執行中切換帳號後，或以 `resume <id>` 重開上一回合因額度中斷的 session 時（需有可用帳號；從選單或 `--last` 接續時不會送） |
| `continue_prompt` | 「剛才因用量限制中斷，請繼續完成未完成的工作。」 | 接續提示 |
| `on_all_exhausted` | `stay` | `stay`：留在目前帳號不重啟；`wait`：結束 Codex 並等到最早可用時間 |
| `no_daemon` | `true` | `run` 啟動 Codex 時加上 `--no-daemon`（見下方說明） |

## 檔案位置

| 路徑 | 內容 |
|---|---|
| `~/.codex-accounts/<名稱>.json` | 各帳號 auth.json 副本（0600） |
| `~/.codex-accounts/state.json` | 設定、帳號資訊、最後已知用量 |
| `~/.codex-accounts/rotate.log` | 切換紀錄 |
| `~/.codex-accounts/backup/` | 被覆蓋前不屬於任何已登記帳號的 auth.json |

`~/.codex` 中只會寫入 `auth.json`。環境變數：`CODEX_HOME`（預設 `~/.codex`）、`CODEX_ROTATE_HOME`（預設 `~/.codex-accounts`）、`CODEX_ROTATE_CODEX_BIN`（預設 PATH 上的 `codex`）。

## 為什麼預設 `--no-daemon`

新版 Codex TUI 預設連到共用的 app-server daemon。daemon 只在啟動時讀一次 `auth.json`，之後一直使用記憶體中的帳號，所以換掉 `auth.json` 再 `codex resume` 仍會用舊帳號。`run` 因此預設加上 `--no-daemon`，讓每次啟動的 Codex 在程序內執行自己的 app-server 並重新讀取 `auth.json`。

- 不受影響：設定、AGENTS.md、skills、plugins、hooks、sandbox、對話紀錄與 resume、subagent（已實測，見「驗證」）
- 代價：這些 session 無法被 Codex App／remote control 等 daemon 用戶端接入；每個 Codex 各自啟動 server 與 MCP 子程序
- `exec` 模式本來就不經過 daemon
- 不經過 `codex-rotate` 直接執行的 `codex` 仍連到 daemon；手動 `use` 之後需執行 `codex app-server daemon restart` 才會套用（會中斷連在 daemon 上的 session）
- 若要關閉：`codex-rotate config no_daemon false`，但自動切換在 daemon 模式下不會生效

## 驗證

登記好帳號後建議先實測一次：

1. `codex-rotate use acc2` 後執行 `codex-rotate run`，在 Codex 內用 `/status` 確認是 acc2
2. `codex-rotate config threshold 1` 後執行 `codex-rotate run` 並送出一個提示；回應結束約 2 秒後應自動切換並接回同一段對話。測完改回 `codex-rotate config threshold 95`

驗證 subagent（升級 Codex 後也建議跑一次）：

```bash
uv run scripts/verify_subagent.py
```

在 `--no-daemon` 下實際叫出一個 subagent，檢查未連 daemon、subagent 隸屬主對話、所有回合結束、使用目前帳號；全部 PASS 時 exit code 為 0。會用掉少量額度並在 Codex 歷史留下一筆測試對話。

## 已知限制

- 用量只在 Codex 回報 `rate_limits` 或執行 `codex-rotate resets` 時更新；未使用中的帳號顯示的是最後一次觀察值
- 切換時若其他終端機也有 Codex 在跑，它們可能把舊帳號刷新後的 token 寫回 `auth.json`；`codex-rotate` 只會把屬於已登記帳號的內容存回對應檔案
- 軟觸發切換時，輸入框中尚未送出的文字會遺失
- subagent 若異常終止而沒有留下回合結束紀錄，軟觸發會一直等待；硬觸發不受影響
- 依賴 Codex 的 rollout 格式與指令列（見 `src/codex_rotate/AGENTS.md`），Codex 升級後可能需要調整

## 與 codex-auth 的差異

[codex-auth](https://github.com/loongphy/codex-auth) 是成熟的帳號管理器（手動切換、API 即時用量、daemon 協調、跨平台），但切換後需自行重啟 Codex CLI。codex-rotate 專注在「執行中自動切換並接回同一段對話」，功能較少。兩者各自保存 refresh token，不建議同時用來切換帳號。

## 開發

```bash
uv sync
uv run pytest                  # 單元測試（使用 tests/fake_codex.py，不碰真實 ~/.codex）
uv run ruff check .
uv run ruff format --check .
```

專案結構與各目錄規則見 `AGENTS.md`（DOX 階層）。
