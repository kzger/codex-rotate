import json

import pytest
from conftest import make_auth

from codex_rotate.codexargs import parse
from codex_rotate.runner import Rotator

SID = "01a26a2a-1def-7db2-9717-a119ab8c8c92"
LIMIT = {"type": "task_complete", "error": {"codex_error_info": "usage_limit_exceeded"}}
STARTED = {"type": "task_started"}
DONE = {"type": "task_complete"}


@pytest.fixture
def should(paths, store):
    store.register("acc1", make_auth("alice"))
    paths.live_auth.write_bytes(make_auth("alice"))
    store.set_setting("auto_continue", "true")

    def check(events, argv=("resume", SID)):
        lines = [{"type": "session_meta", "payload": {"id": SID}}]
        lines += [{"type": "event_msg", "payload": e} for e in events]
        name = f"rollout-x-{SID}_01a27db2-b312-75d1-927b-6f7b44675b69.jsonl"
        (paths.sessions_dir / name).write_text("".join(json.dumps(x) + "\n" for x in lines))
        return Rotator(paths, store, [])._should_continue(parse(list(argv)))

    return check


def test_continues_only_when_the_last_turn_hit_the_limit(should):
    assert should([STARTED, LIMIT])
    assert not should([STARTED, LIMIT, STARTED, DONE])
    assert not should([STARTED, DONE])
    assert not should([])


def test_user_prompt_picker_and_fork_are_left_alone(should):
    for argv in (["resume", SID, "do this"], ["resume"], ["resume", "--last"], ["fork", SID]):
        assert not should([STARTED, LIMIT], argv), argv


def test_needs_the_setting_and_an_available_account(should, store):
    store.mark_exhausted("acc1")
    assert not should([STARTED, LIMIT])
    store.record_usage("acc1", {"primary": {"used_percent": 5}})
    assert should([STARTED, LIMIT])
    store.set_setting("auto_continue", "false")
    assert not should([STARTED, LIMIT])
