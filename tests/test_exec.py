import json

from conftest import make_auth

from codex_rotate.auth import identity_of
from codex_rotate.runner import Rotator


def calls(paths):
    return [json.loads(x) for x in (paths.codex_home / "calls.jsonl").read_text().splitlines()]


def test_exec_switches_account_and_resumes_when_limit_hit(paths, store, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FAKE_CODEX_EXHAUSTED", "alice")
    store.register("acc1", make_auth("alice"))
    store.register("acc2", make_auth("bob"))
    paths.live_auth.write_bytes(make_auth("alice"))

    code = Rotator(paths, store, ["--json"]).run_exec("do it")

    assert code == 0
    first, second = calls(paths)
    assert first == {"argv": ["exec", "--json", "do it"], "user": "alice"}
    assert second["user"] == "bob"
    assert second["argv"][:3] == ["exec", "--json", "resume"]
    assert identity_of(paths.live_auth.read_bytes()).email == "bob@example.com"
    assert store.usages()["acc1"]["reached_until"]


def test_exec_gives_up_when_every_account_is_exhausted(paths, store, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FAKE_CODEX_EXHAUSTED", "alice,bob")
    store.register("acc1", make_auth("alice"))
    store.register("acc2", make_auth("bob"))
    paths.live_auth.write_bytes(make_auth("alice"))

    assert Rotator(paths, store, []).run_exec("do it") != 0
    assert [c["user"] for c in calls(paths)] == ["alice", "bob"]


def test_interactive_argv_adds_no_daemon_to_launch_and_resume(paths, store):
    r = Rotator(paths, store, ["--model", "x"])
    bin_ = paths.codex_bin
    assert r.interactive_argv() == [bin_, "--no-daemon", "--model", "x"]
    assert r.interactive_argv(last=True) == [bin_, "resume", "--no-daemon", "--model", "x", "--last"]
    assert r.interactive_argv("sid", prompt="go") == [
        bin_,
        "resume",
        "--no-daemon",
        "--model",
        "x",
        "sid",
        "go",
    ]


def test_interactive_argv_respects_setting_and_explicit_flag(paths, store):
    assert Rotator(paths, store, ["--no-daemon"]).interactive_argv().count("--no-daemon") == 1
    store.set_setting("no_daemon", "false")
    assert "--no-daemon" not in Rotator(paths, store, []).interactive_argv("sid")
