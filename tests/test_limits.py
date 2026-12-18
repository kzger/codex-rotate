from codex_rotate import limits

NOW = 1_000_000.0


def usage(p, s=0.0, p_reset=NOW + 100, s_reset=NOW + 1000, reached=None):
    return {
        "primary": {"used_percent": p, "window_minutes": 300, "resets_at": p_reset},
        "secondary": {"used_percent": s, "window_minutes": 10080, "resets_at": s_reset},
        "reached_until": reached,
        "observed_at": NOW,
    }


def test_effective_used_ignores_windows_that_already_reset():
    assert limits.effective_used(usage(99, 30, p_reset=NOW - 1), NOW) == 30
    assert limits.effective_used(None, NOW) == 0


def test_reached_until_counts_as_full_until_it_passes():
    u = usage(50, reached=NOW + 10)
    assert limits.effective_used(u, NOW) == 100
    # after reached_until passes, the still-open primary window value applies again
    assert limits.effective_used(u, NOW + 11) == 50


def test_choose_next_prefers_least_used_other_account():
    usages = {"a": usage(96), "b": usage(40), "c": None}
    assert limits.choose_next(usages, "a", 95, NOW) == ("c", None)
    usages["c"] = usage(60)
    assert limits.choose_next(usages, "a", 95, NOW) == ("b", None)


def test_choose_next_reports_earliest_availability_when_all_exhausted():
    usages = {"a": usage(99, p_reset=NOW + 500), "b": usage(97, p_reset=NOW + 200)}
    assert limits.choose_next(usages, "a", 95, NOW) == (None, NOW + 200)


def test_usage_from_rate_limits_marks_reached_with_reset_of_fullest_window():
    rl = {
        "primary": {"used_percent": 100, "window_minutes": 300, "resets_at": NOW + 300},
        "secondary": {"used_percent": 20, "window_minutes": 10080, "resets_at": NOW + 9000},
        "rate_limit_reached_type": "primary",
    }
    u = limits.usage_from_rate_limits(rl, NOW)
    assert u["reached_until"] == NOW + 300
    assert limits.max_used(rl) == 100


def test_block_time_ignores_windows_that_are_not_full():
    # 5h window already reset, weekly at 65%: must not block the account until the weekly reset.
    u = usage(100, 65, p_reset=NOW - 10, s_reset=NOW + 500_000)
    assert limits.mark_exhausted(u, NOW)["reached_until"] == NOW + 3600
