"""Post the Dynamic Challenges leaderboard to Discord once a week.

The Dynamic Challenges mod keeps its data in auto_backup.txt on the server and rewrites it
within about 5 minutes of anyone completing a challenge. This job reads only the
GLOBAL.leaderboard.* lines over SFTP and posts the top players as PitBot.

This repo and its logs are public, so player names are never printed, stored or committed.

Env (GitHub secrets/vars):
  SFTP_HOST, SFTP_PORT, SFTP_USER, SFTP_PASSWORD - IndifferentBroccoli SFTP login (same as the status card)
  DISCORD_BOT_TOKEN - PitBot's token (same as the status channel name)
  EVENTS_CHANNEL_ID - optional: channel that gets the post (default #events)
  GENERAL_CHANNEL_ID - optional: channel that gets a line with a link to the post (default #general)
  LEADERBOARD_PATH  - optional: path of auto_backup.txt
"""
import os
import re
import sys
import time

import paramiko
import requests

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "announce"))
from announce import announce  # noqa: E402

DEFAULT_PATH = ("/server-data/mod_storage/obnoxdynamicchallengesb42/"
                "DailyChallengeSystem/pzserver/auto_backup.txt")
DEFAULT_CHANNEL = "1047644814189019207"  # #events
PREFIX = "GLOBAL.leaderboard."
TOP = 5
COLOR = 0xF1C40F
MEDALS = ["🥇", "🥈", "🥉"]


def read_backup():
    """Read the file, retrying a few times: the SFTP server drops connections while it restarts."""
    for attempt in range(4):
        try:
            return _read_backup()
        except FileNotFoundError:
            raise
        except (paramiko.SSHException, OSError, EOFError) as e:
            if attempt == 3:
                raise
            print(f"SFTP attempt {attempt + 1} failed ({type(e).__name__}), retrying", file=sys.stderr)
            time.sleep(15 * (attempt + 1))


def _read_backup():
    path = os.environ.get("LEADERBOARD_PATH") or DEFAULT_PATH
    transport = paramiko.Transport((os.environ["SFTP_HOST"], int(os.environ.get("SFTP_PORT") or 22)))
    try:
        transport.connect(username=os.environ["SFTP_USER"], password=os.environ["SFTP_PASSWORD"])
        sftp = paramiko.SFTPClient.from_transport(transport)
        with sftp.open(path, "r") as f:
            return f.read().decode("utf-8", "replace")
    finally:
        transport.close()


def unescape(name):
    """The mod writes % . = , | in names as %XX."""
    return re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), name)


def number(text):
    try:
        return float(text)
    except ValueError:
        return None


def parse_counts(text):
    """name=value,name=value -> [(name, value)], best first, zeros dropped."""
    rows = []
    for pair in text.split(","):
        name, sep, value = pair.partition("=")
        value = number(value)
        if sep and name and value:
            rows.append((unescape(name), value))
    return sorted(rows, key=lambda r: (-r[1], r[0].lower()))


def parse_times(text):
    """name=seconds,date|name=seconds,date -> [(name, seconds)], each player's best, fastest first."""
    best = {}
    for entry in text.split("|"):
        name, sep, rest = entry.partition("=")
        seconds = number(rest.split(",")[0])
        if sep and name and seconds is not None:
            name = unescape(name)
            best[name] = min(seconds, best.get(name, seconds))
    return sorted(best.items(), key=lambda r: (r[1], r[0].lower()))


def parse(text):
    raw = {}
    for line in text.splitlines():
        if line.startswith(PREFIX):
            key, _, value = line[len(PREFIX):].partition("=")
            raw[key] = value.strip()
    if not raw:
        raise ValueError("no leaderboard lines found")
    boards = {k: parse_counts(raw.get(k, "")) for k in ("mostCompleted", "currentStreak", "mostEarned")}
    boards["speedrun7"] = parse_times(raw.get("speedrun7", ""))
    return boards


def safe_name(name):
    name = re.sub(r"\s+", " ", name).strip()[:32]
    return re.sub(r"([\\*_~`|>\[\]()#])", r"\\\1", name)


def duration(seconds):
    minutes = int(seconds) // 60
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m" if hours else f"{minutes}m"


def table(rows, fmt, top=TOP):
    return "\n".join(f"{MEDALS[i] if i < 3 else f'{i + 1}.'} **{safe_name(name)}** · {fmt(value)}"
                     for i, (name, value) in enumerate(rows[:top]))


def plural(n, word):
    return f"{n:g} {word}" + ("" if n == 1 else "s")


def build_embed(boards):
    sections = [
        ("✅ Most challenges completed", "mostCompleted", lambda v: f"{v:g}", TOP),
        ("🔥 Current streak", "currentStreak", lambda v: plural(v, "day"), 3),
        ("🪙 Most tokens earned", "mostEarned", lambda v: f"{v:g}", 3),
        ("⏱️ Fastest to finish a full day's challenges", "speedrun7", duration, 3),
    ]
    fields = [{"name": title, "value": table(boards[key], fmt, top), "inline": False}
              for title, key, fmt, top in sections if boards[key]]
    return {
        "title": "🏆 The Pit · Weekly Challenge Leaderboard",
        "description": ("Season standings so far. Everyone gets the same 7 new challenges every day.\n"
                        "Hold **M** in game and open Dynamic Challenges to see today's."),
        "color": COLOR,
        "fields": fields,
        "footer": {"text": "Posted every Sunday"},
    }


def main():
    try:
        boards = parse(read_backup())
    except (paramiko.SSHException, OSError, EOFError, ValueError) as e:
        # Only the error type: details could put server info in public logs.
        print(f"Could not read the leaderboard: {type(e).__name__}", file=sys.stderr)
        sys.exit(1)
    print("Players on each board: " + ", ".join(f"{k}={len(v)}" for k, v in boards.items()))
    if not any(boards.values()):
        print("::notice::Nobody has completed a challenge yet, nothing to post")
        return
    token = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
    if not token:
        print("::error::Secret DISCORD_BOT_TOKEN is not set")
        sys.exit(1)
    channel = os.environ.get("EVENTS_CHANNEL_ID") or DEFAULT_CHANNEL
    try:
        r = requests.post(f"https://discord.com/api/v10/channels/{channel}/messages",
                          headers={"Authorization": f"Bot {token}",
                                   "User-Agent": "DiscordBot (https://github.com/Tukutupap/pz-server-tools, 1.0)"},
                          json={"embeds": [build_embed(boards)], "allowed_mentions": {"parse": []}},
                          timeout=20)
    except requests.RequestException as e:
        print(f"Discord post failed: {type(e).__name__}", file=sys.stderr)
        sys.exit(1)
    if r.status_code == 403:
        print("::error::PitBot needs View Channel, Send Messages and Embed Links in the events channel")
        sys.exit(1)
    if not r.ok:
        print(f"Discord post failed: HTTP {r.status_code}", file=sys.stderr)
        sys.exit(1)
    print("Leaderboard posted")
    announce("🏆 This week's challenge leaderboard is up:", channel, r.json()["id"])


if __name__ == "__main__":
    main()
