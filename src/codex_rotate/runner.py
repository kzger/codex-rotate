"""Run Codex under supervision and switch accounts when usage limits are reached.

Interactive mode proxies Codex through a pty so the TUI behaves normally while its
output can be scanned. Switching = stop Codex, swap auth.json, `codex resume <id>`.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import pty
import select
import signal
import subprocess
import sys
import termios
import time
import tty

from .codexargs import Launch
from .limits import choose_next, effective_used
from .monitor import Decision, Monitor
from .owner import ThreadOwner
from .paths import Paths
from .sessions import RolloutWatcher, stopped_by_limit
from .store import AccountStore

STOP_GRACE_SECONDS = 5.0
# Undo modes a killed TUI may leave on: alt screen, hidden cursor, bracketed paste,
# focus/mouse reporting, kitty keyboard flags, colors.
TERMINAL_RESET = (
    b"\x1b[?1049l\x1b[?25h\x1b[?2004l\x1b[?1004l"
    b"\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1006l\x1b[<u\x1b[0m\r\n"
)


def fmt_time(ts: float | None) -> str:
    if not ts:
        return "-"
    lt = time.localtime(ts)
    if time.strftime("%Y%m%d", lt) == time.strftime("%Y%m%d"):
        return time.strftime("%H:%M", lt)
    return time.strftime("%m/%d %H:%M", lt)


def _write_all(fd: int, data: bytes) -> None:
    while data:
        try:
            n = os.write(fd, data)
        except BlockingIOError:
            time.sleep(0.01)
            continue
        data = data[n:]


class Rotator:
    def __init__(self, paths: Paths, store: AccountStore, codex_flags: list[str]):
        self.paths = paths
        self.store = store
        self.codex_flags = codex_flags
        self.settings = store.settings()
        self.threshold = float(self.settings["threshold"])
        self.cwd = os.getcwd()
        self._child_fd: int | None = None

    # ---- shared ----------------------------------------------------------------

    def say(self, message: str) -> None:
        sys.stderr.write(f"\r\n[codex-rotate] {message}\r\n")
        sys.stderr.flush()
        self.store.log(message)

    def _choose(self, current: str | None, decision: Decision) -> tuple[str | None, float | None]:
        usages = self.store.usages()
        if decision.hard and current and effective_used(usages.get(current), time.time()) < 100:
            self.store.mark_exhausted(current)
            usages = self.store.usages()
        return choose_next(usages, current, self.threshold, time.time())

    def preflight(self) -> None:
        """Before launching, move off an account already known to be over the threshold."""
        current = self.store.current()
        usages = self.store.usages()
        if not usages:
            self.say("尚未登記任何帳號，只監測不切換（先執行 codex-rotate import / add）")
            return
        if current is None:
            self.say("目前 ~/.codex/auth.json 不屬於任何已登記帳號；切換前會先備份它")
            return
        if effective_used(usages.get(current), time.time()) < self.threshold:
            return
        target, earliest = choose_next(usages, current, self.threshold, time.time())
        if target:
            self.store.activate(target)
            self.say(f"{current} 已達門檻，啟動前切換至 {target}")
        else:
            self.say(f"所有帳號都已達門檻，最早 {fmt_time(earliest)} 可用；仍以 {current} 啟動")

    def _no_daemon(self, tokens: list[str]) -> list[str]:
        return ["--no-daemon"] if self.settings["no_daemon"] and "--no-daemon" not in tokens else []

    def interactive_argv(
        self, session_id: str | None = None, last: bool = False, prompt: str | None = None
    ) -> list[str]:
        """Build a TUI command line: `codex [resume] [--no-daemon] <flags> [<id>|--last] [prompt]`.

        The shared app-server daemon caches auth from its own start, so a swapped auth.json
        only takes effect in a TUI that runs its own server (--no-daemon).
        """
        argv = [self.paths.codex_bin]
        if session_id or last:
            argv.append("resume")
        argv += self._no_daemon(self.codex_flags) + self.codex_flags
        if session_id:
            argv.append(session_id)
        elif last:
            argv.append("--last")
        return argv + ([prompt] if prompt else [])

    def launch_argv(self, launch: Launch) -> list[str]:
        """The first command line: the user's own `codex ...` tokens plus --no-daemon."""
        sub = [launch.subcommand] if launch.subcommand else []
        return [self.paths.codex_bin, *sub, *self._no_daemon(launch.args), *launch.args]

    def _should_continue(self, launch: Launch) -> bool:
        """`resume <id>` of a session the limit interrupted, now on an account with usage left."""
        if not self.settings["auto_continue"] or not launch.session_id or launch.has_prompt:
            return False
        usages, current = self.store.usages(), self.store.current()
        if current is None or effective_used(usages.get(current), time.time()) >= self.threshold:
            return False
        return stopped_by_limit(self.paths.sessions_dir, launch.session_id)

    # ---- interactive -------------------------------------------------------------

    def run_interactive(
        self,
        session_id: str | None = None,
        last: bool = False,
        prompt: str | None = None,
        launch: Launch | None = None,
    ) -> int:
        stdin_fd = sys.stdin.fileno()
        if not (os.isatty(stdin_fd) and os.isatty(sys.stdout.fileno())):
            self.say("run 需要在終端機中執行；非互動用途請改用 codex-rotate exec")
            return 2
        self.preflight()
        if launch is not None:
            argv: list[str] | None = self.launch_argv(launch)
            if self._should_continue(launch):
                argv.append(self.settings["continue_prompt"])
            session_id = launch.session_id
        else:
            argv = self.interactive_argv(session_id, last, prompt)
        saved = termios.tcgetattr(stdin_fd)
        old_winch = signal.signal(signal.SIGWINCH, lambda *_: self._sync_winsize())
        code = 0
        try:
            tty.setraw(stdin_fd)
            while argv:
                code, argv, session_id = self._interactive_once(argv, session_id)
        finally:
            termios.tcsetattr(stdin_fd, termios.TCSADRAIN, saved)
            signal.signal(signal.SIGWINCH, old_winch)
            self.store.sync_live()
        return code

    def _sync_winsize(self) -> None:
        if self._child_fd is None:
            return
        with contextlib.suppress(OSError):
            size = fcntl.ioctl(sys.stdin.fileno(), termios.TIOCGWINSZ, b"\0" * 8)
            fcntl.ioctl(self._child_fd, termios.TIOCSWINSZ, size)

    def _interactive_once(
        self, argv: list[str], session_id: str | None
    ) -> tuple[int, list[str] | None, str | None]:
        """Run one Codex process. Returns (exit code, next argv or None, session id)."""
        account = self.store.current()
        watcher = RolloutWatcher(self.paths.sessions_dir)
        monitor = Monitor(self.store, account, self.settings, self.cwd, session_id)
        stdin_fd, stdout_fd = sys.stdin.fileno(), sys.stdout.fileno()

        started = time.time()
        pid, fd = pty.fork()
        if pid == 0:
            try:
                os.execvp(argv[0], argv)
            except OSError as e:
                os.write(2, f"無法執行 {argv[0]}: {e}\n".encode())
            os._exit(127)
        self._child_fd = fd
        self._sync_winsize()
        if "--no-daemon" in argv:  # otherwise threads run in the shared daemon's process
            monitor.owner = ThreadOwner(self.paths.codex_home, pid, started)

        decision: Decision | None = None
        target: tuple[str | None, float | None] = (None, None)
        stop_at: float | None = None
        killed = False
        stay_logged = False
        status: int | None = None
        while True:
            try:
                ready, _, _ = select.select([stdin_fd, fd], [], [], 0.25)
            except InterruptedError:
                ready = []
            if fd in ready:
                try:
                    data = os.read(fd, 65536)
                except OSError:
                    data = b""
                if not data:
                    break
                _write_all(stdout_fd, data)
            if stdin_fd in ready:
                data = os.read(stdin_fd, 4096)
                if data and stop_at is None:
                    _write_all(fd, data)
            monitor.feed(watcher.poll())

            if stop_at is None and (d := monitor.decision()):
                target = self._choose(account, d)
                if target[0] is None and self.settings["on_all_exhausted"] != "wait":
                    message = f"{d.reason}；所有帳號都已達門檻，維持 {account}"
                    if not stay_logged:
                        self.store.log(message)
                        stay_logged = True
                    monitor.suppress()
                else:
                    decision = d
                    stop_at = time.monotonic()
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(pid, signal.SIGTERM)
            elif stop_at and not killed and time.monotonic() - stop_at > STOP_GRACE_SECONDS:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(pid, signal.SIGKILL)
                killed = True

            done, st = os.waitpid(pid, os.WNOHANG)
            if done:
                status = st
                break

        if status is None:
            _, status = os.waitpid(pid, 0)
        os.close(fd)
        self._child_fd = None
        code = os.waitstatus_to_exitcode(status)
        monitor.feed(watcher.poll(force=True), final=True)
        session_id = monitor.session_id or session_id
        if decision is None:
            return code, None, session_id

        _write_all(stdout_fd, TERMINAL_RESET)
        name, earliest = target
        if name is None:
            name = self._wait_for_account(earliest)
            if name is None:
                return code, None, session_id
        if name != account:
            self.store.activate(name)
        self.say(f"{decision.reason}：{account or '?'} → {name}")
        prompt = (
            self.settings["continue_prompt"] if decision.hard and self.settings["auto_continue"] else None
        )
        return code, self.interactive_argv(session_id, prompt=prompt), session_id

    def _wait_for_account(self, earliest: float | None) -> str | None:
        """on_all_exhausted=wait: sleep until an account frees up; Ctrl-C/Ctrl-D cancels."""
        stdin_fd = sys.stdin.fileno()
        while True:
            until = (earliest or time.time() + 600) + 5
            self.say(f"所有帳號都已達門檻，等待至 {fmt_time(until)}（Ctrl-C 取消）")
            while time.time() < until:
                ready, _, _ = select.select([stdin_fd], [], [], 1.0)
                if ready and os.read(stdin_fd, 64) in (b"\x03", b"\x04"):
                    self.say("已取消等待")
                    return None
            name, earliest = choose_next(self.store.usages(), None, self.threshold, time.time())
            if name:
                return name

    # ---- non-interactive -----------------------------------------------------------

    def run_exec(self, prompt: str) -> int:
        self.preflight()
        argv = [self.paths.codex_bin, "exec", *self.codex_flags, prompt]
        session_id: str | None = None
        code = 1
        for _ in range(len(self.store.usages()) + 1):
            account = self.store.current()
            watcher = RolloutWatcher(self.paths.sessions_dir)
            monitor = Monitor(
                self.store,
                account,
                self.settings,
                self.cwd,
                session_id,
            )
            started = time.time()
            proc = subprocess.Popen(argv)
            monitor.owner = ThreadOwner(self.paths.codex_home, proc.pid, started)
            while proc.poll() is None:
                monitor.feed(watcher.poll())
                time.sleep(0.25)
            monitor.feed(watcher.poll(force=True), final=True)
            code = proc.returncode
            session_id = monitor.session_id or session_id

            if monitor.hard:
                name, earliest = self._choose(account, Decision(monitor.hard, True))
                if name is None:
                    self.say(f"{monitor.hard}；所有帳號都已達門檻，最早 {fmt_time(earliest)} 可用")
                    return code or 1
                self.store.activate(name)
                self.say(f"{monitor.hard}：{account or '?'} → {name}，重試")
                if session_id:
                    argv = [
                        self.paths.codex_bin,
                        "exec",
                        *self.codex_flags,
                        "resume",
                        session_id,
                        self.settings["continue_prompt"],
                    ]
                continue
            if monitor.soft:
                name, _ = self._choose(account, Decision(monitor.soft, False))
                if name:
                    self.store.activate(name)
                    self.say(f"{monitor.soft}：下次執行改用 {name}")
            break
        self.store.sync_live()
        return code
