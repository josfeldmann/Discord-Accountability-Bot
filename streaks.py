"""Pure streak calculations (no Discord / DB dependencies, easy to test).

Weekly streak = consecutive weeks (Monday-Sunday) with at least one log.

A *current* streak stays alive until the week after the next one has started,
e.g. if you logged last week but not yet this week, your streak is still alive
(you have until Sunday night to keep it going).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Iterable

ONE_WEEK = timedelta(weeks=1)


@dataclass(frozen=True)
class StreakStats:
    current_weekly: int
    longest_weekly: int


def week_start(d: date) -> date:
    """Monday of the week containing ``d``."""
    return d - timedelta(days=d.weekday())


def compute_streaks(log_dates: Iterable[date], today: date) -> StreakStats:
    weeks = {week_start(d) for d in log_dates}
    if not weeks:
        return StreakStats(0, 0)

    # Longest run of consecutive weeks.
    longest = run = 0
    prev: date | None = None
    for w in sorted(weeks):
        run = run + 1 if prev is not None and w - prev == ONE_WEEK else 1
        longest = max(longest, run)
        prev = w

    # Current run: must include this week or last week.
    this_week = week_start(today)
    if this_week in weeks:
        cursor = this_week
    elif this_week - ONE_WEEK in weeks:
        cursor = this_week - ONE_WEEK
    else:
        return StreakStats(0, longest)

    current = 0
    while cursor in weeks:
        current += 1
        cursor -= ONE_WEEK
    return StreakStats(current, longest)
