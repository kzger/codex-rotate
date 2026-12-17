import json
import sys
from dataclasses import replace

import pytest
from conftest import make_auth

from codex_rotate import probe
from codex_rotate.cli import cmd_resets
from codex_rotate.store import AccountStore

SERVER = """#!{python}
import json, os, sys
home = os.environ["CODEX_HOME"]
for line in sys.stdin:
    msg = json.loads(line)
    with open({log!r}, "a") as f:
        f.write(msg["method"] + "\\n")
    if msg["method"] == "initialize":
        print(json.dumps({{"id": msg["id"], "result": {{}}}}), flush=True)
    elif msg["method"] == "account/rateLimits/read":
        if {refresh!r}:
            path = os.path.join(home, "auth.json")
            auth = json.load(open(path)); auth["last_refresh"] = "new"
            json.dump(auth, open(path, "w"))
        print(json.dumps({{"id": msg["id"], **json.loads({reply!r})}}), flush=True)
"""
RESULT = {
    "rateLimits": {
        "limitId": "codex",
        "primary": {"usedPercent": 42, "windowDurationMins": 300, "resetsAt": 4102444800},
        "secondary": None,
    },
    "rateLimitResetCredits": {
        "availableCount": 3,
        "credits": [
            {"id": "b", "status": "available", "expiresAt": None},
            {"id": "a", "status": "available", "expiresAt": 4102444800, "title": "Full reset"},
        ],
    },
}


@pytest.fixture
def serve(paths, tmp_path):
    def build(reply, refresh=False):
        bin_ = tmp_path / "app-server-bin"
        log = tmp_path / "methods"
        bin_.write_text(
            SERVER.format(python=sys.executable, log=str(log), reply=json.dumps(reply), refresh=refresh)
        )
        bin_.chmod(0o755)
        store = AccountStore(replace(paths, codex_bin=str(bin_)))
        store.register("acc1", make_auth("alice"))
        return store, log

    return build


def test_resets_lists_expiry_updates_usage_and_never_consumes(serve, capsys):
    store, log = serve({"result": RESULT})
    assert cmd_resets(store, None) == 0
    out = capsys.readouterr().out
    assert "acc1  剩餘重置 3 次" in out and "另有 1 次未提供期限" in out
    assert out.index("2100/01/01") < out.index("無期限")
    assert store.usages()["acc1"]["primary"]["used_percent"] == 42
    assert log.read_text().split() == ["initialize", "initialized", "account/rateLimits/read"]
    assert not list(store.dir.glob("probe-*"))


def test_refreshed_tokens_are_kept_even_when_the_query_fails(serve, paths):
    store, _ = serve({"error": {"message": "nope"}}, refresh=True)
    paths.live_auth.write_bytes(store.account_file("acc1").read_bytes())
    with pytest.raises(probe.ProbeError, match="nope"):
        probe.query(store, "acc1")
    for path in (store.account_file("acc1"), paths.live_auth):
        assert json.loads(path.read_bytes())["last_refresh"] == "new"
        assert path.stat().st_mode & 0o777 == 0o600


def test_refreshed_tokens_do_not_overwrite_newer_ones(serve):
    store, _ = serve({"result": RESULT})
    before = store.account_file("acc1").read_bytes()
    newer = before + b"\n"
    store.account_file("acc1").write_bytes(newer)
    store.save_refreshed("acc1", before, before + b" ")
    assert store.account_file("acc1").read_bytes() == newer
