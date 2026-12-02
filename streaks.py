"""Pure streak calculations (no Discord / DB dependencies, easy to test).

Daily streak  = consecutive calendar days with at least one log.
Weekly streak = consecutive weeks (Monday-Sunday) with at least one log.

A *current* streak stays alive until the period after the next one has
started, e.g. if you logged yesterday but not yet today your daily streak is
still alive (you have until midnight to keep it going).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Iterable


@dataclass(frozen=True)
class StreakStats:
    current_daily: int
    longest_daily: int
    current_weekly: int
    longest_weekly: int


def week_start(d: date) -> date:
    """Monday of the week containing ``d``."""
    return d - timedelta(days=d.weekday())


def _streaks(units: set[date], step: timedelta, current_unit: date) -> tuple[int, int]:
    """Return (current, longest) streak over a set of period-start dates."""
    if not units:
        return 0, 0

    # Longest run of consecutive units.
    longest = run = 0
    prev: date | None = None
    for u in sorted(units):
        run = run + 1 if prev is not None and u - prev == step else 1
        longest = max(longest, run)
        prev = u

    # Current run: must include this period or the previous one.
    if current_unit in units:
        cursor = current_unit
    elif current_unit - step in units:
        cursor = current_unit - step
    else:
        return 0, longest

    current = 0
    while cursor in units:
        current += 1
        cursor -= step
    return current, longest


def compute_streaks(log_dates: Iterable[date], today: date) -> StreakStats:
    days = set(log_dates)
    weeks = {week_start(d) for d in days}
    cur_d, long_d = _streaks(days, timedelta(days=1), today)
    cur_w, long_w = _streaks(weeks, timedelta(weeks=1), week_start(today))
    return StreakStats(cur_d, long_d, cur_w, long_w)
