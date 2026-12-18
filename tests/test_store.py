import pytest
from conftest import make_auth

from codex_rotate.auth import identity_of
from codex_rotate.store import StoreError


def test_identity_of_reads_user_account_email():
    ident = identity_of(make_auth("alice", account="ws-1"))
    assert ident.key == "user-alice:ws-1"
    assert ident.email == "alice@example.com"
    assert ident.plan == "plus"


def test_register_same_account_twice_updates_existing_entry(store):
    assert store.register("acc1", make_auth("alice")) == ("acc1", True)
    assert store.register("other", make_auth("alice", refresh="r1")) == ("acc1", False)
    assert b"r1" in store.account_file("acc1").read_bytes()
    with pytest.raises(StoreError):
        store.register("acc1", make_auth("bob"))


def test_same_workspace_different_users_are_distinct(store):
    store.register("a", make_auth("alice", account="team"))
    assert store.register("b", make_auth("bob", account="team")) == ("b", True)


def test_activate_saves_rotated_tokens_back_before_swapping(store, paths):
    store.register("acc1", make_auth("alice", refresh="old"))
    store.register("acc2", make_auth("bob"))
    # Codex refreshed alice's token in the live file
    paths.live_auth.write_bytes(make_auth("alice", refresh="new"))
    store.activate("acc2")
    assert b"new" in store.account_file("acc1").read_bytes()
    assert identity_of(paths.live_auth.read_bytes()).email == "bob@example.com"
    assert store.current() == "acc2"
    assert oct(paths.live_auth.stat().st_mode & 0o777) == "0o600"


def test_activate_backs_up_unregistered_live_auth(store, paths):
    store.register("acc1", make_auth("alice"))
    paths.live_auth.write_bytes(make_auth("stranger"))
    store.activate("acc1")
    backups = list((store.dir / "backup").iterdir())
    assert len(backups) == 1
    assert identity_of(backups[0].read_bytes()).email == "stranger@example.com"


def test_settings_validation(store):
    store.set_setting("threshold", "90")
    assert store.settings()["threshold"] == 90.0
    with pytest.raises(StoreError):
        store.set_setting("on_all_exhausted", "panic")


def test_settings_removed_in_newer_versions_are_dropped(store):
    state = store.load_state()
    state["settings"].update(output_scan=True, threshold=80.0)
    store.save_state(state)
    assert "output_scan" not in store.settings() and store.settings()["threshold"] == 80.0
