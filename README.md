# codex-rotate

Codex CLI 的帳號輪換工具：監測 ChatGPT 帳號的 Codex 用量，快用完或已用完時自動切換到另一個帳號，並用 `codex resume` 接回同一段對話。

> 多帳號輪換以規避用量限制可能違反 OpenAI 使用條款，風險由使用者自行承擔。

## 安裝

需要 [uv](https://docs.astral.sh/uv/) 與 Python ≥ 3.11，執行期無第三方套件。

```bash
cd ~/codex-rotate
uv tool install --editable .     # 安裝 codex-rotate 指令到 ~/.local/bin
```

`--editable` 讓程式碼修改立即生效；移除用 `uv tool uninstall codex-rotate`。

## 登記帳號

```bash
codex-rotate import acc1          # 把目前 ~/.codex/auth.json 登記為 acc1
codex-rotate add acc2             # 在暫時的 CODEX_HOME 登入新帳號（不影響執行中的 Codex）
codex-rotate add acc3 --device-auth   # 無瀏覽器環境改用裝置碼
codex-rotate list                 # 查看帳號與用量
```

同一帳號重複登記時會更新既有項目；同一 Team workspace 的不同使用者視為不同帳號。

## 使用

```bash
codex-rotate run                       # 取代 `codex`
codex-rotate run --last                # 接續最近一次 session
codex-rotate run --resume <SESSION_ID>
codex-rotate run --prompt "修好測試" -- --model gpt-6 --search
codex-rotate exec "產生報告" -- --json   # 非互動，額度用完時換帳號重試
```

`--` 之後的參數會原樣傳給 codex，並在每次切換後的 `codex resume` 中重複使用。可設定 `alias codex='codex-rotate run'`。

### 切換規則

| 觸發 | 來源 | 動作 |
|---|---|---|
| 軟觸發：5h 或週用量 ≥ 門檻 | rollout jsonl 的 `rate_limits` | 等本輪回應結束且閒置 2 秒，再切換並 resume |
| 硬觸發：已達上限 | `rate_limit_reached_type`，或畫面出現 "hit your usage limit" | 立即切換並 resume；`auto_continue` 開啟時自動送出接續提示 |

下一個帳號：排除目前帳號，選「目前仍有效的用量」最低者（已過重置時間的視窗視為 0%）。全部達門檻時依 `on_all_exhausted` 處理。

切換步驟：結束 Codex → 把 `~/.codex/auth.json` 存回原帳號（refresh token 會輪替）→ 換上新帳號的 auth → `codex resume <id>`。

### 其他指令

```bash
codex-rotate use acc2        # 手動切換（執行中的 Codex 需重啟才套用）
codex-rotate sync            # 把目前 auth.json 存回對應帳號
codex-rotate remove acc3
codex-rotate config                      # 顯示所有設定
codex-rotate config threshold 90
codex-rotate config auto_continue true
```

## 設定

| 鍵 | 預設 | 說明 |
|---|---|---|
| `threshold` | `95` | 軟觸發的用量 % |
| `auto_continue` | `false` | 硬觸發切換後是否自動送出 `continue_prompt` |
| `continue_prompt` | 「剛才因用量限制中斷，請繼續完成未完成的工作。」 | 接續提示 |
| `on_all_exhausted` | `stay` | `stay`：留在目前帳號不重啟；`wait`：結束 Codex 並等到最早可用時間 |
| `output_scan` | `true` | 是否掃描畫面上的 usage limit 訊息 |
| `no_daemon` | `true` | `run` 啟動 Codex 時加上 `--no-daemon`（見下方說明） |

## 檔案位置

| 路徑 | 內容 |
|---|---|
| `~/.codex-accounts/<名稱>.json` | 各帳號 auth.json 副本（0600） |
| `~/.codex-accounts/state.json` | 設定、帳號資訊、最後已知用量 |
| `~/.codex-accounts/rotate.log` | 切換紀錄 |
| `~/.codex-accounts/backup/` | 被覆蓋前不屬於任何已登記帳號的 auth.json |

環境變數：`CODEX_HOME`（預設 `~/.codex`）、`CODEX_ROTATE_HOME`（預設 `~/.codex-accounts`）、`CODEX_ROTATE_CODEX_BIN`（預設 PATH 上的 `codex`）。

## 為什麼預設 `--no-daemon`

新版 Codex TUI 預設連到共用的 app-server daemon。daemon 只在啟動時讀一次 `auth.json`，之後一直使用記憶體中的帳號，所以換掉 `auth.json` 再 `codex resume` 仍會用舊帳號。`run` 因此預設加上 `--no-daemon`，讓每次啟動的 Codex 用自己的 server 並重新讀取 `auth.json`。

- 代價：這些 session 不會使用共用 daemon（例如 remote control）。
- `exec` 模式本來就不經過 daemon，不受影響。
- 不經過 `codex-rotate` 直接執行的 `codex` 仍連到 daemon；手動 `use` 之後需執行 `codex app-server daemon restart` 才會套用（會中斷連在 daemon 上的 session）。
- 若要關閉：`codex-rotate config no_daemon false`，但自動切換在 daemon 模式下不會生效。

## 已知限制

- 用量只在 Codex 回報 `rate_limits` 時更新；未使用中的帳號顯示的是最後一次觀察值。
- 切換時若其他終端機也有 Codex 在跑，它們會在下次讀取時改用新帳號，且可能把舊帳號刷新後的 token 寫回 `auth.json`；`codex-rotate` 只會把屬於已登記帳號的內容存回對應檔案。
- 軟觸發切換時，輸入框中尚未送出的文字會遺失。

## 首次實機驗證

登記好帳號後，建議先確認以下幾點（依 Codex 0.177.x 開發）：

1. `codex-rotate use acc2` 後執行 `codex-rotate run`，`/status` 顯示的是 acc2。這可以確認 `--no-daemon` 啟動的 Codex 會讀取新的 `auth.json`。
2. `codex-rotate config threshold 1` 後執行 `codex-rotate run`，送出一個提示；回應結束約 2 秒後應自動切換並接回同一段對話。測完改回 `config threshold 95`。
3. `codex-rotate list` 會顯示各帳號的用量與重置時間。

## 驗證 subagent（真實 Codex）

```bash
uv run scripts/verify_subagent.py
```

在 `--no-daemon` 下實際叫出一個 subagent，檢查未連 daemon、subagent 正常完成、使用目前帳號。會用掉少量額度並在 Codex 歷史留下一筆測試對話。

## 開發

```bash
uv sync
uv run pytest
uv run ruff check .
```
