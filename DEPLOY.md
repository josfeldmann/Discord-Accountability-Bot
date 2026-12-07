# Hosting the bot on Wispbyte (free)

[Wispbyte](https://wispbyte.com) is a host built for Discord bots. Its free plan:

- runs your bot 24/7 with **512 MB RAM and 1 GB disk**, which is plenty for this bot;
- needs **no credit card**, and shows no ads and asks for no coins;
- keeps files the bot writes, so the stats database survives restarts.

**One rule to remember: log in to the Wispbyte client area at least once every 14 days**, or the free server is suspended. Set a recurring reminder on your phone.

Wispbyte uses a standard game-server control panel with **Console**, **Files** and **Startup** tabs. The exact button labels below may differ slightly if Wispbyte updates its site.

---

## 1. Build the upload zip

In PowerShell on your PC:

```powershell
cd D:\Discord-Bot
.\package.ps1
```

This creates `bot.zip` with `bot.py`, `database.py`, `streaks.py` and `requirements.txt`. Your token (`.env`) and your stats (`accountability.db`) are left out on purpose, so re-uploading for an update never overwrites them.

> If PowerShell says running scripts is disabled, run
> `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once and try again.

## 2. Create the server

1. Sign up at https://wispbyte.com and open the client area.
2. Create a new free server and choose **Discord Bot → Python**.
3. If you're asked for a Python version, choose **3.12** (or 3.11). The bot needs 3.10 or newer.

## 3. Upload the bot

1. Open the server's panel and go to **Files**.
2. **Upload** `bot.zip`.
3. Right-click it (or use its `⋯` menu), choose **Unarchive**, then delete `bot.zip`. The panel can't run files that are still inside a zip, and `bot.py` must end up in the top folder, not in a subfolder.
4. Click **New File**, name it `.env`, and paste:

   ```
   DISCORD_TOKEN=your-bot-token-here
   TIMEZONE=America/New_York
   ```

   Use your own token, and your own timezone from the
   [list of IANA timezone names](https://en.wikipedia.org/wiki/List_of_tz_database_time_zones), for example `Europe/London`. The timezone controls when days and weeks start and when the Sunday reminder goes out. Save the file.

5. **Optional, to keep your existing stats:** upload `D:\Discord-Bot\accountability.db` into the same top folder.

## 4. Configure startup

Go to the **Startup** tab and set:

| Setting | Value |
|---|---|
| Python file / main file (`PY_FILE`) | `bot.py` |
| Requirements file (`REQUIREMENTS_FILE`) | `requirements.txt` |
| User Uploaded Files (if shown) | `0` / off, so the panel installs `requirements.txt` on start |
| Additional Python packages | leave empty |

## 5. Start it

Go to **Console** and press **Start**. On the first start you'll see packages installing, and then a line like:

```
Logged in as YourBot#1234 (timezone America/New_York)
```

The bot is now online. In your Discord server, an admin runs `/setup channel:#accountability role:@Accountability`.

---

## Before `/setup` works

These are Discord settings, not Wispbyte ones:

- Invite the bot with the **`bot`** and **`applications.commands`** scopes and the **Manage Roles**, **View Channels**, **Send Messages**, **Embed Links**, **Add Reactions** and **Read Message History** permissions.
- In Server Settings → Roles, drag the bot's role **above** the accountability role.
- Slash commands can take a while to appear the first time. For instant updates while testing, add `GUILD_ID=<your server ID>` to `.env` and restart.

## Backups

The free plan doesn't include automatic backups, so take one now and then. Use either method:

- **`/backup`** in Discord. Only you, the bot's owner in the Developer Portal, can run it. The bot privately sends you a snapshot of the database.
- **Files** tab → `accountability.db` → **Download**.

To restore, stop the bot, upload the backup as `accountability.db`, and start the bot again.

## Updating the bot

1. Run `.\package.ps1` again.
2. Upload `bot.zip` in **Files**, **Unarchive** it, and overwrite when asked.
3. Delete `bot.zip` and press **Restart** in **Console**.

Your `.env` and `accountability.db` aren't in the zip, so they're kept.

## Troubleshooting

| Console shows | Fix |
|---|---|
| `Missing Main File` | `bot.py` is still in the zip or in a subfolder. Unarchive it and make sure it's in the top folder. |
| `ModuleNotFoundError: No module named 'discord'` | Check the Startup tab: requirements file `requirements.txt`, User Uploaded Files off. If you changed the startup command, reset it to the default. Then restart. |
| `Permission denied: '.local'` | Reset the startup command to the default and restart. |
| `DISCORD_TOKEN is not set` | `.env` is missing or misnamed. It must be called exactly `.env` and sit next to `bot.py`. |
| `LoginFailure: Improper token` | The token is wrong. Reset it in the Developer Portal and paste the new one into `.env`. |
| `This bot needs Python 3.10 or newer` | Choose a newer Python version (Startup tab or server settings). |
| `429 Too Many Requests` / `Error 1015` / `You are being rate limited`, or the bot's message about Discord blocking the IP | Discord has temporarily banned the server's **shared IP**, usually because of other bots on the same machine. It isn't a code problem. Don't keep pressing Restart, since each attempt hits Discord again. The bot now waits 15 minutes and then lets Wispbyte restart it; bans usually lift within about an hour. If it keeps happening, ask Wispbyte support to move your server to a different node. |
| Bot is offline after a couple of weeks | You missed the 14-day login. Log in to the client area and start the server again. |
