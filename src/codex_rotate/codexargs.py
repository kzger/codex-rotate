"""Parse a plain `codex ...` command line so `alias codex='codex-rotate run'` is a drop-in.

Codex 0.177 TUI forms handled here:
  codex [OPTIONS] [PROMPT]
  codex resume [OPTIONS] [SESSION_ID|--last] [PROMPT]   (no id and no --last: picker)
  codex fork   [OPTIONS] [SESSION_ID|--last] [PROMPT]
Any other subcommand (login, exec, mcp, ...) is handed to codex unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .sessions import UUID_RE

# Options that take a separate value (`-m gpt-5` but not `-m=gpt-5`).
VALUE_OPTIONS = frozenset(
    {
        "-c", "--config", "--enable", "--disable", "--remote", "--remote-auth-token-env", "--env",
        "-i", "--image", "-m", "--model", "--local-provider", "-p", "--profile", "-s", "--sandbox",
        "-C", "--cd", "--add-dir", "-a", "--ask-for-approval",
    }
)  # fmt: skip
# Options that only select which session to open; dropped when resuming by id after a switch.
PICKER_OPTIONS = frozenset({"--last", "--all", "--include-non-interactive"})
SESSION_SUBCOMMANDS = frozenset({"resume", "fork"})
# Top-level codex subcommands that are not a TUI session: run them as-is.
OTHER_SUBCOMMANDS = frozenset(
    {
        "agents", "exec", "e", "review", "login", "logout", "mcp", "plugin", "app-server",
        "remote-control", "completion", "update", "doctor", "sandbox", "debug", "queue", "archive",
        "delete", "migrate-rollouts", "migrate-nfs-db", "unarchive", "exec-server", "features", "help",
    }
)  # fmt: skip
INFO_FLAGS = frozenset({"-h", "--help", "-V", "--version"})


@dataclass
class Launch:
    subcommand: str | None = None  # None, "resume" or "fork"
    args: list[str] = field(default_factory=list)  # tokens after the subcommand, as given
    flags: list[str] = field(default_factory=list)  # options reused on every resume after a switch
    session_id: str | None = None  # explicit session UUID given to `resume`
    has_prompt: bool = False  # `resume ID PROMPT`: the user already says what to do next
    passthrough: bool = False  # not a TUI session: exec codex unchanged


def parse(argv: list[str]) -> Launch:
    """Parse the tokens after `codex-rotate run`.

    Also accepts the older wrapper spellings: `--prompt TEXT`, `--resume ID`, `--last`, and codex
    options after `--`.
    """
    extra: list[str] = []
    if "--" in argv:
        i = argv.index("--")
        argv, extra = argv[:i], argv[i + 1 :]
    argv = _translate_legacy(argv)

    flags: list[str] = []
    positionals: list[str] = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in INFO_FLAGS:
            return Launch(args=argv, passthrough=True)
        if tok.startswith("-") and tok != "-":
            group = [tok]
            if tok in VALUE_OPTIONS and i + 1 < len(argv):
                group.append(argv[i + 1])
                i += 1
            if tok not in PICKER_OPTIONS:
                flags += group
        else:
            if not positionals and not flags and tok in OTHER_SUBCOMMANDS:
                return Launch(args=argv + (["--", *extra] if extra else []), passthrough=True)
            positionals.append(tok)
        i += 1

    launch = Launch(flags=flags + extra)
    if positionals and positionals[0] in SESSION_SUBCOMMANDS:
        launch.subcommand = positionals[0]
        argv = list(argv)
        argv.remove(launch.subcommand)
        if (
            launch.subcommand == "resume"
            and "--last" not in argv
            and len(positionals) > 1
            and UUID_RE.fullmatch(positionals[1] + ".jsonl")
        ):
            launch.session_id = positionals[1]
            launch.has_prompt = len(positionals) > 2
    launch.args = argv + extra
    return launch


def _translate_legacy(argv: list[str]) -> list[str]:
    out: list[str] = []
    front: list[str] = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in ("--prompt", "--resume") and i + 1 < len(argv):
            if tok == "--prompt":
                out.append(argv[i + 1])
            else:
                front = ["resume", argv[i + 1]]
            i += 2
            continue
        if tok.startswith(("--prompt=", "--resume=")):
            key, value = tok.split("=", 1)
            if key == "--prompt":
                out.append(value)
            else:
                front = ["resume", value]
        elif tok == "--last" and "resume" not in argv and "fork" not in argv:
            front = ["resume", "--last"]
        else:
            out.append(tok)
        i += 1
    return front + out
