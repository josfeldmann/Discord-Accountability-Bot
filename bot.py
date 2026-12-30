"""Weekly accountability tracker Discord bot.

Logging
  A registered member @mentions the bot in a post in any channel. The bot reacts
  with 👍 and privately DMs them their updated weekly streak. The first log of
  each week earns POINTS_PER_WEEK points, plus a streak bonus.

Commands
  /setup <channel> <role>   (admins) choose the reminder channel and participant role
  /register                 join the program (gets the role)
  /unregister               leave the program (history is kept)
  /stats [member]           points, total logs and weekly streaks
  /reminders <on|off>       toggle the Sunday-noon reminder ping
  /reminder                 (admins) send the weekly reminder right now, for testing
  /leaderboard              top members by points
  /add-points <member> <n>  (admins) add points (negative to remove)
  /set-points <member> <n>  (admins) set a member's points
  /info                     describe the bot and list all commands
  /inpersonattendance <members>  (admins) +5 points and +1 event for each attendee
  /presentedgame <member>   (admins) +50 points and +1 presentation
  /backup                   (bot owner) download a copy of the database
"""

from __future__ import annotations

import logging
import os
import re
import sys
import tempfile
import time as time_mod
from pathlib import Path
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import discord
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv

from database import (EVENT_ATTENDANCE_POINTS, POINTS_PER_WEEK, PRESENTATION_POINTS,
                      STREAK_BONUS_MAX_WEEKS, Database, streak_bonus)
from streaks import StreakStats, compute_streaks, week_start

if sys.version_info < (3, 10):
    sys.exit("This bot needs Python 3.10 or newer. Pick a newer Python version on your host.")

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

if not os.getenv("DISCORD_TOKEN"):
    sys.exit("DISCORD_TOKEN is not set. Create a .env file next to bot.py "
             "(see .env.example) and put your bot token in it.")

TOKEN = os.environ["DISCORD_TOKEN"]
TZ = ZoneInfo(os.getenv("TIMEZONE", "UTC"))
# Relative paths are resolved next to bot.py, so the bot works from any directory.
DB_PATH = BASE_DIR / os.getenv("DATABASE_PATH", "accountability.db")
DEV_GUILD_ID = os.getenv("GUILD_ID")  # optional: instant command sync to one server

REMINDER_TIME = time(hour=12, minute=0, tzinfo=TZ)
SUNDAY = 6
LOGIN_RETRY_WAIT = 15 * 60  # seconds to wait after Discord rate-limits our IP

log = logging.getLogger("accountability")
db = Database(DB_PATH)


def today() -> date:
    return datetime.now(TZ).date()


def member_stats(guild_id: int, user_id: int) -> tuple[int, StreakStats]:
    total = db.total_logs(guild_id, user_id)
    streaks = compute_streaks(db.log_dates(guild_id, user_id), today())
    return total, streaks


class AccountabilityBot(commands.Bot):
    def __init__(self) -> None:
        # Default intents are enough: Discord always shows a bot the messages that
        # mention it, so the privileged Message Content intent isn't needed.
        intents = discord.Intents.default()
        super().__init__(command_prefix=commands.when_mentioned, intents=intents)

    async def setup_hook(self) -> None:
        if DEV_GUILD_ID:
            guild = discord.Object(id=int(DEV_GUILD_ID))
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()
        weekly_reminder.start()

    async def on_ready(self) -> None:
        log.info("Logged in as %s (timezone %s)", self.user, TZ)

    async def on_message(self, message: discord.Message) -> None:
        # Replaces commands.Bot's prefix-command handling: an @mention is a log.
        if message.author.bot or message.guild is None or not mentions_bot(message):
            return
        await record_mention_log(message)


bot = AccountabilityBot()


# ---------------------------------------------------------------- helpers

async def get_setup(interaction: discord.Interaction):
    """Return (log_channel, role) for this guild or reply with an error."""
    cfg = db.get_config(interaction.guild_id)
    channel = cfg and interaction.guild.get_channel(cfg["log_channel_id"])
    role = cfg and interaction.guild.get_role(cfg["role_id"])
    if not channel or not role:
        await interaction.response.send_message(
            "The bot isn't set up yet. An admin needs to run `/setup` first.",
            ephemeral=True,
        )
        return None, None
    return channel, role


def mentions_bot(message: discord.Message) -> bool:
    """True if the post explicitly @mentions the bot or its role.

    Uses the mentions typed in the text, so replying to one of the bot's
    messages (which pings it automatically) doesn't count as a log.
    """
    if bot.user.id in message.raw_mentions:
        return True
    self_role = message.guild.self_role
    return bool(self_role and self_role.id in message.raw_role_mentions)


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


async def send_private(message: discord.Message, text: str) -> None:
    """DM the author. If their DMs are closed, reply briefly in-channel instead."""
    try:
        await message.author.send(text)
    except discord.Forbidden:
        try:
            await message.reply(
                f"{text}\n-# Turn on DMs from server members to get this privately. "
                "This message deletes itself in 15 seconds.",
                delete_after=15, mention_author=True,
            )
        except discord.HTTPException:
            log.warning("Couldn't confirm log for %s in #%s", message.author, message.channel)


async def record_mention_log(message: discord.Message) -> None:
    guild_id, user = message.guild.id, message.author
    if not db.is_registered(guild_id, user.id):
        await send_private(
            message,
            "You're not registered for the accountability program yet. "
            "Use `/register` first, then @ me again to log.",
        )
        return

    # Only the timestamp is saved; the post's text is never stored.
    base, bonus = db.add_log(guild_id, user.id, today())
    total, s = member_stats(guild_id, user.id)
    points = db.get_points(guild_id, user.id)

    try:
        await message.add_reaction("👍")
    except discord.HTTPException:
        log.warning("Couldn't react in #%s (missing Add Reactions or Read Message "
                    "History permission?)", message.channel)

    await send_private(
        message,
        "✅ **Log Recorded - Weekly Checkin Complete**\n"
        f"Current Streak: {plural(s.current_weekly, 'week')}\n"
        f"Total Logs: {total}\n"
        f"Points: {points}" + points_note(base, bonus),
    )


def points_note(base: int, bonus: int) -> str:
    if not base:
        return ""
    return f" (+{base}, +{bonus} streak bonus)" if bonus else f" (+{base})"


def stats_embed(member: discord.Member, row, total: int,
                s: StreakStats) -> discord.Embed:
    points = row["points"]
    embed = discord.Embed(title=f"Accountability stats for {member.display_name}",
                          color=discord.Color.orange())
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.add_field(name="⭐ Points", value=str(points), inline=False)
    embed.add_field(name="📝 Total logs", value=str(total))
    embed.add_field(name="📅 Weekly streak", value=plural(s.current_weekly, "week"))
    embed.add_field(name="🏆 Longest streak", value=plural(s.longest_weekly, "week"))
    embed.add_field(name="🤝 Events attended", value=str(row["events_attended"]))
    embed.add_field(name="🎮 Games presented", value=str(row["presentations"]))
    return embed


# ---------------------------------------------------------------- commands

@bot.tree.command(description="Admin: set the reminder channel and the participant role.")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(channel="Where the Sunday reminders are posted",
                       role="Role given to registered members")
async def setup(interaction: discord.Interaction, channel: discord.TextChannel,
                role: discord.Role) -> None:
    me = interaction.guild.me
    problems = []
    if not channel.permissions_for(me).send_messages:
        problems.append(f"I can't send messages in {channel.mention}.")
    if not me.guild_permissions.manage_roles:
        problems.append("I need the **Manage Roles** permission.")
    elif role >= me.top_role:
        problems.append(f"My highest role must be above {role.mention} in the role list.")
    if role.managed or role.is_default():
        problems.append(f"{role.mention} can't be assigned to members.")
    if problems:
        await interaction.response.send_message("\n".join(problems), ephemeral=True)
        return

    db.set_config(interaction.guild_id, channel.id, role.id)
    await interaction.response.send_message(
        f"Setup complete. Sunday reminders go to {channel.mention}; "
        f"participants get {role.mention}.",
        ephemeral=True,
    )


@bot.tree.command(description="Join the weekly accountability program.")
@app_commands.guild_only()
async def register(interaction: discord.Interaction) -> None:
    channel, role = await get_setup(interaction)
    if not role:
        return
    if db.is_registered(interaction.guild_id, interaction.user.id):
        await interaction.response.send_message("You're already registered!", ephemeral=True)
        return

    await interaction.user.add_roles(role, reason="Registered for accountability program")
    db.register(interaction.guild_id, interaction.user.id)
    await interaction.response.send_message(
        f"Welcome to the accountability program! You now have {role.mention}.\n"
        f"To log progress, @mention {bot.user.mention} in a post in any channel. "
        "Sunday reminders are **on** — turn them off with `/reminders off`.",
        ephemeral=True,
    )


@bot.tree.command(description="Leave the accountability program (your history is kept).")
@app_commands.guild_only()
async def unregister(interaction: discord.Interaction) -> None:
    if not db.is_registered(interaction.guild_id, interaction.user.id):
        await interaction.response.send_message("You aren't registered.", ephemeral=True)
        return
    db.unregister(interaction.guild_id, interaction.user.id)
    cfg = db.get_config(interaction.guild_id)
    role = cfg and interaction.guild.get_role(cfg["role_id"])
    if role and role in interaction.user.roles:
        await interaction.user.remove_roles(role, reason="Left accountability program")
    await interaction.response.send_message(
        "You've left the program. Your stats are saved if you `/register` again.",
        ephemeral=True,
    )


@bot.tree.command(description="Show accountability stats for you or another member.")
@app_commands.guild_only()
@app_commands.describe(member="Whose stats to show (defaults to you)")
async def stats(interaction: discord.Interaction,
                member: discord.Member | None = None) -> None:
    member = member or interaction.user
    if not db.get_member(interaction.guild_id, member.id):
        await interaction.response.send_message(
            f"{member.display_name} hasn't registered.", ephemeral=True)
        return
    total, s = member_stats(interaction.guild_id, member.id)
    row = db.get_member(interaction.guild_id, member.id)
    await interaction.response.send_message(embed=stats_embed(member, row, total, s))


@bot.tree.command(description="Turn the Sunday-noon weekly reminder on or off.")
@app_commands.guild_only()
@app_commands.describe(setting="on or off")
@app_commands.choices(setting=[app_commands.Choice(name="on", value="on"),
                               app_commands.Choice(name="off", value="off")])
async def reminders(interaction: discord.Interaction,
                    setting: app_commands.Choice[str]) -> None:
    if not db.is_registered(interaction.guild_id, interaction.user.id):
        await interaction.response.send_message(
            "You need to `/register` first.", ephemeral=True)
        return
    on = setting.value == "on"
    db.set_remind(interaction.guild_id, interaction.user.id, on)
    await interaction.response.send_message(
        "You'll be pinged every Sunday at noon to post your weekly update."
        if on else "Sunday reminders turned off.",
        ephemeral=True,
    )


@bot.tree.command(description="Top members by points.")
@app_commands.guild_only()
async def leaderboard(interaction: discord.Interaction) -> None:
    rows = []
    for user_id in db.registered_members(interaction.guild_id):
        total, s = member_stats(interaction.guild_id, user_id)
        points = db.get_points(interaction.guild_id, user_id)
        rows.append((points, s.current_weekly, total, user_id))
    rows.sort(reverse=True)  # by points; ties broken by weekly streak, then total logs
    if not rows:
        await interaction.response.send_message("No one has registered yet.", ephemeral=True)
        return
    lines = [f"**{i}.** <@{uid}> — ⭐ {plural(p, 'point')} · 📅 {plural(w, 'week')} · "
             f"📝 {plural(t, 'log')}"
             for i, (p, w, t, uid) in enumerate(rows[:10], start=1)]
    embed = discord.Embed(title="Accountability leaderboard",
                          description="\n".join(lines), color=discord.Color.gold())
    embed.set_footer(text="⭐ points · 📅 weekly streak · 📝 total logs")
    await interaction.response.send_message(
        embed=embed, allowed_mentions=discord.AllowedMentions.none())


async def check_points_target(interaction: discord.Interaction,
                              member: discord.Member) -> bool:
    if db.is_registered(interaction.guild_id, member.id):
        return True
    await interaction.response.send_message(
        f"{member.mention} isn't registered, so they don't have points.",
        ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
    return False


@bot.tree.command(name="add-points",
                  description="Admin: add points to a member (use a negative number to remove).")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(member="Who gets the points",
                       amount="How many points to add; negative removes points")
async def add_points(interaction: discord.Interaction, member: discord.Member,
                     amount: app_commands.Range[int, -1_000_000, 1_000_000]) -> None:
    if not await check_points_target(interaction, member):
        return
    old = db.get_points(interaction.guild_id, member.id)
    new = old + amount
    if new < 0:
        await interaction.response.send_message(
            f"{member.mention} only has {plural(old, 'point')}; points can't go below 0.",
            ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
        return
    db.set_points(interaction.guild_id, member.id, new)
    await interaction.response.send_message(
        f"{'Added' if amount >= 0 else 'Removed'} {plural(abs(amount), 'point')} "
        f"{'to' if amount >= 0 else 'from'} {member.mention}. They now have "
        f"{plural(new, 'point')} (was {old}).",
        ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@bot.tree.command(name="set-points", description="Admin: set a member's points.")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(member="Whose points to set", amount="Their new point total")
async def set_points(interaction: discord.Interaction, member: discord.Member,
                     amount: app_commands.Range[int, 0, 1_000_000_000]) -> None:
    if not await check_points_target(interaction, member):
        return
    old = db.get_points(interaction.guild_id, member.id)
    db.set_points(interaction.guild_id, member.id, amount)
    await interaction.response.send_message(
        f"Set {member.mention}'s points to {amount} (was {old}).",
        ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


USER_MENTION = re.compile(r"<@!?(\d+)>")


@bot.tree.command(name="inpersonattendance",
                  description=f"Admin: give attendees of an in-person event "
                              f"{EVENT_ATTENDANCE_POINTS} points each.")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(attendees="@mention everyone who attended, e.g. @Alex @Sam @Jo")
async def in_person_attendance(interaction: discord.Interaction, attendees: str) -> None:
    ids = list(dict.fromkeys(int(i) for i in USER_MENTION.findall(attendees)))
    if not ids:
        await interaction.response.send_message(
            "@mention the attendees in the `attendees` box, e.g. `@Alex @Sam`.",
            ephemeral=True)
        return
    registered = [uid for uid in ids if db.is_registered(interaction.guild_id, uid)]
    skipped = [uid for uid in ids if uid not in registered]
    db.award(interaction.guild_id, registered, EVENT_ATTENDANCE_POINTS, "events_attended")
    lines = []
    if registered:
        lines.append(f"Gave {EVENT_ATTENDANCE_POINTS} points and +1 event to "
                     f"{plural(len(registered), 'member')}: "
                     + " ".join(f"<@{uid}>" for uid in registered))
    if skipped:
        lines.append("Skipped (not registered): " + " ".join(f"<@{uid}>" for uid in skipped))
    await interaction.response.send_message(
        "\n".join(lines), ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@bot.tree.command(name="presentedgame",
                  description=f"Admin: give a member {PRESENTATION_POINTS} points for "
                              f"presenting their game at a large event.")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(member="Who presented their game")
async def presented_game(interaction: discord.Interaction, member: discord.Member) -> None:
    if not await check_points_target(interaction, member):
        return
    db.award(interaction.guild_id, [member.id], PRESENTATION_POINTS, "presentations")
    row = db.get_member(interaction.guild_id, member.id)
    await interaction.response.send_message(
        f"Gave {member.mention} {PRESENTATION_POINTS} points for presenting their game. "
        f"They now have {plural(row['points'], 'point')} and "
        f"{plural(row['presentations'], 'presentation')}.",
        ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@bot.tree.command(description="What this bot does and how to use it.")
async def info(interaction: discord.Interaction) -> None:
    embed = discord.Embed(
        title="Accountability Bot",
        description=(
            "Track your weekly progress on your project and keep your streak alive.\n\n"
            f"**How to log:** @mention {bot.user.mention} in a post in any channel. "
            "I'll react with 👍 and DM you your streak, total logs and points. "
            f"Your first log each week (Monday–Sunday) earns **{POINTS_PER_WEEK} points**, plus "
            f"a streak bonus of 1 point per week of streak beyond the first "
            f"(up to +{streak_bonus(STREAK_BONUS_MAX_WEEKS)}).\n\n"
            "Every Sunday at noon I remind registered members who haven't "
            "checked in that week yet."
        ),
        color=discord.Color.blurple(),
    )
    embed.add_field(name="Commands", inline=False, value=(
        "`/register` — join the program and get the role\n"
        "`/unregister` — leave the program (your stats are kept)\n"
        "`/stats [member]` — points, logs, streaks, events and presentations\n"
        "`/leaderboard` — top members by points\n"
        "`/reminders on|off` — turn your Sunday reminder on or off\n"
        "`/info` — show this message"
    ))
    embed.add_field(name="Admin commands", inline=False, value=(
        "`/setup <channel> <role>` — set the reminder channel and participant role\n"
        "`/reminder` — send the weekly reminder now, for testing\n"
        "`/add-points <member> <amount>` — add points (negative removes them)\n"
        "`/set-points <member> <amount>` — set a member's points\n"
        f"`/inpersonattendance <members>` — +{EVENT_ATTENDANCE_POINTS} points and "
        "+1 event for each attendee\n"
        f"`/presentedgame <member>` — +{PRESENTATION_POINTS} points for presenting "
        "at a large event\n"
        "`/backup` — bot owner only: download a copy of the database"
    ))
    await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(description="Bot owner: download a backup of the database.")
async def backup(interaction: discord.Interaction) -> None:
    # Only the bot's owner (from the Developer Portal) may download data, since
    # the database holds every server's logs.
    if not await bot.is_owner(interaction.user):
        await interaction.response.send_message(
            "Only the bot owner can use this.", ephemeral=True)
        return
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / f"accountability-{today().isoformat()}.db"
        db.backup_to(path)
        try:
            await interaction.response.send_message(
                "Here's a snapshot of the database.", file=discord.File(path),
                ephemeral=True)
        except discord.HTTPException:
            await interaction.response.send_message(
                "The backup is too large to attach. Download `accountability.db` "
                "from your host's file manager instead.", ephemeral=True)


# ---------------------------------------------------------------- reminder task

async def send_reminder(channel: discord.abc.Messageable, user_ids: list[int]) -> None:
    """Post the weekly reminder, pinging ``user_ids``. Raises on Discord errors."""
    text = (f"⏰ **Weekly accountability reminder!** "
            f"@mention {bot.user.mention} in a post to submit your weekly "
            f"check-in and keep your streak alive.\n")
    # Discord messages max out at 2000 characters; split mentions if needed.
    chunks, current = [], text
    for m in (f"<@{uid}>" for uid in user_ids):
        if len(current) + len(m) + 1 > 2000:
            chunks.append(current)
            current = ""
        current += m + " "
    chunks.append(current)
    for chunk in chunks:
        await channel.send(chunk, allowed_mentions=discord.AllowedMentions(users=True))


@tasks.loop(time=REMINDER_TIME)
async def weekly_reminder() -> None:
    if datetime.now(TZ).weekday() != SUNDAY:
        return
    for cfg in db.all_configs():
        guild = bot.get_guild(cfg["guild_id"])
        channel = guild and guild.get_channel(cfg["log_channel_id"])
        if not channel:
            continue
        user_ids = db.reminder_recipients(guild.id, week_start(today()))
        if not user_ids:
            continue  # everyone has already checked in this week
        try:
            await send_reminder(channel, user_ids)
        except discord.HTTPException:
            log.exception("Failed to send reminder in guild %s", guild.id)


@bot.tree.command(name="reminder",
                  description="Admin: send the weekly reminder right now (for testing).")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def reminder_now(interaction: discord.Interaction) -> None:
    channel, _ = await get_setup(interaction)
    if not channel:
        return
    user_ids = db.reminder_recipients(interaction.guild_id, week_start(today()))
    if not user_ids:
        await interaction.response.send_message(
            "No one to ping: every registered member with reminders on has "
            "already checked in this week.",
            ephemeral=True)
        return
    try:
        await send_reminder(channel, user_ids)
    except discord.HTTPException:
        await interaction.response.send_message(
            f"I couldn't post in {channel.mention}. Check my permissions there.",
            ephemeral=True)
        return
    await interaction.response.send_message(
        f"Reminder sent to {channel.mention}, pinging {plural(len(user_ids), 'member')}.",
        ephemeral=True)


@weekly_reminder.before_loop
async def before_reminder() -> None:
    await bot.wait_until_ready()


# ---------------------------------------------------------------- errors

@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction,
                               error: app_commands.AppCommandError) -> None:
    log.exception("Command error", exc_info=error)
    msg = "Something went wrong running that command."
    if isinstance(error, app_commands.CommandInvokeError) and isinstance(
            error.original, discord.Forbidden):
        msg = "I'm missing a permission for that (check my role position / channel access)."
    if interaction.response.is_done():
        await interaction.followup.send(msg, ephemeral=True)
    else:
        await interaction.response.send_message(msg, ephemeral=True)


def main() -> None:
    try:
        bot.run(TOKEN, root_logger=True)
    except discord.HTTPException as error:
        if error.status != 429:
            raise
        # Usually Cloudflare error 1015: Discord has temporarily banned this
        # machine's IP address. On shared hosting this is often caused by other
        # bots on the same IP. Retrying right away only extends the ban, so wait
        # quietly, then exit and let the host restart us for a fresh attempt.
        log.error(
            "Discord is temporarily blocking this server's IP address "
            "(HTTP 429, Cloudflare error 1015). This is not a bug in the bot. "
            "Waiting %d minutes before exiting so the host can restart it. "
            "If this keeps happening, ask your host to move the server to "
            "another node/IP.", LOGIN_RETRY_WAIT // 60,
        )
        time_mod.sleep(LOGIN_RETRY_WAIT)
        sys.exit(1)


if __name__ == "__main__":
    main()
