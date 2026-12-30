# Accountability Bot

A Discord bot for tracking weekly progress on a project and keeping weekly streaks.

## Setup

1. Create an application at https://discord.com/developers/applications, add a **Bot**, and copy its token.
2. Invite it with the `bot` and `applications.commands` scopes and these permissions: **Manage Roles**, **View Channels**, **Send Messages**, **Embed Links**, **Add Reactions**, **Read Message History**.
3. In Server Settings → Roles, drag the bot's role **above** the accountability role.
4. Install and configure:
   ```
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   copy .env.example .env      # then fill in DISCORD_TOKEN and TIMEZONE
   python bot.py
   ```
5. In your server, an admin runs `/setup channel:#accountability role:@Accountability`.

## Logging progress

Registered members log a check-in by **@mentioning the bot in a post, in any channel**, for example `Finished the level editor today @AccountabilityBot`. The bot reacts with 👍 and DMs them privately:

> ✅ **Log Recorded - Weekly Checkin Complete**
> Current Streak: 2 weeks
> Total Logs: 14
> Points: 120 (+10, +2 streak bonus)

Discord only allows "only you can see this" messages as replies to slash commands, so the confirmation comes by DM. If someone has DMs from server members turned off, the bot replies under their post instead, and that reply deletes itself after 15 seconds.

Mentioning the bot's role counts too. Replying to one of the bot's messages doesn't, unless you type the @mention.

## Commands

| Command | What it does |
|---|---|
| `/setup <channel> <role>` | Admin only. Sets the channel for Sunday reminders and the participant role |
| `/register` | Join the program and get the role. Reminders are on by default |
| `/unregister` | Leave the program and lose the role. Your stats are kept |
| `/stats [member]` | Points, total logs, weekly streaks, events attended and games presented |
| `/reminders on\|off` | Turn the Sunday-noon reminder ping on or off. You're only pinged if you haven't checked in that week |
| `/reminder` | Admin only. Sends the weekly reminder right now, for testing. It pings the same people the Sunday reminder would |
| `/leaderboard` | Top 10 members by points, with weekly streak and total logs |
| `/add-points <member> <amount>` | Admin only. Adds points; use a negative amount to remove them |
| `/set-points <member> <amount>` | Admin only. Sets a member's points to an exact number |
| `/inpersonattendance <attendees>` | Admin only. @mention everyone who attended an in-person event; each registered attendee gets 5 points and +1 event attended |
| `/presentedgame <member>` | Admin only. Gives 50 points and +1 game presented, for presenting at a large event |
| `/backup` | Bot owner only. Privately sends you a copy of the database |
| `/info` | Briefly describes the bot and lists every command |

## Points

- Every registered member has a point total, starting at 0.
- The **first log each week** (Monday–Sunday) earns **10 points**. Further logs that week count toward total logs but earn no extra points.
- That weekly log also earns a **streak bonus**: 1 point for each week of streak beyond the first, up to +4. A 2-week streak gives +1, 3 weeks +2, 4 weeks +3, and 5 or more weeks +4.
- Admins award **5 points** per in-person event attended (`/inpersonattendance`) and **50 points** for presenting a game at a large event (`/presentedgame`).
- Admins can adjust points with `/add-points` and `/set-points`. Points can't go below 0.
- The leaderboard is ranked by points. Ties go to the longer weekly streak, then to more total logs.
- When points were added, existing members got 10 points for every past week they had logged.

## How streaks work

- **Weekly streak**: consecutive Monday–Sunday weeks with at least one log. If you logged last week, the streak stays alive until this week ends.
- **Total logs** counts every check-in. Logging more than once a week adds to the total, but not to the streak.
- Week boundaries and the Sunday 12:00 reminder use `TIMEZONE` from `.env`.

Data is stored in a local SQLite file (`accountability.db`). The bot only saves **when** each member logged, never what they wrote. The text of a post stays in Discord and isn't copied anywhere.

## Hosting

See [DEPLOY.md](DEPLOY.md) for running the bot 24/7 for free on Wispbyte, a Discord bot host.
