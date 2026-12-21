"""Read thepit_status.json from the PZ server over SFTP and update the Discord status card.

Env (from GitHub secrets/vars):
  SFTP_HOST, SFTP_PORT, SFTP_USER, SFTP_PASSWORD  - IndifferentBroccoli SFTP login
  STATUS_PATH       - path of the status file (default /server-data/mod_storage/thepitstatus/thepit_status.json)
  GAME_PORT         - game port for the Steam query (default 26990); used to tell "online but paused" from "down"
  DISCORD_WEBHOOK   - webhook URL for #server-info
  STATE_FILE        - where the Discord message id is kept (committed to the repo)
  DISCORD_BOT_TOKEN - optional: bot token with Manage Channels on the status channel
  STATUS_CHANNEL_ID - optional: channel whose name shows the live status
  CHANNEL_NAME_STYLE - players (default) | status | day
"""
import json
import os
import re
import sys
import time

import a2s
import paramiko
import requests

MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]
STALE_AFTER_S = 10 * 60  # file older than this = server offline
STATE_FILE = os.environ.get("STATE_FILE", "status-card/state.json")


def read_status():
    host = os.environ["SFTP_HOST"]
    port = int(os.environ.get("SFTP_PORT") or 22)
    path = os.environ.get("STATUS_PATH") or "/server-data/mod_storage/thepitstatus/thepit_status.json"
    transport = paramiko.Transport((host, port))
    try:
        transport.connect(username=os.environ["SFTP_USER"], password=os.environ["SFTP_PASSWORD"])
        sftp = paramiko.SFTPClient.from_transport(transport)
        st = sftp.stat(path)
        with sftp.open(path, "r") as f:
            data = json.loads(f.read().decode("utf-8"))
        return data, int(st.st_mtime)
    finally:
        transport.close()


def query_steam():
    """Ask the game server directly (Steam A2S over UDP). Returns (players, max) or None."""
    port = int(os.environ.get("GAME_PORT") or 26990)
    try:
        info = a2s.info((os.environ["SFTP_HOST"], port), timeout=5)
        return info.player_count, info.max_players
    except Exception as e:
        print(f"Steam query failed: {type(e).__name__}", file=sys.stderr)
        return None


def summarize(data, mtime, steam=None):
    """Return (online, fresh, data) with players zeroed when the file is stale."""
    fresh = data is not None and (int(time.time()) - mtime) < STALE_AFTER_S
    # The world pauses when nobody is online, so the file can go quiet while the server is up.
    online = fresh or steam is not None
    # Steam's player count for PZ is unreliable (reports 0 with people online),
    # so trust the mod's own count and use Steam only to tell "paused" from "down".
    if data is not None and not fresh:
        data = dict(data, players=0)
    return online, fresh, data


def build_embed(data, mtime, steam=None):
    now = int(time.time())
    online, fresh, data = summarize(data, mtime, steam)
    fields = []
    if online:
        h, m = data.get("hour", 0), data.get("minute", 0)
        ampm = "AM" if h < 12 else "PM"
        h12 = h % 12 or 12
        date = f"{MONTHS[max(1, min(12, data.get('month', 1))) - 1]} {data.get('day')}, {data.get('year')}"
        fields += [
            {"name": "📅 In-game date", "value": date, "inline": True},
            {"name": "🕒 In-game time", "value": f"{h12}:{m:02d} {ampm}", "inline": True},
            {"name": "☠️ Day", "value": str(data.get("daysSurvived", "?")), "inline": True},
            {"name": "👥 Players", "value": f"{data.get('players', 0)} / {data.get('maxPlayers') or '?'}", "inline": True},
        ]
        if "adminsOnline" in data:
            admins = data["adminsOnline"] if fresh else 0
            fields.append({"name": "🛡️ Admin", "value": "Online" if admins else "None online", "inline": True})
        weather = "🌧️ Raining" if data.get("raining") else "☀️ Dry"
        if data.get("tempC"):
            weather += f", {data['tempC']:.0f}°C / {data['tempC'] * 9 / 5 + 32:.0f}°F"
        season = data.get("season")
        if season:
            weather += f" ({season})"
        fields.append({"name": "🌦️ Weather", "value": weather, "inline": True})
        if data.get("players"):
            status, color = "🟢 **Online**", 0x2ECC71
        else:
            status, color = "🟡 **Paused** · server is up, world waits until someone joins", 0xF1C40F
    else:
        status = "🔴 **Offline** or restarting"
        if data is not None:
            status += f"\nLast seen <t:{mtime}:R>"
        color = 0xE74C3C
    return {
        "title": "The Pit · Server Status",
        "description": f"{status}\nUpdated <t:{now}:R>",
        "color": color,
        "fields": fields,
        "footer": {"text": "Refreshes about every 5 minutes"},
    }


def channel_name(online, data, style):
    """Discord text channel names: lowercase, no spaces (Discord turns spaces into -).

    📡┃server-status┃🟢（3∕16）  people on, world running
    📡┃server-status┃🟡         server up, nobody on, world paused
    📡┃server-status┃🔴         down or restarting
    """
    base = "📡┃server-status┃"
    if not online:
        return base + "🔴"
    players = (data or {}).get("players", 0)
    if not players:
        return base + "🟡"
    if style == "status":
        return base + "🟢"
    # Discord strips ASCII ( ) / : from channel names, so use full-width brackets and a division slash.
    name = f"{base}🟢（{players}∕{(data or {}).get('maxPlayers') or '?'}）"
    if style == "day" and data.get("daysSurvived"):
        name += f"-day-{data['daysSurvived']}"
    return name


def name_key(name):
    """Discord may drop some characters (like / or brackets) from channel names.
    Compare on letters, digits and the status dot only, so we never rename in a loop."""
    return re.sub(r"[^0-9a-z🟢🟡🔴]", "", (name or "").lower())


def update_channel_name(online, data):
    """Rename the status channel, only when the name actually changes.

    Discord allows 2 renames per channel per 10 minutes. This job runs about every
    5 minutes and renames at most once per run, so it stays inside that. If Discord
    still says slow down (429), skip quietly and try again next run.
    """
    token = os.environ.get("DISCORD_BOT_TOKEN")
    channel = os.environ.get("STATUS_CHANNEL_ID")
    if not token or not channel:
        return
    style = (os.environ.get("CHANNEL_NAME_STYLE") or "players").strip().lower()
    want = channel_name(online, data, style)
    url = f"https://discord.com/api/v10/channels/{channel}"
    headers = {"Authorization": f"Bot {token}", "User-Agent": "pz-server-tools (status card, 1.0)"}
    try:
        r = requests.get(url, headers=headers, timeout=15)
        r.raise_for_status()
        if name_key(r.json().get("name")) == name_key(want):
            print("Channel name unchanged")
            return
        r = requests.patch(url, headers={**headers, "X-Audit-Log-Reason": "Live server status"},
                           json={"name": want}, timeout=15)
        if r.status_code == 429:
            print(f"Channel rename rate limited, retry in {r.json().get('retry_after', '?')}s; next run will try again")
            return
        r.raise_for_status()
        got = r.json().get("name")
        print("Channel renamed" + ("" if got == want else " (Discord adjusted the characters)"))
    except Exception as e:  # never let the rename break the card
        code = getattr(getattr(e, "response", None), "status_code", None)
        print(f"Channel rename failed: {type(e).__name__} {code or ''}", file=sys.stderr)


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)
        f.write("\n")


def main():
    webhook = os.environ["DISCORD_WEBHOOK"].rstrip("/")
    data, mtime, err = None, 0, None
    try:
        data, mtime = read_status()
    except Exception as e:  # server down, file missing, SFTP hiccup
        err = f"{type(e).__name__}"
        print(f"Could not read status file: {err}", file=sys.stderr)

    steam = query_steam()
    age = int(time.time()) - mtime if data is not None else None
    print(f"file age={age}s players(file)={data and data.get('players')} steam={steam}")
    online, _, shown = summarize(data, mtime, steam)
    update_channel_name(online, shown)
    payload = {"embeds": [build_embed(data, mtime, steam)], "allowed_mentions": {"parse": []}}
    state = load_state()
    msg_id = os.environ.get("DISCORD_MESSAGE_ID") or state.get("message_id")

    if msg_id:
        r = requests.patch(f"{webhook}/messages/{msg_id}", json=payload, timeout=20)
        if r.status_code != 404:
            r.raise_for_status()
            print("Card updated")
            return
        print("Saved message not found, posting a new card")

    r = requests.post(f"{webhook}?wait=true", json=payload, timeout=20)
    r.raise_for_status()
    state["message_id"] = r.json()["id"]
    save_state(state)
    print(f"Posted new card {state['message_id']}. Pin it in Discord.")


if __name__ == "__main__":
    main()
