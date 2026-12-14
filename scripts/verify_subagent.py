"""Live check: does a `codex --no-daemon` TUI spawn subagents on the current account?

Runs the real Codex in a pty with a prompt that asks for one subagent, waits until the main
thread and every subagent thread finish, stops Codex, then checks:

  1. the Codex process has no connection to the shared app-server daemon socket
  2. a subagent thread was created under the main thread
  3. every thread finished (no turn left open)
  4. every thread was created by the account in the live auth.json

Uses a little quota of the current account and leaves one test session in Codex history.
Usage: uv run scripts/verify_subagent.py [--cwd DIR] [--timeout SECONDS] [--log FILE]
Exit code 0 = PASS, 1 = FAIL.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import fcntl
import json
import os
import pty
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time
from dataclasses import dataclass, field
from pathlib import Path

CODEX_HOME = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
SESSIONS = CODEX_HOME / "sessions"
DAEMON_SOCKET = "app-server-control.sock"
PROMPT = (
    "這是 subagent 功能測試。請務必呼叫 spawn_agent 建立一個 subagent，"
    "讓它只回答「1+1 等於多少」，不要執行任何指令、不要讀寫檔案。"
    "等 subagent 回覆後，你只需回報它的答案。"
)
ANSI_RE = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")
TURN_END = ("task_complete", "turn_aborted")


@dataclass
class Thread:
    path: Path
    meta: dict = field(default_factory=dict)  # first session_meta = this file's own thread
    started: int = 0
    ended: int = 0
    completed: int = 0

    @property
    def subagent(self) -> bool:
        return self.meta.get("thread_source") == "subagent"

    @property
    def idle(self) -> bool:
        return self.started > 0 and self.started == self.ended


def snapshot() -> dict[Path, int]:
    return {p: p.stat().st_size for p in SESSIONS.rglob("rollout-*.jsonl")}


def read_threads(before: dict[Path, int]) -> dict[Path, Thread]:
    """Parse rollout files that are new or grew since `before`, counting only new lines."""
    threads: dict[Path, Thread] = {}
    for path, size in snapshot().items():
        offset = before.get(path, 0)
        if size == offset:
            continue
        t = Thread(path)
        with open(path, "rb") as f:
            if offset == 0:
                first = f.readline()
                with contextlib.suppress(ValueError):
                    obj = json.loads(first)
                    if obj.get("type") == "session_meta":
                        t.meta = obj["payload"]
                f.seek(0)
            f.seek(offset)
            for raw in f:
                try:
                    obj = json.loads(raw)
                except ValueError:
                    continue
                payload = obj.get("payload") or {}
                kind = payload.get("type") if obj.get("type") == "event_msg" else obj.get("type")
                if kind == "task_started":
                    t.started += 1
                elif kind in TURN_END:
                    t.ended += 1
                    t.completed += kind == "task_complete"
        threads[path] = t
    return threads


def live_identity() -> tuple[str | None, str | None]:
    tokens = json.loads((CODEX_HOME / "auth.json").read_text())["tokens"]
    payload = tokens["id_token"].split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    auth = claims.get("https://api.openai.com/auth") or {}
    return auth.get("chatgpt_user_id") or auth.get("user_id"), tokens.get("account_id")


def daemon_links(pid: int) -> int | None:
    """Number of unix sockets of `pid` connected to the daemon control socket (None: unknown)."""
    if not shutil.which("ss"):
        return None
    out = subprocess.run(["ss", "-xp"], capture_output=True, text=True).stdout
    return sum(1 for line in out.splitlines() if f"pid={pid}," in line and DAEMON_SOCKET in line)


def answer_terminal_queries(fd: int, data: bytes) -> None:
    """Reply like a terminal would, so the TUI does not wait on startup probes."""
    if b"\x1b[6n" in data:
        os.write(fd, b"\x1b[1;1R")
    if b"\x1b[c" in data or b"\x1b[0c" in data:
        os.write(fd, b"\x1b[?62;22c")
    for code in re.findall(rb"\x1b\](1[01]);\?", data):
        os.write(fd, b"\x1b]" + code + b";rgb:0000/0000/0000\x1b\\")


def stop(pid: int) -> None:
    for sig, wait in ((signal.SIGTERM, 3.0), (signal.SIGKILL, 2.0)):
        with contextlib.suppress(ProcessLookupError):
            os.killpg(pid, sig)
        deadline = time.time() + wait
        while time.time() < deadline:
            done, _ = os.waitpid(pid, os.WNOHANG)
            if done:
                return
            time.sleep(0.1)
    os.waitpid(pid, 0)


def run(cwd: Path, timeout: float, log: Path) -> int:
    codex = os.environ.get("CODEX_ROTATE_CODEX_BIN") or shutil.which("codex") or "codex"
    before = snapshot()
    start = time.time()
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(cwd)
        os.execvp(codex, [codex, "--no-daemon", PROMPT])
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 160, 0, 0))

    links: int | None = None
    outcome = "timeout"
    tail = b""
    with open(log, "wb") as out:
        while time.time() - start < timeout:
            ready, _, _ = select.select([fd], [], [], 1.0)
            if fd in ready:
                try:
                    data = os.read(fd, 65536)
                except OSError:
                    data = b""
                if not data:
                    outcome = "codex exited early"
                    break
                out.write(data)
                answer_terminal_queries(fd, data)
                tail = (tail + data)[-4096:]
                if b"do you trust" in ANSI_RE.sub(b"", tail).lower():
                    os.write(fd, b"\r")  # accept the folder-trust prompt if shown
                    tail = b""
            threads = read_threads(before)
            if threads and links is None:
                links = daemon_links(pid)  # Codex is up and writing rollouts
            mains = [t for t in threads.values() if t.meta and not t.subagent]
            subs = [t for t in threads.values() if t.subagent]
            if mains and subs and all(t.idle for t in mains + subs):
                outcome = "finished"
                time.sleep(1)
                break
    stop(pid)
    os.close(fd)
    elapsed = time.time() - start

    threads = read_threads(before)
    mains = [t for t in threads.values() if t.meta and not t.subagent]
    subs = [t for t in threads.values() if t.subagent]
    main_ids = {t.meta.get("id") for t in mains}
    user_id, account_id = live_identity()
    checks = [
        ("Codex 結束前完成", outcome == "finished", f"{outcome}，{elapsed:.0f} 秒"),
        ("未連到 daemon", links == 0, "無法判斷（缺少 ss）" if links is None else f"{links} 條連線"),
        ("建立了 subagent", bool(subs), f"主對話 {len(mains)}、subagent {len(subs)}"),
        (
            "subagent 屬於本次主對話",
            bool(subs) and all(t.meta.get("parent_thread_id") in main_ids for t in subs),
            "",
        ),
        ("所有回合都已結束", all(t.idle for t in mains + subs), ""),
        (
            "所有對話使用目前帳號",
            bool(mains)
            and all(
                (t.meta.get("creator_user_id"), t.meta.get("creator_account_id")) == (user_id, account_id)
                for t in mains + subs
            ),
            "",
        ),
    ]
    for t in mains + subs:
        kind = f"subagent({t.meta.get('agent_nickname')})" if t.subagent else "主對話"
        print(
            f"  {kind:<18} {t.meta.get('id', '?')}  回合 開始 {t.started}／完成 {t.completed}"
            f"／中斷 {t.ended - t.completed}"
        )
    for name, ok, detail in checks:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}{'：' + detail if detail else ''}")
    print(f"TUI 原始輸出：{log}")
    return 0 if all(ok for _, ok, _ in checks) else 1


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument(
        "--cwd",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="Codex 的工作目錄（需為已信任的目錄；預設為本 repo）",
    )
    p.add_argument("--timeout", type=float, default=180)
    p.add_argument(
        "--log", type=Path, default=Path(tempfile.gettempdir()) / f"verify-subagent-{os.getpid()}.log"
    )
    args = p.parse_args()
    return run(args.cwd.resolve(), args.timeout, args.log)


if __name__ == "__main__":
    sys.exit(main())
