"""Command-line entry point: codex-rotate <command> ..."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import codexargs, probe, wizard
from .auth import AuthError, read_bytes
from .limits import effective_used
from .paths import Paths, default_paths
from .runner import Rotator, fmt_time
from .store import AccountStore, StoreError

LOGIN_CONFIG = 'cli_auth_credentials_store = "file"\n'


def _split_codex_flags(argv: list[str]) -> tuple[list[str], list[str]]:
    if "--" in argv:
        i = argv.index("--")
        return argv[:i], argv[i + 1 :]
    return argv, []


def _window_cell(w: dict | None, now: float) -> tuple[str, str]:
    if not w:
        return "-", "-"
    if w.get("resets_at") and w["resets_at"] <= now:
        return "0%*", "已重置"
    return f"{w['used_percent']:.0f}%", fmt_time(w.get("resets_at"))


def _display_width(text: str) -> int:
    """Terminal columns used by `text`; CJK characters take two."""
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def _pad(text: str, width: int) -> str:
    return text + " " * (width - _display_width(text))


def cmd_list(store: AccountStore, _args) -> int:
    state = store.load_state()
    current = store.current()
    now = time.time()
    if not state["accounts"]:
        print("尚未登記帳號。用 `codex-rotate import <名稱>` 登記目前帳號，或 `add <名稱>` 登入新帳號。")
        return 0
    rows = [("", "名稱", "Email", "方案", "5h", "重置", "週", "重置", "有效", "更新於")]
    for name, acc in state["accounts"].items():
        u = acc.get("usage") or {}
        p, pr = _window_cell(u.get("primary"), now)
        s, sr = _window_cell(u.get("secondary"), now)
        eff = f"{effective_used(u, now):.0f}%" if u else "-"
        if (until := u.get("reached_until")) and until > now:
            eff = f"滿→{fmt_time(until)}"
        rows.append(
            (
                "*" if name == current else "",
                name,
                acc.get("email") or "?",
                acc.get("plan") or "?",
                p,
                pr,
                s,
                sr,
                eff,
                fmt_time(u.get("observed_at")),
            )
        )
    widths = [max(_display_width(r[i]) for r in rows) for i in range(len(rows[0]))]
    for r in rows:
        print("  ".join(_pad(c, w) for c, w in zip(r, widths, strict=True)).rstrip())
    if current is None:
        print("\n（目前 ~/.codex/auth.json 不屬於任何已登記帳號）")
    print(f"\n門檻 {state['settings']['threshold']:.0f}%　* = 目前使用中　0%* = 視窗已重置")
    return 0


def _expiry_cell(expires_at: float | None, now: float) -> str:
    if expires_at is None:
        return "無期限"
    days, hours = divmod(int(max(0, expires_at - now)) // 3600, 24)
    left = f"剩 {days} 天" if days else f"剩 {hours} 小時"
    return f"{time.strftime('%Y/%m/%d %H:%M', time.localtime(expires_at))}（{left}）"


def cmd_resets(store: AccountStore, _args) -> int:
    store.sync_live()
    names = list(store.load_state()["accounts"])
    if not names:
        print("尚未登記帳號")
        return 0

    def ask(name: str) -> dict | Exception:
        try:
            return probe.query(store, name)
        except (probe.ProbeError, AuthError) as e:
            return e

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = dict(zip(names, pool.map(ask, names), strict=True))
    now = time.time()
    failed = False
    for name, result in results.items():
        if isinstance(result, Exception):
            failed = True
            print(f"{name}  查詢失敗：{result}")
            continue
        summary = result.get("rateLimitResetCredits")
        if summary is None:
            print(f"{name}  Codex 未提供重置次數")
            continue
        count, credits = summary["availableCount"], summary.get("credits")
        print(f"{name}  剩餘重置 {count} 次")
        credits = [c for c in credits or [] if c.get("status") == "available"]
        for c in sorted(credits, key=lambda c: c.get("expiresAt") or float("inf")):
            title = f"  {c['title']}" if c.get("title") else ""
            print(f"      到期 {_expiry_cell(c.get('expiresAt'), now)}{title}")
        if count > len(credits):
            print(f"      另有 {count - len(credits)} 次未提供期限")
    print("\n已同時更新各帳號用量（codex-rotate list）。此指令只查詢，不會使用重置次數")
    return 1 if failed else 0


def cmd_import(store: AccountStore, args) -> int:
    raw = read_bytes(store.paths.live_auth)
    name, created = store.register(args.name, raw)
    print(f"{'已登記' if created else '已更新既有帳號'} {name}")
    return 0


def cmd_add(store: AccountStore, args) -> int:
    store.ensure_dir()
    tmp = Path(tempfile.mkdtemp(prefix="login-", dir=store.dir))
    try:
        (tmp / "config.toml").write_text(LOGIN_CONFIG)
        cmd = [store.paths.codex_bin, "login"] + (["--device-auth"] if args.device_auth else [])
        print(f"在獨立的 CODEX_HOME 登入（不影響執行中的 Codex）：{tmp}")
        rc = subprocess.call(cmd, env={**os.environ, "CODEX_HOME": str(tmp)})
        if rc != 0:
            print(f"codex login 失敗（exit {rc}）", file=sys.stderr)
            return rc
        name, created = store.register(args.name, read_bytes(tmp / "auth.json"))
        print(f"{'已登記' if created else '此帳號已登記過，已更新'} {name}")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def cmd_use(store: AccountStore, args) -> int:
    store.activate(args.name)
    print(
        f"已切換至 {args.name}。codex-rotate run 啟動的 Codex 會直接套用；"
        "一般 codex 連的是共用 daemon，需執行 `codex app-server daemon restart` 才會套用"
    )
    return 0


def cmd_remove(store: AccountStore, args) -> int:
    store.remove(args.name)
    print(f"已移除 {args.name}")
    return 0


def cmd_sync(store: AccountStore, _args) -> int:
    name = store.sync_live()
    print(f"已將目前的 auth.json 存回 {name}" if name else "目前的 auth.json 不屬於任何已登記帳號")
    return 0


def cmd_config(store: AccountStore, args) -> int:
    if args.key is None:
        if not args.list and sys.stdin.isatty() and sys.stdout.isatty():
            return wizard.run(store)
        print(json.dumps(store.settings(), indent=2, ensure_ascii=False))
    elif args.value is None:
        print(store.settings().get(args.key))
    else:
        store.set_setting(args.key, args.value)
        print(f"{args.key} = {store.settings()[args.key]}")
    return 0


def cmd_run(store: AccountStore, paths: Paths, argv: list[str]) -> int:
    launch = codexargs.parse(argv)
    if launch.passthrough:
        os.execvp(paths.codex_bin, [paths.codex_bin, *launch.args])
    return Rotator(paths, store, launch.flags).run_interactive(launch=launch)


def cmd_exec(store: AccountStore, args, paths: Paths, flags: list[str]) -> int:
    return Rotator(paths, store, flags).run_exec(args.prompt)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="codex-rotate",
        description="Codex 用量快用完時自動切換 ChatGPT 帳號。傳給 codex 的參數放在 -- 之後。",
    )
    sub = p.add_subparsers(dest="command")
    sub.add_parser("list", help="列出帳號與用量（預設指令）")
    sub.add_parser("resets", help="向 Codex 查詢各帳號剩餘的用量重置次數與到期日，並更新用量")
    s = sub.add_parser("import", help="把目前 ~/.codex/auth.json 登記成帳號")
    s.add_argument("name")
    s = sub.add_parser("add", help="在獨立目錄登入新帳號並登記")
    s.add_argument("name")
    s.add_argument("--device-auth", action="store_true", help="用裝置碼登入（無瀏覽器環境）")
    s = sub.add_parser("use", help="手動切換帳號")
    s.add_argument("name")
    s = sub.add_parser("remove", help="移除帳號")
    s.add_argument("name")
    sub.add_parser("sync", help="把目前 auth.json 存回對應帳號（保存最新 token）")
    s = sub.add_parser("config", help="逐項引導設定；加上 <鍵> <值> 可直接修改")
    s.add_argument("--list", action="store_true", help="只列出目前設定（JSON）")
    s.add_argument("key", nargs="?")
    s.add_argument("value", nargs="?")
    sub.add_parser(
        "run",
        help="啟動 Codex 並自動輪換帳號；之後的參數與原版 codex 相同（例：run resume、run -m gpt-5）",
    )
    s = sub.add_parser("exec", help="以 codex exec 執行，額度用完時換帳號重試")
    s.add_argument("prompt")
    return p


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["run"]:
        # Everything after `run` is a plain codex command line (see codexargs).
        try:
            return cmd_run(AccountStore(default_paths()), default_paths(), argv[1:])
        except (StoreError, AuthError) as e:
            print(f"錯誤：{e}", file=sys.stderr)
            return 1
    own, flags = _split_codex_flags(argv)
    args = build_parser().parse_args(own)
    paths = default_paths()
    store = AccountStore(paths)
    handlers = {
        None: cmd_list,
        "list": cmd_list,
        "resets": cmd_resets,
        "import": cmd_import,
        "add": cmd_add,
        "use": cmd_use,
        "remove": cmd_remove,
        "sync": cmd_sync,
        "config": cmd_config,
    }
    try:
        if args.command == "exec":
            return cmd_exec(store, args, paths, flags)
        if flags:
            print("此指令不接受 -- 之後的 codex 參數", file=sys.stderr)
            return 2
        return handlers[args.command](store, args)
    except (StoreError, AuthError) as e:
        print(f"錯誤：{e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
