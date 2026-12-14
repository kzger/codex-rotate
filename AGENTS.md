# Language Preferences
- 只有在與人交談與撰寫文件時使用繁體中文

# DOX framework

- DOX is highly performant AGENTS.md hierarchy installed here
- Agent must follow DOX instructions across any edits

## Core Contract

- AGENTS.md files are binding work contracts for their subtrees
- Work products, source materials, instructions, records, assets, and durable docs must stay understandable from the nearest applicable AGENTS.md plus every parent AGENTS.md above it

## Read Before Editing

1. Read the root AGENTS.md
2. Identify every file or folder you expect to touch
3. Walk from the repository root to each target path
4. Read every AGENTS.md found along each route
5. If a parent AGENTS.md lists a child AGENTS.md whose scope contains the path, read that child and continue from there
6. Use the nearest AGENTS.md as the local contract and parent docs for repo-wide rules
7. If docs conflict, the closer doc controls local work details, but no child doc may weaken DOX

Do not rely on memory. Re-read the applicable DOX chain in the current session before editing.

## Update After Editing

Every meaningful change requires a DOX pass before the task is done.

Update the closest owning AGENTS.md when a change affects:

- purpose, scope, ownership, or responsibilities
- durable structure, contracts, workflows, or operating rules
- required inputs, outputs, permissions, constraints, side effects, or artifacts
- user preferences about behavior, communication, process, organization, or quality
- AGENTS.md creation, deletion, move, rename, or index contents

Update parent docs when parent-level structure, ownership, workflow, or child index changes. Update child docs when parent changes alter local rules. Remove stale or contradictory text immediately. Small edits that do not change behavior or contracts may leave docs unchanged, but the DOX pass still must happen.

## Hierarchy

- Root AGENTS.md is the DOX rail: project-wide instructions, global preferences, durable workflow rules, and the top-level Child DOX Index
- Child AGENTS.md files own domain-specific instructions and their own Child DOX Index
- Each parent explains what its direct children cover and what stays owned by the parent
- The closer a doc is to the work, the more specific and practical it must be

## Child Doc Shape

- Create a child AGENTS.md when a folder becomes a durable boundary with its own purpose, rules, responsibilities, workflow, materials, or quality standards
- Work Guidance must reflect the current standards of the project or user instructions; if there are no specific standards or instructions yet, leave it empty
- Verification must reflect an existing check; if no verification framework exists yet, leave it empty and update it when one exists

Default section order:
- Purpose
- Ownership
- Local Contracts
- Work Guidance
- Verification
- Child DOX Index

## Style

- Keep docs concise, current, and operational
- Document stable contracts, not diary entries
- Put broad rules in parent docs and concrete details in child docs
- Prefer direct bullets with explicit names
- Do not duplicate rules across many files unless each scope needs a local version
- Delete stale notes instead of explaining history
- Trim obvious statements, repeated rules, misplaced detail, and warnings for risks that no longer exist

## Closeout

1. Re-check changed paths against the DOX chain
2. Update nearest owning docs and any affected parents or children
3. Refresh every affected Child DOX Index
4. Remove stale or contradictory text
5. Run existing verification when relevant
6. Report any docs intentionally left unchanged and why

## User Preferences

When the user requests a durable behavior change, record it here or in the relevant child AGENTS.md

- 語言：見檔案開頭 Language Preferences；程式碼、識別字、程式註解使用英文
- 環境管理一律使用 uv（`uv sync`、`uv run`、`uv tool install`）；不要用 pip 或手動建立 venv
- 執行期維持零第三方相依；需要新套件時先與使用者確認，並以 `uv add` 加入

## Project

- codex-rotate：監測 Codex CLI 的 ChatGPT 帳號用量，達門檻或上限時切換 `~/.codex/auth.json` 並 `codex resume` 接續
- 使用說明與檔案位置以 README.md 為準；行為變更時同步更新 README.md
- 憑證安全：絕不提交、印出或上傳 auth.json 內容與 token；憑證檔一律 0600、以暫存檔 + rename 寫入
- 不修改 `~/.codex` 中 auth.json 以外的檔案

## Work Guidance

- `uv sync` 建立開發環境
- `uv run ruff format .` 與 `uv run ruff check .` 維持程式風格（line-length 110）

## Verification

- `uv run pytest`
- `uv run ruff check .` 與 `uv run ruff format --check .`

## Child DOX Index

- `src/codex_rotate/AGENTS.md`：套件原始碼；模組職責、資料格式契約、Codex 版本相依點
- `tests/AGENTS.md`：測試與假 codex（fake_codex.py）
- `scripts/AGENTS.md`：需要真實 Codex 的手動驗證腳本
- 根目錄自有：`pyproject.toml`、`uv.lock`、`README.md`、`.gitignore`
