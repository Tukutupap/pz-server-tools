"""Read thepit_status.json from the PZ server over SFTP and update the Discord status card.

Env (from GitHub secrets/vars):
  SFTP_HOST, SFTP_PORT, SFTP_USER, SFTP_PASSWORD  - IndifferentBroccoli SFTP login
  STATUS_PATH       - path of the status file (default /server-data/mod_storage/thepitstatus/thepit_status.json)
  GAME_PORT         - game port for the Steam query (default 26990); used to tell "online but paused" from "down"
  DISCORD_WEBHOOK   - webhook URL for #server-info
  STATE_FILE        - where the Discord message id is kept (committed to the repo)
"""
import json
import os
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


def build_embed(data, mtime, steam=None):
    now = int(time.time())
    fresh = data is not None and (now - mtime) < STALE_AFTER_S
    # The world pauses when nobody is online, so the file can go quiet while the server is up.
    online = fresh or steam is not None
    # Steam's player count for PZ is unreliable (reports 0 with people online),
    # so trust the mod's own count and use Steam only to tell "paused" from "down".
    if data is not None and not fresh:
        data = dict(data, players=0)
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
        status = "🟢 **Online**"
        if not fresh and not data.get("players"):
            status += " · world paused until someone joins"
        color = 0x2ECC71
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
