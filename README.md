# pz-server-tools

Tools for **The Pit**, a Project Zomboid (Build 42.23) server hosted on IndifferentBroccoli.
Everything here is free: a tiny server mod plus a GitHub Actions job (free for public repos).
No passwords or webhook URLs live in this repo; they are stored as GitHub secrets.

## Live Discord status card

```
PZ server ──(ThePitStatus mod writes mod_storage/thepitstatus/thepit_status.json)
     │
     └─ SFTP ◄── GitHub Actions (every ~5 min) ──► Discord webhook edits one message in #status
```

The card shows online/offline, in-game date and time, day number, players online and weather.
"Offline" means the file hasn't been updated for 10 minutes.

### 1. The mod (`mods/ThePitStatus`)

Server-side only. Once a real minute it overwrites `thepit_status.json` in the server's
mod storage folder (on IndifferentBroccoli: `/server-data/mod_storage/thepitstatus/thepit_status.json`; 42.23 redirects getFileWriter there). It never posts to chat.

Because every mod in `Mods=` must also exist for players, it's published to the Steam Workshop:

1. Copy the `mods/ThePitStatus` folder to `%UserProfile%\Zomboid\Workshop\ThePitStatus`.
2. In the game's main menu: **Workshop → Create and update items**, pick ThePitStatus, upload
   (visibility *Unlisted* is fine; players download it automatically on join).
3. Add the new Workshop ID to `WorkshopItems=` and `ThePitStatus` to `Mods=` (IB Mods tab), restart.
4. Check over SFTP or the IB File Manager that `/server-data/mod_storage/thepitstatus/thepit_status.json` appears within a minute.
   If it lands somewhere else, set the repo variable `STATUS_PATH` to the real path.

### 2. Discord webhook

In Discord: **#status → Edit Channel → Integrations → Webhooks → New Webhook**, name it
"Server Status", copy the URL.

### 3. Repo secrets

GitHub repo → **Settings → Secrets and variables → Actions → New repository secret**:

| Secret | Value |
|---|---|
| `SFTP_HOST` | server IP |
| `SFTP_PORT` | `22` |
| `SFTP_USER` | IB server id (SFTP username) |
| `SFTP_PASSWORD` | SFTP password from the IB panel |
| `DISCORD_WEBHOOK` | the webhook URL |

Optional variables (Variables tab): `STATUS_PATH` (default `/server-data/mod_storage/thepitstatus/thepit_status.json`), `GAME_PORT` (default `26990`).

### 4. First run

**Actions → Discord status card → Run workflow.** The first run posts the card and saves its
message id to `status-card/state.json`; later runs edit that same message. Pin the card in Discord.
To start over with a new card, delete `status-card/state.json`.

### 5. Live status in the channel name (optional)

The same job can rename the status channel: `📡┃status┃🟢（3∕16）`, `📡┃status┃🟡` (server up, nobody on, world paused) or `📡┃status┃🔴`.
It reuses the existing Discord bot (no extra cost) and renames only when the name changes.
Discord allows 2 renames per channel per 10 minutes; the job runs every ~5 minutes and renames at
most once per run, and if Discord still says slow down it just tries again next run.

1. Discord: **#status → Edit Channel → Permissions**, add the bot's role and allow
   **View Channel** and **Manage Channels** (only on that channel).
2. GitHub secret `DISCORD_BOT_TOKEN`: the bot token (Discord Developer Portal → your app → Bot).
3. GitHub variable `STATUS_CHANNEL_ID`: the channel id (right-click channel → Copy Channel ID).
4. Optional variable `CHANNEL_NAME_STYLE`: `players` (default, `📡┃status┃🟢（3∕16）`),
   `status` (`📡┃status┃🟢`), or `day` (`📡┃status┃🟢（3∕16）-day-12`). Paused and offline look the same in all styles.

Without the secret and variable the job skips this step. A failed rename never breaks the card.

### Notes

- GitHub's 5-minute schedule can lag by a few minutes at busy times.
- GitHub pauses schedules after 60 days of no repo activity; a weekly keep-alive job re-enables
  the workflow so that never happens.

## Discord mod list

`mod-list/update_mod_list.py` keeps a read-only **#mod-list** channel in sync with the server.
Once a day (5:41 AM New York) it reads the `WorkshopItems=` line of `pzserver.ini` over SFTP (nothing else
from the file is used or logged), looks up each mod's title and tags on Steam, and edits the
channel's messages: a header plus sections (Vehicles, Weapons, Clothing...) with Steam links.
It only touches Discord when the list actually changed.

Setup:

1. Discord: **#mod-list → Edit Channel → Integrations → Webhooks → New Webhook**, name it "Mod List", copy the URL.
2. GitHub: add the secret `DISCORD_MODLIST_WEBHOOK` with that URL. The SFTP secrets are shared with the status card.
3. **Actions → Discord mod list → Run workflow.** The first run posts the list and saves the message ids
   (and a hash of the content, no mod names) to `mod-list/state.json`.

Optional variables: `INI_PATH` (default `/server-data/Server/pzserver.ini`), `EXCLUDE_IDS`
(comma list of Workshop IDs to hide; by default our own unlisted mods, because Steam gives no title for them.
When we publish another one, add its ID to `DEFAULT_EXCLUDE_IDS` in the script).
Use **Run workflow** with *force* ticked to re-send the list. If someone deletes one of the
messages, the next run deletes the rest and posts the list again.

## Weekly challenge leaderboard

`leaderboard/post_leaderboard.py` posts the Dynamic Challenges standings to Discord every Sunday evening.
It reads the mod's own `auto_backup.txt` over SFTP (only the leaderboard lines) and needs no server change.
Weeks where nobody has completed a challenge are skipped. Player names are never logged or saved here.

It needs no new secrets: it uses the status card's SFTP secrets and posts as PitBot with `DISCORD_BOT_TOKEN`.
It posts in #events unless the variable `EVENTS_CHANNEL_ID` says otherwise. To post right away: **Actions → Weekly challenge leaderboard → Run workflow**.

## Airdrop posts

`airdrop-alerts/airdrop_alerts.py` runs about every 5 minutes and posts each airdrop to #events: the general area
(never the exact spot), when the crate has landed, and when it's over. Each drop gets one message, which is edited as things change.
It reads what the Airdrop mod adds to the server's `DebugLog`, so it needs no server change.

It needs no new secrets: it uses the status card's SFTP secrets and posts as PitBot with `DISCORD_BOT_TOKEN`.
It posts in #events unless the variable `EVENTS_CHANNEL_ID` says otherwise.
The area names come from the `[locations]` list in `mod_storage/thepitairdrops/airdrops.txt` on the server, so new spots need no change here.
If the mod's drop interval or crate lifetime changes, update the constants at the top of the script.
Tests: `python -m unittest discover airdrop-alerts/tests`.

## Announcements in #general

When PitBot posts a new airdrop, Pit Radio episode or weekly leaderboard, the same job adds one line with a link in #general
(`announce/announce.py`). Later edits of a post stay quiet, and nobody gets pinged. Posts made by hand aren't announced.

If the line can't be sent, the job shows a warning and carries on. PitBot needs View Channel and Send Messages in #general.
The variable `GENERAL_CHANNEL_ID` overrides the default channel. Tests: `python -m unittest discover announce/tests`.

## Cheat alerts

`cheat-alerts/cheat_alerts.py` runs about every 5 minutes, reads what was added to the server logs over SFTP and
posts anything suspicious to two private, read-only Discord channels. Quiet runs post nothing.

- **#cheat-alerts** (admins can see it): alerts about normal players only.
- **#admin-alerts** (owner only): alerts about admins, and admin activity. None of it shows up in #cheat-alerts.

| Alert | Where it comes from |
|---|---|
| Built-in anti-cheat hits | `user` log (needs the `AntiCheat...` settings at `3`, log, or stricter) |
| Player-against-player hits and kills inside the PvE towns | `pvp` log |
| Position jumps no vehicle could make | `cmd` log |
| Bursts of skill level-ups | `PerkLog` |
| A new player on a Steam account or connection another player already uses | `connections` log |
| Banned players trying to join, duplicate item IDs | `user` log |
| Fire bombs in PvE towns, large demolition | `map` log |
| Admin activity: access changes, spawned items, teleports, option changes, bans | `admin` log |

Admins are left out of the movement, skill, fire and demolition alerts. Killing on sight outside the PvE towns is allowed, so it isn't reported.
If the PvE towns are redrawn, update `PVE_TOWNS` here and in `airdrop-alerts/airdrop_alerts.py`.

It needs no new secrets: it uses the status card's SFTP secrets and posts as PitBot with `DISCORD_BOT_TOKEN`.
PitBot needs View Channel, Send Messages and Embed Links in both channels (variables `CHEAT_ALERTS_CHANNEL_ID` and `ADMIN_ALERTS_CHANNEL_ID` override the defaults).
Player names and log lines go to Discord only. The run log shows counts, and the cache between runs holds log file
names (dates) and byte offsets.

To check it: **Actions → Cheat alerts → Run workflow** with *test_post* ticked. Tests: `python -m unittest discover cheat-alerts/tests`.

## The Pit Radio

A daily story in #pit-radio about what happened on the server the day before, told by a radio host. Players only appear under a nickname they keep all season.

```
server logs ──► Pit Radio fact sheet (6:11 AM) ──► radio/digests/<day>.json
                                                        │
                    a daily Claude task writes the episode, following radio/STORY_GUIDE.md
                                                        │
#pit-radio ◄── PitBot ◄── Pit Radio episode (checks it, posts it, saves it in radio/episodes/)
```

- [`radio/STORY_GUIDE.md`](radio/STORY_GUIDE.md) holds the voice, the rules and the format. [`radio/CHARACTERS.md`](radio/CHARACTERS.md) is the show's memory.
- The fact sheets are public, so they only hold nicknames, towns, well-known landmarks and loose times. A landmark is left out for anyone who has logged off near it.
- `radio/players.json` links a keyed hash of each username to a nickname: `null` is a newcomer without one yet, `false` someone who is left out.
- Admins are in the story too, but only their normal play. The fact sheet drops teleports, watching others after a teleport,
  spawned hordes and handed-out XP.
- The posting job refuses real player names, coordinates, clock times, links and pings.
- To fix a posted episode, edit its file and run **Actions → Pit Radio episode** with only the day filled in. The same message gets edited.
- It needs no new secrets: it uses the status card's SFTP secrets and `DISCORD_BOT_TOKEN`, which is also the key for the hashes. If that token changes,
  the fact sheet job stops. Then rebuild `players.json` with a `first` list: the nicknames in order of first join.
- PitBot needs View Channel, Send Messages and Embed Links in the channel (variable `RADIO_CHANNEL_ID` overrides the default).
- Tests: `python -m unittest discover radio/tests`.

## Airdrop locations and crate contents

The `ThePitAirdrops` mod (`mods/ThePitAirdrops`) lets us set where [Airdrop Mod](https://steamcommunity.com/sharedfiles/filedetails/?id=3738819163)
drops land and what the crate holds, without editing that mod. It reads `airdrops.txt` from the server's
mod storage folder (`/server-data/mod_storage/thepitairdrops/airdrops.txt`) before every drop, so edits need no restart.

- Format: [`mods/airdrops.example.txt`](mods/airdrops.example.txt).
- **Keep the real file out of this repo.** The repo is public and players shouldn't see the exact spots.
- Load it after AirdropMod in `Mods=`. It is published to the Workshop the same way as ThePitStatus.
- No file, or an empty section: the airdrop mod uses its own locations or loot.
- Loot an admin picks in game ("Specific Loot Airdrop") still wins. `/drop1` to `/drop5` no longer change the
  contents once the file defines crates.
- Tests: `pip install lupa pytest && python3 -m pytest mods/tests`.

## HGO-Expansion - Fixes

`HGOExpansionFixes` (`mods/HGOExpansionFixes`) holds small client-side fixes for HGO-Expansion. Fixes for other mods get their own mod.
Load it after MoodleFramework and HGOEXP in `Mods=`. It is published to the Workshop the same way as ThePitStatus.

- **Stray green moodle bars:** HGO-Expansion's "high" moodle starts at level 2 because of Moodle Framework's
  default value, so Plain Moodles draws level bars with no icon. The mod resets it once when a character loads.

## Dynamic Challenges - Fixed + Rotating Vendors

`DCSFixedRotatingVendors` (`mods/DCSFixedRotatingVendors`) lets fixed vendors stay put while the others keep rotating.
On its own, Dynamic Challenges deletes fixed vendors at every rotation reset unless it is set to Static Locations.
It contains none of that mod's files.

- **DCS Admin Menu, Vendor Location Settings:** *Rotating + Fixed* (was Rotate Locations) or *Fixed Only* (was Static Locations).
  *Vendor Locations per Rotation* still sets how many move.
- **Fixed vendors (admins):** right-click the ground to add one, right-click a vendor to remove it, in either mode. The limit is 8.
- After switching to *Rotating + Fixed*, rotating vendors appear at the next rotation reset.
- Load it after ObNoxDynamicChallengesB42 in `Mods=`. It is published to the Workshop the same way as ThePitStatus.
- The server log says `[DCSFixedRotatingVendors] active` at startup and `kept N fixed vendor(s)` at each reset. If a Dynamic Challenges
  update breaks it, startup logs an `ERROR` line instead: switch to *Fixed Only* before the next reset.

## After a server wipe

The jobs keep running through a wipe and need no reset. The status card shows offline until the server is back,
and the mod list is left alone while the fresh ini has no mods. What to do afterwards:

1. Check that `mod_storage/thepitairdrops/airdrops.txt` is on the server, and put it back if not.
2. Run **Actions → Discord mod list** once, instead of waiting for the daily run.
3. If the PvE towns changed, update `PVE_TOWNS` in both alert scripts.
4. If the server moved or passwords changed, update the `SFTP_*` secrets and `GAME_PORT`. If the bot token was
   regenerated, update `DISCORD_BOT_TOKEN` as well as the server's ini.
5. New Pit Radio season: in `radio/players.json` set `season_start` to the wipe and empty `players`, clear `radio/CHARACTERS.md`
   and start again at episode 1.
