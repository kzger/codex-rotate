import json

from conftest import make_auth

from codex_rotate.monitor import Monitor
from codex_rotate.owner import ThreadOwner
from codex_rotate.sessions import RolloutWatcher

SID = "01a27268-e572-73a0-bc97-fafe76264fd0"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def line(kind, payload, line_type="event_msg"):
    body = {"type": kind, **payload} if line_type == "event_msg" else payload
    return json.dumps({"type": line_type, "payload": body}) + "\n"


def rate(used, reached=None):
    return {
        "rate_limits": {
            "limit_id": "codex",
            "primary": {"used_percent": used, "window_minutes": 300, "resets_at": 4102444800},
            "secondary": {"used_percent": 1, "window_minutes": 10080, "resets_at": 4102444800},
            "rate_limit_reached_type": reached,
        }
    }


def setup(paths, store, tmp_path):
    store.register("acc1", make_auth("alice"))
    paths.live_auth.write_bytes(make_auth("alice"))
    old = paths.sessions_dir / f"rollout-old-{SID}.jsonl"
    old.write_text(line("task_started", {}) + line("token_count", rate(99)))  # history
    watcher = RolloutWatcher(paths.sessions_dir, scan_interval=0)
    clock = Clock()
    mon = Monitor(store, "acc1", store.settings(), str(tmp_path), clock=clock)
    return old, watcher, clock, mon


def test_history_before_launch_is_ignored(paths, store, tmp_path):
    _, watcher, _, mon = setup(paths, store, tmp_path)
    mon.feed(watcher.poll())
    assert mon.soft is None and mon.decision() is None


def test_soft_switch_waits_for_turn_end_and_idle_grace(paths, store, tmp_path):
    old, watcher, clock, mon = setup(paths, store, tmp_path)
    with open(old, "a") as f:
        f.write(line("task_started", {}) + line("token_count", rate(96)))
    mon.feed(watcher.poll())
    assert mon.soft and mon.busy and mon.decision() is None
    assert store.usages()["acc1"]["primary"]["used_percent"] == 96
    with open(old, "a") as f:
        f.write(line("task_complete", {}))
    mon.feed(watcher.poll())
    assert mon.decision() is None
    clock.t += 3
    d = mon.decision()
    assert d and not d.hard
    assert mon.session_id == SID


def test_reached_limit_is_hard_and_immediate(paths, store, tmp_path):
    old, watcher, _, mon = setup(paths, store, tmp_path)
    with open(old, "a") as f:
        f.write(line("task_started", {}) + line("token_count", rate(100, "primary")))
    mon.feed(watcher.poll())
    d = mon.decision()
    assert d and d.hard


def test_new_main_session_in_cwd_is_tracked_subagents_map_to_parent(paths, store, tmp_path):
    _, watcher, _, mon = setup(paths, store, tmp_path)
    main_id = "11111111-1111-1111-1111-111111111111"
    sub_id = "22222222-2222-2222-2222-222222222222"
    (paths.sessions_dir / f"rollout-x-{main_id}.jsonl").write_text(
        line(None, {"id": main_id, "cwd": str(tmp_path)}, "session_meta")
    )
    (paths.sessions_dir / f"rollout-y-{sub_id}.jsonl").write_text(
        line(
            None,
            {"id": sub_id, "cwd": str(tmp_path), "thread_source": "subagent", "parent_thread_id": main_id},
            "session_meta",
        )
        + line("task_started", {})
    )
    mon.feed(watcher.poll())
    assert mon.session_id == main_id
    assert mon.busy  # subagent work counts as our session being busy


def test_output_scan_needs_a_turn_first(paths, store, tmp_path):
    old, watcher, _, mon = setup(paths, store, tmp_path)
    msg = b"\x1b[31m\xe2\x96\xa0 You've hit your \x1b[1musage limit.\x1b[0m"
    mon.feed_output(msg)  # replayed history on resume
    assert mon.hard is None
    with open(old, "a") as f:
        f.write(line("task_started", {}))
    mon.feed(watcher.poll())
    mon.feed_output(msg[:20])
    mon.feed_output(msg[20:])  # split across reads
    assert mon.hard


def test_subagent_finishing_first_does_not_make_main_turn_idle(paths, store, tmp_path):
    old, watcher, clock, mon = setup(paths, store, tmp_path)
    sub_id = "33333333-3333-3333-3333-333333333333"
    sub = paths.sessions_dir / f"rollout-z-{sub_id}.jsonl"
    with open(old, "a") as f:
        f.write(line("task_started", {}))
    mon.feed(watcher.poll())  # main turn starts before the subagent finishes
    sub.write_text(
        line(None, {"id": sub_id, "thread_source": "subagent", "parent_thread_id": SID}, "session_meta")
        + line("task_started", {})
        + line("token_count", rate(96))
        + line("task_complete", {})
    )
    mon.feed(watcher.poll())
    clock.t += 10
    assert mon.soft and mon.busy and mon.decision() is None  # main turn still running

    with open(old, "a") as f:
        f.write(line("task_complete", {}))
    mon.feed(watcher.poll())
    assert not mon.busy and mon.decision() is None  # idle grace starts now
    clock.t += 3
    assert mon.decision()


def test_main_finishing_while_subagent_runs_stays_busy(paths, store, tmp_path):
    old, watcher, clock, mon = setup(paths, store, tmp_path)
    sub_id = "44444444-4444-4444-4444-444444444444"
    sub = paths.sessions_dir / f"rollout-w-{sub_id}.jsonl"
    sub.write_text(
        line(None, {"id": sub_id, "thread_source": "subagent", "parent_thread_id": SID}, "session_meta")
        + line("task_started", {})
    )
    with open(old, "a") as f:
        f.write(line("task_started", {}) + line("token_count", rate(96)) + line("task_complete", {}))
    mon.feed(watcher.poll())
    clock.t += 10
    assert mon.busy and mon.decision() is None
    with open(sub, "a") as f:
        f.write(line("task_complete", {}))
    mon.feed(watcher.poll())
    clock.t += 3
    assert mon.decision()


def test_subagent_file_embedding_parent_meta_keeps_its_own_identity(paths, store, tmp_path):
    # Real Codex 0.177 subagent rollouts: own session_meta first, then the parent's.
    _, watcher, _, mon = setup(paths, store, tmp_path)
    other_cwd = str(tmp_path / "elsewhere")
    sub_id = "55555555-5555-5555-5555-555555555555"
    sub = paths.sessions_dir / f"rollout-v-{sub_id}.jsonl"
    sub.write_text(
        line(
            None,
            {"id": sub_id, "cwd": other_cwd, "thread_source": "subagent", "parent_thread_id": SID},
            "session_meta",
        )
        + line(None, {"id": SID, "cwd": other_cwd, "thread_source": "user"}, "session_meta")
        + line("task_started", {})
    )
    mon.session_id = SID
    mon.feed(watcher.poll())
    meta = mon.files[sub]
    assert meta.id == sub_id and meta.subagent and meta.root == SID
    assert mon.busy


def test_guardian_review_thread_on_resumed_session_maps_to_parent(paths, store, tmp_path):
    # `codex resume` (picker) appends to an old rollout; a guardian_review thread may start first.
    old, watcher, _, mon = setup(paths, store, tmp_path)
    gid = "33333333-3333-3333-3333-333333333333"
    (paths.sessions_dir / f"rollout-g-{gid}.jsonl").write_text(
        line(
            None,
            {"id": gid, "cwd": str(tmp_path), "thread_source": "guardian_review", "parent_thread_id": SID},
            "session_meta",
        )
        + line("task_started", {})
    )
    mon.feed(watcher.poll())
    assert mon.session_id == SID and mon.busy
    with open(old, "a") as f:
        f.write(line("task_started", {}))
    mon.feed(watcher.poll())
    assert mon.session_id == SID and len(mon.active_turns) == 2


OTHER = "66666666-6666-6666-6666-666666666666"


def log_db(home, rows):
    import sqlite3

    with sqlite3.connect(home / "logs_2.sqlite") as c:
        c.execute("CREATE TABLE IF NOT EXISTS logs (ts INTEGER, thread_id TEXT, process_uuid TEXT)")
        c.executemany("INSERT INTO logs VALUES (?, ?, ?)", rows)
    c.close()


def other_session(paths, cwd, used=99):
    path = paths.sessions_dir / f"rollout-o-{OTHER}.jsonl"
    path.write_text(
        line(None, {"id": OTHER, "cwd": cwd, "thread_source": "user"}, "session_meta")
        + line("task_started", {})
        + line("token_count", rate(used))
        + line("task_complete", {})
    )
    return path


def test_other_process_usage_is_not_attributed_to_us(paths, store, tmp_path):
    # Two terminals in the same directory on different accounts.
    old, watcher, clock, mon = setup(paths, store, tmp_path)
    mon.session_id = SID
    other_session(paths, str(tmp_path))
    mon.feed(watcher.poll())
    clock.t += 10
    assert mon.decision() is None and mon.session_id == SID
    assert store.usages()["acc1"] is None


def test_process_log_decides_ownership_when_session_is_unknown(paths, store, tmp_path):
    old, watcher, clock, mon = setup(paths, store, tmp_path)
    mon.owner = ThreadOwner(paths.codex_home, 4000001, 1000)
    log_db(paths.codex_home, [(1001, OTHER, "pid:4000002:x")])
    other_session(paths, str(tmp_path))
    with open(old, "a") as f:
        f.write(line("task_started", {}) + line("token_count", rate(96)) + line("task_complete", {}))
    mon.feed(watcher.poll())
    assert mon.session_id is None and mon.soft is None  # ours is not logged yet: wait
    log_db(paths.codex_home, [(1001, SID, "pid:4000001:y")])
    mon.feed(watcher.poll())
    assert mon.session_id == SID and "96%" in mon.soft


def test_new_session_in_our_process_replaces_the_tracked_one(paths, store, tmp_path):
    _, watcher, _, mon = setup(paths, store, tmp_path)
    mon.session_id = SID
    mon.owner = ThreadOwner(paths.codex_home, 4000001, 1000)
    log_db(paths.codex_home, [(1001, OTHER, "pid:4000001:y")])
    other_session(paths, "/elsewhere")
    mon.feed(watcher.poll())
    assert mon.session_id == OTHER and mon.soft


def test_out_of_credits_error_is_hard(paths, store, tmp_path):
    old, watcher, _, mon = setup(paths, store, tmp_path)
    error = {"message": "Your workspace is out of credits.", "codex_error_info": "usage_limit_exceeded"}
    with open(old, "a") as f:
        f.write(line("task_started", {}) + line("task_complete", {"error": error}))
    mon.feed(watcher.poll())
    assert mon.decision().hard


def test_suppressed_decision_is_retried_and_cleared_by_reset(paths, store, tmp_path):
    old, watcher, clock, mon = setup(paths, store, tmp_path)
    with open(old, "a") as f:
        f.write(line("task_started", {}) + line("token_count", rate(96)) + line("task_complete", {}))
    mon.feed(watcher.poll())
    clock.t += 3
    assert mon.decision()
    mon.suppress()
    assert mon.decision() is None
    clock.t += 61
    assert mon.decision()
    with open(old, "a") as f:
        f.write(line("token_count", rate(1)))
    mon.feed(watcher.poll())
    assert mon.decision() is None
