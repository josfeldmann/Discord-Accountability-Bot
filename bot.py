"""Weekly accountability tracker Discord bot.

Commands
  /setup <channel> <role>   (admins) choose the log channel and participant role
  /register                 join the program (gets the role)
  /unregister               leave the program (history is kept)
  /log <message>            post today's progress to the log channel
  /stats [member]           totals and daily / weekly streaks
  /reminders <on|off>       toggle the Sunday-noon reminder ping
  /leaderboard              top members by current weekly streak
  /backup                   (bot owner) download a copy of the database
"""

from __future__ import annotations

import logging
import os
import sys
import tempfile
from pathlib import Path
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import discord
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv

from database import Database
from streaks import StreakStats, compute_streaks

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


def stats_embed(member: discord.Member, total: int, s: StreakStats) -> discord.Embed:
    embed = discord.Embed(title=f"Accountability stats for {member.display_name}",
                          color=discord.Color.orange())
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.add_field(name="Total logs", value=str(total), inline=False)
    embed.add_field(name="🔥 Daily streak", value=f"{s.current_daily} day(s)")
    embed.add_field(name="🏆 Longest daily", value=f"{s.longest_daily} day(s)")
    embed.add_field(name="​", value="​")
    embed.add_field(name="📅 Weekly streak", value=f"{s.current_weekly} week(s)")
    embed.add_field(name="🏆 Longest weekly", value=f"{s.longest_weekly} week(s)")
    embed.add_field(name="​", value="​")
    return embed


# ---------------------------------------------------------------- commands

@bot.tree.command(description="Admin: set the log channel and the participant role.")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(channel="Where /log posts go (and Sunday reminders)",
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
        f"Setup complete. Logs go to {channel.mention}; participants get {role.mention}.",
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
        f"Use `/log` to post progress in {channel.mention}. "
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


@bot.tree.command(name="log", description="Log what you worked on today.")
@app_commands.guild_only()
@app_commands.describe(message="What did you work on?")
async def log_cmd(interaction: discord.Interaction,
                  message: app_commands.Range[str, 1, 2000]) -> None:
    channel, role = await get_setup(interaction)
    if not channel:
        return
    if not db.is_registered(interaction.guild_id, interaction.user.id):
        await interaction.response.send_message(
            "You need to `/register` before logging.", ephemeral=True)
        return

    log_id = db.add_log(interaction.guild_id, interaction.user.id, message, today())
    total, s = member_stats(interaction.guild_id, interaction.user.id)

    embed = discord.Embed(description=message, color=discord.Color.green(),
                          timestamp=discord.utils.utcnow())
    embed.set_author(name=interaction.user.display_name,
                     icon_url=interaction.user.display_avatar.url)
    embed.set_footer(text=f"🔥 {s.current_daily}-day streak · "
                          f"📅 {s.current_weekly}-week streak · log #{total}")
    try:
        posted = await channel.send(embed=embed,
                                    allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        db.delete_log(log_id)
        await interaction.response.send_message(
            f"I couldn't post in {channel.mention}; your log wasn't saved.", ephemeral=True)
        return

    db.set_log_message(log_id, posted.id)
    await interaction.response.send_message(
        f"Logged! {posted.jump_url}\n🔥 Daily streak: **{s.current_daily}** · "
        f"📅 Weekly streak: **{s.current_weekly}**",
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
    await interaction.response.send_message(embed=stats_embed(member, total, s))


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


@bot.tree.command(description="Top members by current weekly streak.")
@app_commands.guild_only()
async def leaderboard(interaction: discord.Interaction) -> None:
    rows = []
    for user_id in db.registered_members(interaction.guild_id):
        total, s = member_stats(interaction.guild_id, user_id)
        rows.append((s.current_weekly, s.current_daily, total, user_id))
    rows.sort(reverse=True)
    if not rows:
        await interaction.response.send_message("No one has registered yet.", ephemeral=True)
        return
    lines = [f"**{i}.** <@{uid}> — 📅 {w} wk · 🔥 {d} day · {t} logs"
             for i, (w, d, t, uid) in enumerate(rows[:10], start=1)]
    embed = discord.Embed(title="Accountability leaderboard",
                          description="\n".join(lines), color=discord.Color.gold())
    await interaction.response.send_message(
        embed=embed, allowed_mentions=discord.AllowedMentions.none())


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

@tasks.loop(time=REMINDER_TIME)
async def weekly_reminder() -> None:
    if datetime.now(TZ).weekday() != SUNDAY:
        return
    for cfg in db.all_configs():
        guild = bot.get_guild(cfg["guild_id"])
        channel = guild and guild.get_channel(cfg["log_channel_id"])
        if not channel:
            continue
        user_ids = db.reminder_recipients(guild.id)
        if not user_ids:
            continue
        mentions = " ".join(f"<@{uid}>" for uid in user_ids)
        text = (f"⏰ **Weekly accountability reminder!** It's Sunday — "
                f"use `/log` to submit your weekly post and keep your streak alive.\n")
        # Discord messages max out at 2000 characters; split mentions if needed.
        chunks, current = [], text
        for m in mentions.split(" "):
            if len(current) + len(m) + 1 > 2000:
                chunks.append(current)
                current = ""
            current += m + " "
        chunks.append(current)
        try:
            for chunk in chunks:
                await channel.send(chunk, allowed_mentions=discord.AllowedMentions(users=True))
        except discord.HTTPException:
            log.exception("Failed to send reminder in guild %s", guild.id)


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


if __name__ == "__main__":
    bot.run(TOKEN, root_logger=True)
