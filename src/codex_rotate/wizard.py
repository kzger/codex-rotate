"""Step-by-step editor for settings (`codex-rotate config` in a terminal)."""

from __future__ import annotations

import contextlib

from .store import DEFAULT_SETTINGS, SETTING_TYPES, AccountStore, StoreError, parse_setting

with contextlib.suppress(ImportError):
    import readline  # noqa: F401  # line editing in input(), needed to erase CJK text correctly

QUESTIONS = {
    "threshold": ("切換門檻（%）", "5 小時或週用量達到多少時換帳號（等該回合做完才換），1–100"),
    "auto_continue": ("自動繼續", "額度用完、工作中斷而換帳號後，是否自動送出接續提示"),
    "continue_prompt": ("接續提示", "開啟自動繼續時送出的文字"),
    "on_all_exhausted": (
        "帳號全部用完時",
        "1 = 留在目前帳號，有帳號恢復就切換（stay）  2 = 關閉 Codex 並等到有帳號恢復（wait）",
    ),
    "output_scan": ("偵測畫面訊息", "是否從畫面文字判斷額度用完（建議開啟）"),
    "no_daemon": ("獨立執行 Codex", "加上 --no-daemon；關閉後自動切換不會生效（建議開啟）"),
}
CHOICES = {"on_all_exhausted": {"1": "stay", "2": "wait"}}


def show(key: str, value: object) -> str:
    if SETTING_TYPES[key] is bool:
        return "是" if value else "否"
    return f"{value:g}" if isinstance(value, float) else str(value)


def run(store: AccountStore) -> int:
    """Ask about every setting; nothing is saved unless the user reaches the end."""
    current = store.settings()
    changes: dict[str, str] = {}
    print("逐項設定。直接按 Enter 保留目前的值，Ctrl-C 取消且不儲存。")
    try:
        for n, (key, (title, help_text)) in enumerate(QUESTIONS.items(), 1):
            print(f"\n[{n}/{len(QUESTIONS)}] {title}（{key}，預設：{show(key, DEFAULT_SETTINGS[key])}）")
            print(f"  {help_text}")
            hint = " y/n" if SETTING_TYPES[key] is bool else ""
            while True:
                answer = input(f"  目前：{show(key, current[key])}{hint} > ").strip()
                if not answer:
                    break
                answer = CHOICES.get(key, {}).get(answer, answer)
                try:
                    value = parse_setting(key, answer)
                except StoreError as e:
                    print(f"  {e}，請重新輸入")
                    continue
                if value != current[key]:
                    changes[key] = answer
                break
    except (KeyboardInterrupt, EOFError):
        print("\n已取消，設定沒有變更")
        return 1
    if not changes:
        print("\n設定沒有變更")
        return 0
    print("\n已儲存：")
    for key, answer in changes.items():
        store.set_setting(key, answer)
        print(f"  {QUESTIONS[key][0]}：{show(key, current[key])} → {show(key, store.settings()[key])}")
    print("執行中的 Codex 需退出後重新啟動才會套用")
    return 0
