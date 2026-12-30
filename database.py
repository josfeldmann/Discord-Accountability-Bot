"""SQLite storage for the accountability bot."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path

from streaks import compute_streaks, week_start

# Points earned for the first log of each week.
POINTS_PER_WEEK = 10
# Streak bonus on the weekly points: (streak - 1), counting at most this many weeks.
# Streak 2 -> +1, 3 -> +2, 4 -> +3, 5 or more -> +4.
STREAK_BONUS_MAX_WEEKS = 5
# Admin-awarded points.
EVENT_ATTENDANCE_POINTS = 5
PRESENTATION_POINTS = 50

# Counters stored per member, added to older databases automatically.
COUNTER_COLUMNS = ("events_attended", "presentations")


def streak_bonus(streak: int) -> int:
    """Extra points on top of POINTS_PER_WEEK for a weekly streak of ``streak``."""
    return max(0, min(streak, STREAK_BONUS_MAX_WEEKS) - 1)

SCHEMA = """
CREATE TABLE IF NOT EXISTS guild_config (
    guild_id        INTEGER PRIMARY KEY,
    log_channel_id  INTEGER,
    role_id         INTEGER
);

CREATE TABLE IF NOT EXISTS members (
    guild_id      INTEGER NOT NULL,
    user_id       INTEGER NOT NULL,
    registered    INTEGER NOT NULL DEFAULT 1,
    remind        INTEGER NOT NULL DEFAULT 1,
    registered_at TEXT    NOT NULL,
    points        INTEGER NOT NULL DEFAULT 0,
    events_attended INTEGER NOT NULL DEFAULT 0,
    presentations   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, user_id)
);

"""

# Only *when* someone logged is stored, never what they wrote.
LOGS_SCHEMA = """
CREATE TABLE IF NOT EXISTS {name} (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id   INTEGER NOT NULL,
    user_id    INTEGER NOT NULL,
    log_date   TEXT    NOT NULL,   -- local calendar date, YYYY-MM-DD
    created_at TEXT    NOT NULL    -- UTC ISO timestamp
);
"""

LOGS_INDEX = "CREATE INDEX IF NOT EXISTS idx_logs_member ON logs (guild_id, user_id, log_date);"
LOGS_COLUMNS = {"id", "guild_id", "user_id", "log_date", "created_at"}


class Database:
    def __init__(self, path: str | Path):
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA + LOGS_SCHEMA.format(name="logs"))
        self._drop_old_log_columns()
        self._add_points_column()
        self._add_counter_columns()
        self.conn.execute(LOGS_INDEX)
        self.conn.commit()

    def _drop_old_log_columns(self) -> None:
        """Remove message text (and any other extra columns) from older databases.

        Older versions stored each log's text. This rebuilds the table with only
        the timestamp columns, then VACUUMs so the deleted text is wiped from the
        file on disk rather than just marked as free space.
        """
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(logs)")}
        if columns <= LOGS_COLUMNS:
            return
        keep = ", ".join(sorted(LOGS_COLUMNS))
        self.conn.executescript(
            "BEGIN;"
            + LOGS_SCHEMA.format(name="logs_new")
            + f"INSERT INTO logs_new ({keep}) SELECT {keep} FROM logs;"
            "DROP TABLE logs;"
            "ALTER TABLE logs_new RENAME TO logs;"
            "COMMIT;"
        )
        self.conn.execute("VACUUM")

    def _add_points_column(self) -> None:
        """Add ``members.points`` to older databases and backfill it.

        Members get POINTS_PER_WEEK for every past week they logged in, matching
        what they would have earned if points had existed all along.
        """
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(members)")}
        if "points" in columns:
            return
        self.conn.execute("ALTER TABLE members ADD COLUMN points INTEGER NOT NULL DEFAULT 0")
        weeks: dict[tuple[int, int], set[date]] = {}
        for row in self.conn.execute("SELECT DISTINCT guild_id, user_id, log_date FROM logs"):
            key = (row["guild_id"], row["user_id"])
            weeks.setdefault(key, set()).add(week_start(date.fromisoformat(row["log_date"])))
        self.conn.executemany(
            "UPDATE members SET points = ? WHERE guild_id = ? AND user_id = ?",
            [(len(w) * POINTS_PER_WEEK, g, u) for (g, u), w in weeks.items()],
        )
        self.conn.commit()

    def _add_counter_columns(self) -> None:
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(members)")}
        for name in COUNTER_COLUMNS:
            if name not in columns:
                self.conn.execute(
                    f"ALTER TABLE members ADD COLUMN {name} INTEGER NOT NULL DEFAULT 0")
        self.conn.commit()

    def backup_to(self, path: str | Path) -> None:
        """Write a consistent copy of the live database to ``path``."""
        dest = sqlite3.connect(path)
        try:
            self.conn.backup(dest)
        finally:
            dest.close()

    # ---------- guild config ----------
    def set_config(self, guild_id: int, log_channel_id: int, role_id: int) -> None:
        self.conn.execute(
            """INSERT INTO guild_config (guild_id, log_channel_id, role_id)
               VALUES (?, ?, ?)
               ON CONFLICT(guild_id) DO UPDATE SET
                   log_channel_id = excluded.log_channel_id,
                   role_id        = excluded.role_id""",
            (guild_id, log_channel_id, role_id),
        )
        self.conn.commit()

    def get_config(self, guild_id: int) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM guild_config WHERE guild_id = ?", (guild_id,)
        ).fetchone()

    def all_configs(self) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM guild_config").fetchall()

    # ---------- members ----------
    def get_member(self, guild_id: int, user_id: int) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM members WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ).fetchone()

    def is_registered(self, guild_id: int, user_id: int) -> bool:
        row = self.get_member(guild_id, user_id)
        return bool(row and row["registered"])

    def register(self, guild_id: int, user_id: int) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            """INSERT INTO members (guild_id, user_id, registered, remind, registered_at)
               VALUES (?, ?, 1, 1, ?)
               ON CONFLICT(guild_id, user_id) DO UPDATE SET registered = 1""",
            (guild_id, user_id, now),
        )
        self.conn.commit()

    def unregister(self, guild_id: int, user_id: int) -> None:
        # History is kept so stats survive re-registering.
        self.conn.execute(
            "UPDATE members SET registered = 0 WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        self.conn.commit()

    def set_remind(self, guild_id: int, user_id: int, remind: bool) -> None:
        self.conn.execute(
            "UPDATE members SET remind = ? WHERE guild_id = ? AND user_id = ?",
            (int(remind), guild_id, user_id),
        )
        self.conn.commit()

    def reminder_recipients(self, guild_id: int, week_start: date) -> list[int]:
        """Registered members with reminders on who haven't logged since ``week_start``."""
        rows = self.conn.execute(
            """SELECT m.user_id FROM members m
               WHERE m.guild_id = ? AND m.registered = 1 AND m.remind = 1
                 AND NOT EXISTS (
                     SELECT 1 FROM logs l
                     WHERE l.guild_id = m.guild_id AND l.user_id = m.user_id
                       AND l.log_date >= ?)""",
            (guild_id, week_start.isoformat()),
        ).fetchall()
        return [r["user_id"] for r in rows]

    def registered_members(self, guild_id: int) -> list[int]:
        rows = self.conn.execute(
            "SELECT user_id FROM members WHERE guild_id = ? AND registered = 1",
            (guild_id,),
        ).fetchall()
        return [r["user_id"] for r in rows]

    # ---------- points ----------
    def get_points(self, guild_id: int, user_id: int) -> int:
        row = self.get_member(guild_id, user_id)
        return row["points"] if row else 0

    def set_points(self, guild_id: int, user_id: int, points: int) -> None:
        self.conn.execute(
            "UPDATE members SET points = ? WHERE guild_id = ? AND user_id = ?",
            (points, guild_id, user_id),
        )
        self.conn.commit()

    def award(self, guild_id: int, user_ids: list[int], points: int, counter: str) -> None:
        """Give each member ``points`` and add 1 to their ``counter`` column."""
        if counter not in COUNTER_COLUMNS:
            raise ValueError(counter)
        with self.conn:
            self.conn.executemany(
                f"UPDATE members SET points = points + ?, {counter} = {counter} + 1 "
                "WHERE guild_id = ? AND user_id = ?",
                [(points, guild_id, uid) for uid in user_ids],
            )

    # ---------- logs ----------
    def add_log(self, guild_id: int, user_id: int, log_date: date) -> tuple[int, int]:
        """Record a log. Returns (weekly points, streak bonus) awarded.

        The member's first log of a week earns POINTS_PER_WEEK plus a streak
        bonus based on their weekly streak including this week; later logs
        that week earn (0, 0)."""
        first_this_week = not self.conn.execute(
            "SELECT 1 FROM logs WHERE guild_id = ? AND user_id = ? AND log_date >= ? "
            "AND log_date <= ? LIMIT 1",
            (guild_id, user_id, week_start(log_date).isoformat(), log_date.isoformat()),
        ).fetchone()
        base = bonus = 0
        if first_this_week:
            streak = compute_streaks(self.log_dates(guild_id, user_id) + [log_date],
                                     log_date).current_weekly
            base, bonus = POINTS_PER_WEEK, streak_bonus(streak)
        awarded = base + bonus
        with self.conn:  # one transaction: the log and its points land together
            self.conn.execute(
                """INSERT INTO logs (guild_id, user_id, log_date, created_at)
                   VALUES (?, ?, ?, ?)""",
                (guild_id, user_id, log_date.isoformat(),
                 datetime.now(timezone.utc).isoformat()),
            )
            if awarded:
                self.conn.execute(
                    "UPDATE members SET points = points + ? WHERE guild_id = ? AND user_id = ?",
                    (awarded, guild_id, user_id),
                )
        return base, bonus

    def total_logs(self, guild_id: int, user_id: int) -> int:
        return self.conn.execute(
            "SELECT COUNT(*) FROM logs WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ).fetchone()[0]

    def log_dates(self, guild_id: int, user_id: int) -> list[date]:
        rows = self.conn.execute(
            "SELECT DISTINCT log_date FROM logs WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ).fetchall()
        return [date.fromisoformat(r["log_date"]) for r in rows]
