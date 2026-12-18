"""Usage-limit bookkeeping and the choice of which account to switch to.

Stored usage shape (per account, in state.json):
    {"primary": {"used_percent", "window_minutes", "resets_at"} | None,
     "secondary": {...} | None,
     "reached_until": epoch seconds | None,   # account known to be blocked until then
     "observed_at": epoch seconds}
"""

from __future__ import annotations

WINDOWS = ("primary", "secondary")
# Fallback block time when a limit was hit but no reset time is known.
UNKNOWN_RESET_SECONDS = 3600
# A window below this did not cause the limit, so its reset time says nothing about the block.
NEARLY_FULL_PERCENT = 90.0


def _window(d: object) -> dict | None:
    if not isinstance(d, dict) or d.get("used_percent") is None:
        return None
    return {
        "used_percent": float(d["used_percent"]),
        "window_minutes": d.get("window_minutes"),
        "resets_at": d.get("resets_at"),
    }


def max_used(rate_limits: dict) -> float:
    return max(
        (w["used_percent"] for k in WINDOWS if (w := _window(rate_limits.get(k)))),
        default=0.0,
    )


def _block_until(usage: dict, now: float) -> float:
    """Reset time of the fullest window still in effect, or a fallback guess."""
    live = [
        w
        for k in WINDOWS
        if (w := usage.get(k))
        and w["used_percent"] >= NEARLY_FULL_PERCENT
        and w.get("resets_at")
        and w["resets_at"] > now
    ]
    if live:
        return max(live, key=lambda w: w["used_percent"])["resets_at"]
    return now + UNKNOWN_RESET_SECONDS


def usage_from_rate_limits(rate_limits: dict, now: float) -> dict:
    usage = {k: _window(rate_limits.get(k)) for k in WINDOWS}
    usage["observed_at"] = now
    usage["reached_until"] = _block_until(usage, now) if rate_limits.get("rate_limit_reached_type") else None
    return usage


def mark_exhausted(usage: dict | None, now: float) -> dict:
    usage = dict(usage or {})
    usage["reached_until"] = _block_until(usage, now)
    usage["observed_at"] = now
    return usage


def effective_used(usage: dict | None, now: float) -> float:
    """Usage percent that still applies at `now` (windows that already reset count as 0)."""
    if not usage:
        return 0.0
    if (until := usage.get("reached_until")) and until > now:
        return 100.0
    best = 0.0
    for k in WINDOWS:
        w = usage.get(k)
        if not w:
            continue
        if w.get("resets_at") is not None and w["resets_at"] <= now:
            continue
        best = max(best, float(w.get("used_percent") or 0.0))
    return best


def available_at(usage: dict | None, threshold: float, now: float) -> float:
    """Earliest time this account drops below `threshold`."""
    if not usage:
        return now
    times = []
    if (until := usage.get("reached_until")) and until > now:
        times.append(until)
    for k in WINDOWS:
        w = usage.get(k)
        if w and w["used_percent"] >= threshold and w.get("resets_at") and w["resets_at"] > now:
            times.append(w["resets_at"])
    return max(times, default=now)


def choose_next(
    usages: dict[str, dict | None], current: str | None, threshold: float, now: float
) -> tuple[str | None, float | None]:
    """Pick the least-used other account below threshold.

    Returns (name, None) on success, or (None, earliest time any account frees up).
    """
    candidates = sorted(
        (effective_used(u, now), name)
        for name, u in usages.items()
        if name != current and effective_used(u, now) < threshold
    )
    if candidates:
        return candidates[0][1], None
    if not usages:
        return None, None
    return None, min(available_at(u, threshold, now) for u in usages.values())
