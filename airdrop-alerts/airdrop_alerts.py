"""Post airdrops to the Discord #events channel.

The Airdrop mod writes a line to the server's DebugLog when it marks a drop, when the crate lands
and when it is looted or removed. Every run reads only what was added since the last run (over SFTP),
posts one message per drop as PitBot and edits that message as the drop moves along.

Posts give the general area only. The area names come from the drop list on the server. Its coordinates
are used to match a drop to a name and are never posted, stored or printed.

This repo and its Actions logs are public, so log lines and player names are never printed or stored.

Env (GitHub secrets/vars):
  SFTP_HOST, SFTP_PORT, SFTP_USER, SFTP_PASSWORD - IndifferentBroccoli SFTP login (same as the status card)
  DISCORD_BOT_TOKEN - PitBot's token (same as the status channel name)
  EVENTS_CHANNEL_ID - optional: channel that gets the posts (default #events)
  GENERAL_CHANNEL_ID - optional: channel that gets a line with a link to each new post (default #general)
  LOCATIONS_PATH - optional: the drop list on the server
  LOGS_DIR   - optional: log folder (default /server-data/Logs)
  STATE_FILE - optional: where the position in the log and the open drop are kept between runs
"""
import calendar
import hashlib
import hmac
import json
import math
import os
import re
import sys
import time

import paramiko
import requests

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "announce"))
from announce import announce  # noqa: E402

DEFAULT_CHANNEL = "1047644814189019207"  # #events
FIRST_RUN_LOOKBACK_S = 15 * 60
# Same as the mod's sandbox settings AirdropIntervalHours and AirdropLifetimeMinutes.
WAIT_S = 24 * 3600      # a marked drop nobody visits is cancelled after this
LIFETIME_S = 30 * 60    # the crate is removed this long after it lands
GRACE_S = 5 * 60        # let the log line win over the clock

# The [locations] part of this file has a "Name | x,y" line for each drop spot.
DEFAULT_LOCATIONS = "/server-data/mod_storage/thepitairdrops/airdrops.txt"
LOCATION_RADIUS = 60            # a crate lands a few tiles away from its listed spot
MAP_OFFSET_TILES = (150, 220)   # how far the map link opens from the real spot

# For the Airdrop mod's own drop spots, when the file isn't there or doesn't list the drop.
# These points are deliberately off the real spots too.
AREAS = [
    ("March Ridge", 10000, 12650),
    ("Echo Creek", 3450, 11000),
    ("Kentucky State Prison", 7650, 11700),
    ("Irvington Speedway", 1200, 12920),
]
AREA_RADIUS = 300

# PvE towns as drawn in game: x1, y1, x2, y2 (same as in cheat-alerts).
PVE_TOWNS = [
    (7065, 8124, 7489, 8543),    # Fallas Lake
    (7868, 11390, 8510, 11813),  # Rosewood
    (11075, 6637, 12099, 7174),  # West Point
    (241, 9533, 867, 9952),      # Ekron
]

ORANGE, GREEN, GREY = 0xE67E22, 0x2ECC71, 0x95A5A6

LOG_NAME = re.compile(r"\d{4}-\d\d-\d\d_\d\d-\d\d_DebugLog-server\.txt")
STAMP = re.compile(r"^\[(\d\d)-(\d\d)-(\d\d) (\d\d):(\d\d):(\d\d)\.\d+\]")
XY = r"at x=(-?\d+) y=(-?\d+)"
MARKED = re.compile(r"\[AirdropMod\] Pending Modo 2 airdrop zone marked " + XY)
LANDED = re.compile(r"\[AirdropMod\] (?:Pending Modo 2 airdrop materialized|Airdrop spawned) " + XY)
LOOTED = re.compile(r"\[AirdropMod\] Airdrop \S+ was completely looted")
REMOVED = re.compile(r"\[AirdropMod\] (?:Cleanup executed for airdrop|Airdrop container removed by the world|/nodrop requested)")


# ---------- reading ----------

def connect():
    transport = paramiko.Transport((os.environ["SFTP_HOST"], int(os.environ.get("SFTP_PORT") or 22)))
    try:
        transport.connect(username=os.environ["SFTP_USER"], password=os.environ["SFTP_PASSWORD"])
        return transport, paramiko.SFTPClient.from_transport(transport)
    except BaseException:
        transport.close()
        raise


def list_logs(sftp, root, last_name):
    """[(name, path, size)], oldest first: this boot's log and, after a restart, the ones since last_name.

    Each boot moves the previous boot's files into logs_<date>/.
    """
    def in_folder(folder):
        return {e.filename: (f"{folder}/{e.filename}", e.st_size or 0)
                for e in sftp.listdir_attr(folder) if LOG_NAME.fullmatch(e.filename)}

    found = in_folder(root)
    if last_name and last_name not in found:
        folders = sorted((e.filename for e in sftp.listdir_attr(root) if e.filename.startswith("logs_")), reverse=True)
        for folder in folders[:10]:
            for name, where in in_folder(f"{root}/{folder}").items():
                found.setdefault(name, where)
            if last_name in found:
                break
    return [(n, *found[n]) for n in sorted(found) if not last_name or n >= last_name]


def read_new(sftp, root, state, now):
    """New airdrop lines, the log they end in and the offset after its last whole line."""
    name, offset = state.get("log"), state.get("offset", 0)
    lines = []
    for current, path, size in list_logs(sftp, root, name):
        start = offset if current == name and offset <= size else 0
        with sftp.open(path, "rb") as f:
            f.prefetch(size) if start == 0 else f.seek(start)
            data = f.read()
        end = data.rfind(b"\n") + 1
        lines += [l for l in data[:end].decode("utf-8", "replace").splitlines() if "[AirdropMod]" in l]
        name, offset = current, start + end
    if not state:  # first run: older drops are over
        lines = [l for l in lines if (line_time(l) or 0) >= now - FIRST_RUN_LOOKBACK_S]
    return lines, name, offset


def parse_locations(text):
    """[(name, x, y)] from the [locations] part of the drop list."""
    spots, section = [], ""
    for line in map(str.strip, text.splitlines()):
        if line.startswith("["):
            section = line.lower()
        elif section == "[locations]":
            m = re.fullmatch(r"([^#|][^|]*?)\s*\|\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*-?\d+)?", line)
            if m:
                spots.append((m.group(1), int(m.group(2)), int(m.group(3))))
    return spots


def read_locations(sftp):
    try:
        with sftp.open(os.environ.get("LOCATIONS_PATH") or DEFAULT_LOCATIONS, "rb") as f:
            return parse_locations(f.read().decode("utf-8", "replace"))
    except FileNotFoundError:
        return []


def line_time(line):
    """The server logs in UTC."""
    m = STAMP.match(line)
    if not m:
        return None
    day, month, year, hour, minute, second = map(int, m.groups())
    return calendar.timegm((2000 + year, month, day, hour, minute, second))


# ---------- following the drop ----------

def map_point(name, x, y):
    """A point near the spot, the same one every time so that several posts can't be averaged out.

    This code is public, so the direction and distance depend on a secret.
    """
    key = os.environ.get("DISCORD_BOT_TOKEN", "").strip().encode()
    digest = hmac.new(key, f"{name}|{x}|{y}".encode(), hashlib.sha256).digest()
    angle = int.from_bytes(digest[:4], "big") / 2**32 * 2 * math.pi
    low, high = MAP_OFFSET_TILES
    distance = low + int.from_bytes(digest[4:8], "big") / 2**32 * (high - low)
    return [round(x + distance * math.cos(angle)), round(y + distance * math.sin(angle))]


def describe(x, y, locations):
    """What may be told about a drop: {area, map, pvp}. All empty for a crate placed somewhere unlisted."""
    pvp = not any(x1 <= x <= x2 and y1 <= y <= y2 for x1, y1, x2, y2 in PVE_TOWNS)
    near = min(locations, key=lambda s: math.dist(s[1:], (x, y)), default=None)
    if near and math.dist(near[1:], (x, y)) <= LOCATION_RADIUS:
        return {"area": near[0], "map": map_point(*near), "pvp": pvp}
    for name, ax, ay in AREAS:
        if abs(x - ax) <= AREA_RADIUS and abs(y - ay) <= AREA_RADIUS:
            return {"area": name, "map": [ax, ay], "pvp": pvp}
    return {"area": None, "map": None, "pvp": False}


def follow(lines, drop, now, locations=()):
    """Every drop these lines touch, oldest first. A drop is {area, map, pvp, status, since[, message]}."""
    drops = [dict(drop)] if drop else []

    def is_open():
        return drops and drops[-1]["status"] in ("marked", "landed")

    def close(status):
        if is_open():
            drops[-1]["status"] = status

    for line in lines:
        when = line_time(line) or now
        marked, landed = MARKED.search(line), LANDED.search(line)
        if marked or landed:
            what = describe(*map(int, (marked or landed).groups()), locations)
            if landed and is_open() and drops[-1]["status"] == "marked":
                drops[-1].update(what, status="landed", since=when)
            else:
                close("gone")
                drops.append({**what, "status": "marked" if marked else "landed", "since": when})
        elif LOOTED.search(line):
            close("looted")
        elif REMOVED.search(line):
            close("gone")
    # The mod logs nothing when an unvisited drop runs out, and a crash can swallow the other lines.
    if is_open():
        limit = WAIT_S if drops[-1]["status"] == "marked" else LIFETIME_S
        if now > drops[-1]["since"] + limit + GRACE_S:
            drops[-1]["status"] = "gone"
    return drops


# ---------- posting ----------

def build_embed(drop):
    since = drop["since"]
    place = f"in the **{drop['area']}** area" if drop["area"] else "somewhere in Knox Country"
    where = ""
    if drop["map"]:
        x, y = drop["map"]
        where += f"📍 [Show the area on the map](https://zomboidmap.com/#7.5/{x}/{y}/o:streets,pois)\n"
    if drop["pvp"]:
        where += "⚔️ Outside the PvE towns, so PVP is on.\n"
    if drop["status"] == "marked":
        return {"title": "📦 Airdrop incoming", "color": ORANGE, "description":
                f"A supply drop is coming down {place}. The crate lands when the first player gets close, "
                f"then you have {LIFETIME_S // 60} minutes to loot it.\n\n{where}"
                f"⏳ Called off <t:{since + WAIT_S}:R> if nobody shows up."}
    if drop["status"] == "landed":
        return {"title": "📦 The airdrop has landed", "color": GREEN, "description":
                f"The crate is on the ground {place}.\n\n{where}⏳ Gone <t:{since + LIFETIME_S}:R>."}
    ending = "Somebody emptied the crate." if drop["status"] == "looted" else "This drop is no longer there."
    return {"title": "📦 Airdrop over", "color": GREY, "description": f"{ending}\n\nIt was {place}."}


def events_channel():
    return os.environ.get("EVENTS_CHANNEL_ID", "").strip() or DEFAULT_CHANNEL


def send(embed, message=None):
    """Post, or edit the given message. Returns the message id, or None if that message was deleted."""
    token = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
    if not token:
        sys.exit("::error::Secret DISCORD_BOT_TOKEN is not set")
    url = f"https://discord.com/api/v10/channels/{events_channel()}/messages" + (f"/{message}" if message else "")
    try:
        r = requests.request("PATCH" if message else "POST", url,
                             headers={"Authorization": f"Bot {token}",
                                      "User-Agent": "DiscordBot (https://github.com/Tukutupap/pz-server-tools, 1.0)"},
                             json={"embeds": [embed], "allowed_mentions": {"parse": []}}, timeout=20)
    except requests.RequestException as e:
        sys.exit(f"Discord post failed: {type(e).__name__}")
    if message and r.status_code == 404:
        return None
    if r.status_code == 403:
        sys.exit("::error::PitBot needs View Channel, Send Messages and Embed Links in the events channel")
    if not r.ok:
        sys.exit(f"Discord post failed: HTTP {r.status_code}")
    return r.json()["id"]


def publish(drops, before):
    """Bring Discord up to date. Returns the drop to keep following, if any."""
    for drop in drops:
        still_open = drop["status"] in ("marked", "landed")
        if drop.get("message"):
            if drop != before:
                send(build_embed(drop), drop["message"])
                print(f"Updated the post: {drop['status']}")
        elif still_open:
            drop["message"] = send(build_embed(drop))
            print(f"Posted a drop: {drop['status']}")
            news = "An airdrop is on its way" if drop["status"] == "marked" else "An airdrop has landed"
            announce(f"📦 {news}. Details:", events_channel(), drop["message"])
    last = drops[-1] if drops else None
    return last if last and last["status"] in ("marked", "landed") else None


# ---------- main ----------

def load_state(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def read_server(state, now):
    root = (os.environ.get("LOGS_DIR") or "/server-data/Logs").rstrip("/")
    transport, sftp = connect()
    try:
        return (*read_new(sftp, root, state, now), read_locations(sftp))
    finally:
        transport.close()


def main():
    path = os.environ.get("STATE_FILE") or "airdrop-alerts-state.json"
    state, now = load_state(path), int(time.time())
    for attempt in range(3):
        try:
            lines, log, offset, locations = read_server(state, now)
            break
        except (paramiko.SSHException, OSError, EOFError) as e:
            if attempt == 2:
                # Usually a restart. The next run picks up from the same place.
                print(f"::warning::Could not read the server logs: {type(e).__name__}")
                return
            time.sleep(10 * (attempt + 1))
    before = state.get("drop")
    drop = publish(follow(lines, before, now, locations), before)
    print(f"New airdrop lines: {len(lines)}. Drop being followed: {'yes' if drop else 'no'}")
    # Saved last: if the post failed, the next run tries the same lines again.
    with open(path, "w") as f:
        json.dump({"log": log, "offset": offset, "drop": drop}, f, sort_keys=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # a traceback could print player data in the public run log
        sys.exit(f"::error::Unexpected {type(e).__name__}")
