from codex_rotate.codexargs import parse
from codex_rotate.runner import Rotator

SID = "01a26a2a-1def-7db2-9717-a119ab8c8c92"


def test_plain_launch_keeps_flags_and_prompt():
    launch = parse(["-m", "gpt-5", "--search", "fix the bug"])
    assert launch.subcommand is None and not launch.passthrough
    assert launch.args == ["-m", "gpt-5", "--search", "fix the bug"]
    assert launch.flags == ["-m", "gpt-5", "--search"]


def test_resume_picker_has_no_session_id():
    launch = parse(["resume"])
    assert launch.subcommand == "resume" and launch.args == [] and launch.session_id is None


def test_resume_by_id_and_last():
    launch = parse(["resume", "-c", "x=1", SID, "go on"])
    assert launch.session_id == SID
    assert launch.args == ["-c", "x=1", SID, "go on"] and launch.flags == ["-c", "x=1"]
    launch = parse(["resume", "--last", "--all"])
    assert launch.session_id is None and launch.flags == [] and launch.args == ["--last", "--all"]


def test_resume_by_name_is_not_a_session_id():
    assert parse(["resume", "my-session"]).session_id is None


def test_fork_never_presets_session_id():
    launch = parse(["fork", SID])
    assert launch.subcommand == "fork" and launch.session_id is None


def test_other_subcommands_and_help_pass_through():
    for argv in (["login"], ["exec", "hi"], ["mcp", "list"], ["--help"], ["resume", "-h"], ["-V"]):
        assert parse(argv).passthrough, argv
    assert parse(["login"]).args == ["login"]


def test_prompt_that_looks_like_subcommand_after_flag_is_a_prompt():
    launch = parse(["-m", "x", "review"])
    assert not launch.passthrough and launch.args == ["-m", "x", "review"]


def test_legacy_spellings():
    assert parse(["--last"]).args == ["--last"] and parse(["--last"]).subcommand == "resume"
    launch = parse(["--resume", SID, "--", "--model", "x"])
    assert launch.subcommand == "resume" and launch.session_id == SID
    assert launch.args == [SID, "--model", "x"] and launch.flags == ["--model", "x"]
    launch = parse(["--prompt", "hi", "--", "-m", "x"])
    assert launch.subcommand is None and launch.args == ["hi", "-m", "x"]


def test_launch_argv_inserts_no_daemon_after_subcommand(paths, store):
    r = Rotator(paths, store, [])
    bin_ = paths.codex_bin
    assert r.launch_argv(parse(["resume"])) == [bin_, "resume", "--no-daemon"]
    assert r.launch_argv(parse(["-m", "x", "hi"])) == [bin_, "--no-daemon", "-m", "x", "hi"]
    assert r.launch_argv(parse(["fork", "--no-daemon", "--last"])).count("--no-daemon") == 1
