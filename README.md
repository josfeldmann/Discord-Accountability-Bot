# Accountability Bot

A Discord bot for tracking weekly progress on a project and keeping daily and weekly streaks.

## Setup

1. Create an application at https://discord.com/developers/applications, add a **Bot**, and copy its token.
2. Invite it with the `bot` and `applications.commands` scopes and these permissions: **Manage Roles**, **Send Messages**, **Embed Links**.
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

## Commands

| Command | What it does |
|---|---|
| `/setup <channel> <role>` | Admin only. Sets the log channel and the participant role |
| `/register` | Join the program and get the role. Reminders are on by default |
| `/unregister` | Leave the program and lose the role. Your stats are kept |
| `/log <message>` | Posts your message to the log channel and updates your streaks |
| `/stats [member]` | Total logs, current and longest daily and weekly streaks |
| `/reminders on\|off` | Turn the Sunday-noon reminder ping on or off |
| `/leaderboard` | Top 10 members by current weekly streak |
| `/backup` | Bot owner only. Privately sends you a copy of the database |

## How streaks work

- **Daily streak**: consecutive days with at least one log. If you logged yesterday, the streak stays alive until midnight tonight.
- **Weekly streak**: consecutive Monday–Sunday weeks with at least one log. If you logged last week, the streak stays alive until this week ends.
- **Total logs** counts every `/log`. Logging more than once a day adds to the total, but not to the streak.
- "Day", "week" and the Sunday 12:00 reminder all use `TIMEZONE` from `.env`.

Data is stored in a local SQLite file (`accountability.db`).

## Hosting

See [DEPLOY.md](DEPLOY.md) for running the bot 24/7 for free on Wispbyte, a Discord bot host.
