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
from pathlib import Path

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
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    for r in rows:
        print("  ".join(c.ljust(w) for c, w in zip(r, widths, strict=True)).rstrip())
    if current is None:
        print("\n（目前 ~/.codex/auth.json 不屬於任何已登記帳號）")
    print(f"\n門檻 {state['settings']['threshold']:.0f}%　* = 目前使用中　0%* = 視窗已重置")
    return 0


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
    print(f"已切換至 {args.name}（執行中的 Codex 需重新啟動才會套用）")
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
        print(json.dumps(store.settings(), indent=2, ensure_ascii=False))
    elif args.value is None:
        print(store.settings().get(args.key))
    else:
        store.set_setting(args.key, args.value)
        print(f"{args.key} = {store.settings()[args.key]}")
    return 0


def cmd_run(store: AccountStore, args, paths: Paths, flags: list[str]) -> int:
    rotator = Rotator(paths, store, flags)
    if args.resume:
        launch, sid = ["resume", *flags, args.resume], args.resume
    elif args.last:
        launch, sid = ["resume", *flags, "--last"], None
    else:
        launch, sid = [*flags, *([args.prompt] if args.prompt else [])], None
    return rotator.run_interactive(launch, sid)


def cmd_exec(store: AccountStore, args, paths: Paths, flags: list[str]) -> int:
    return Rotator(paths, store, flags).run_exec(args.prompt)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="codex-rotate",
        description="Codex 用量快用完時自動切換 ChatGPT 帳號。傳給 codex 的參數放在 -- 之後。",
    )
    sub = p.add_subparsers(dest="command")
    sub.add_parser("list", help="列出帳號與用量（預設指令）")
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
    s = sub.add_parser("config", help="查看或修改設定")
    s.add_argument("key", nargs="?")
    s.add_argument("value", nargs="?")
    s = sub.add_parser("run", help="啟動 Codex 並自動輪換帳號")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--prompt", help="第一個提示詞")
    g.add_argument("--resume", metavar="SESSION_ID", help="接續指定 session")
    g.add_argument("--last", action="store_true", help="接續最近一次 session")
    s = sub.add_parser("exec", help="以 codex exec 執行，額度用完時換帳號重試")
    s.add_argument("prompt")
    return p


def main(argv: list[str] | None = None) -> int:
    own, flags = _split_codex_flags(sys.argv[1:] if argv is None else argv)
    args = build_parser().parse_args(own)
    paths = default_paths()
    store = AccountStore(paths)
    handlers = {
        None: cmd_list,
        "list": cmd_list,
        "import": cmd_import,
        "add": cmd_add,
        "use": cmd_use,
        "remove": cmd_remove,
        "sync": cmd_sync,
        "config": cmd_config,
    }
    try:
        if args.command == "run":
            return cmd_run(store, args, paths, flags)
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
