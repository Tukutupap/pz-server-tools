"""Watch the PZ server logs and post anything suspicious to private Discord channels.

Every run reads only what was added to the logs since the last run (over SFTP), looks for the
signs below and posts as PitBot. Alerts about admins go to the admin channel only, alerts about
everyone else to the cheat channel only. Quiet runs post nothing.

This repo, its Actions logs and its caches are public, so player names, Steam IDs, IPs and log
lines go to Discord only. The run log shows counts, and the state file holds log file names
(which are just dates) and byte offsets.

Env (GitHub secrets/vars):
  SFTP_HOST, SFTP_PORT, SFTP_USER, SFTP_PASSWORD - IndifferentBroccoli SFTP login (same as the status card)
  DISCORD_BOT_TOKEN - PitBot's token (same as the status channel name)
  CHEAT_ALERTS_CHANNEL_ID - private channel for alerts about normal players
  ADMIN_ALERTS_CHANNEL_ID - private channel for alerts about admins and what they do
  LOGS_DIR   - optional: log folder (default /server-data/Logs)
  STATE_FILE - optional: where the offsets are kept between runs
  TEST_POST  - optional: 1 posts a short "monitor is on" message to both channels and stops
"""
import calendar
import json
import math
import os
import re
import stat
import sys
import time
from collections import Counter, defaultdict

import paramiko
import requests

LOG_TYPES = ("user", "admin", "pvp", "PerkLog", "map", "cmd", "connections")
FIRST_RUN_LOOKBACK_S = 15 * 60

# PvE towns as drawn in game: name, x1, y1, x2, y2.
PVE_TOWNS = [
    ("Fallas Lake", 7065, 8124, 7489, 8543),
    ("Rosewood", 7868, 11390, 8510, 11813),
    ("West Point", 11075, 6637, 12099, 7174),
    ("Ekron", 241, 9533, 867, 9952),
]

# Faster than any car, over a distance no lag spike explains. Tiles are about a metre.
TRAVEL_MIN_TILES = 300
TRAVEL_MIN_TILES_PER_S = 70
SKILL_BURST_LEVELS = 8
SKILL_BURST_WINDOW_S = 10 * 60
DEMOLITION_MIN = 15

CHEAT_CHANNEL, ADMIN_CHANNEL = "CHEAT_ALERTS_CHANNEL_ID", "ADMIN_ALERTS_CHANNEL_ID"

RED, BLUE = 0xE74C3C, 0x3498DB
MAX_LINES = 12          # per embed
MAX_LINE_CHARS = 300

STAMP = re.compile(r"^\[(\d\d)-(\d\d)-(\d\d) (\d\d):(\d\d):(\d\d)\.\d+\]")
COORDS = re.compile(r"\((-?\d+),(-?\d+),-?\d+\)")


# ---------- reading ----------

def log_type(name):
    m = re.fullmatch(r"\d{4}-\d\d-\d\d_\d\d-\d\d_(\w+)\.txt", name)
    return m.group(1) if m and m.group(1) in LOG_TYPES else None


def connect():
    transport = paramiko.Transport((os.environ["SFTP_HOST"], int(os.environ.get("SFTP_PORT") or 22)))
    try:
        transport.connect(username=os.environ["SFTP_USER"], password=os.environ["SFTP_PASSWORD"])
        return transport, paramiko.SFTPClient.from_transport(transport)
    except BaseException:
        transport.close()
        raise


def list_folder(sftp, folder):
    """({log file name: (path, size)}, [subfolder names])"""
    found, folders = {}, []
    for entry in sftp.listdir_attr(folder):
        if stat.S_ISDIR(entry.st_mode or 0):
            folders.append(entry.filename)
        elif log_type(entry.filename):
            found[entry.filename] = (f"{folder}/{entry.filename}", entry.st_size or 0)
    return found, folders


def list_logs(sftp, root, offsets):
    """The logs that can hold new lines, and the names of all folders with older ones.

    Each boot moves the previous boot's files into logs_<date>/. Go back through those folders
    until one was already read to the end, so a run stays quick however many restarts there were.
    """
    found, folders = list_folder(sftp, root)
    folders = sorted((f for f in folders if f.startswith("logs_")), reverse=True)
    for i, folder in enumerate(folders):
        if offsets is None and i == 2:  # first run: only recent lines matter
            break
        old, _ = list_folder(sftp, f"{root}/{folder}")
        for name, where in old.items():
            found.setdefault(name, where)  # a file moved while we list is the same file
        if offsets is not None and old and all(offsets.get(n) == size for n, (_, size) in old.items()):
            break
    return found, folders


def read_from(sftp, path, offset):
    """Whole lines from offset on, and the offset after the last complete line."""
    with sftp.open(path, "rb") as f:
        f.seek(offset)
        data = f.read()
    end = data.rfind(b"\n") + 1
    return data[:end].decode("utf-8", "replace").splitlines(), offset + end


def line_time(line):
    m = STAMP.match(line)
    if not m:
        return None
    day, month, year, hour, minute, second = map(int, m.groups())
    return calendar.timegm((2000 + year, month, day, hour, minute, second))


def collect(sftp, root, state, now):
    """New lines per log type, the new state, and a function that reads a log from its start (this boot, or all of them)."""
    offsets = state.get("offsets")
    logs, folders = list_logs(sftp, root, offsets)
    lines, new_offsets = defaultdict(list), {}
    for name in sorted(logs):
        path, size = logs[name]
        start = (offsets or {}).get(name, 0)
        if start > size:  # the game starts a log over when it gets too big
            start = 0
        if start == size:
            new_offsets[name] = start
            continue
        fresh, new_offsets[name] = read_from(sftp, path, start)
        if offsets is None:
            fresh = [l for l in fresh if (line_time(l) or 0) >= now - FIRST_RUN_LOOKBACK_S]
        lines[log_type(name)] += fresh

    def read_all(kind, everything=False):
        files = dict(logs)
        for folder in folders if everything else ():
            for name, where in list_folder(sftp, f"{root}/{folder}")[0].items():
                files.setdefault(name, where)
        return [line for name in sorted(files) if log_type(name) == kind
                for line in read_from(sftp, files[name][0], 0)[0]]

    return lines, {"offsets": new_offsets}, read_all


# ---------- detecting ----------

def pve_town(x, y):
    return next((n for n, x1, y1, x2, y2 in PVE_TOWNS if x1 <= x <= x2 and y1 <= y <= y2), None)


def parse_connections(lines):
    """[(time, steam id, ip, role, username)] for each completed join."""
    joins = []
    for line in lines:
        if 'event="fully-connected"' not in line:
            continue
        f = dict(re.findall(r'([\w-]+)="([^"]*)"', line))
        joins.append((line_time(line), f.get("steam-id", ""), f.get("ip", ""),
                      f.get("role", ""), f.get("username", "")))
    return joins


def staff_names(joins, admin_lines):
    """Players whose latest known role, from joining or from a later access change, is above a normal player."""
    roles = [(when or 0, name, role) for when, _, _, role, name in joins]
    for line in admin_lines:
        m = re.search(r"\] \S.*? granted (.+?) access level on (.+)\.$", line)
        if m:
            roles.append((line_time(line) or 0, m.group(2), m.group(1)))
    latest = {name: role.lower() for _, name, role in sorted(roles, key=lambda r: r[0])}
    return {n for n, role in latest.items() if role not in ("", "user", "none", "player", "banned")}


# Each alert is (time, text, who it is about).

def anticheat(lines):
    groups = defaultdict(list)
    for line in lines:
        m = re.search(r'Anti-cheat="([^"]*)" is triggered for connection="([^"]*)" '
                      r'server-option="[^"]*" reason="(.*)" counter=\d+/\d+ action="([^"]*)"', line)
        if m:
            groups[(m.group(2), m.group(1), m.group(4))].append((line_time(line), m.group(3)))
    return [(hits[-1][0], f"🚨 **{esc(name)}** set off the **{esc(check)}** check {times(len(hits))}"
                          f" (action: {esc(action.lower())})\n　{esc(hits[-1][1])}", name)
            for (name, check, action), hits in groups.items()]


def duplicate_items(lines):
    hits = [l for l in lines if "Error: Dupe item ID" in l]
    if not hits:
        return []
    detail = hits[-1].split("Error: ", 1)[1].rstrip(".")
    return [(line_time(hits[-1]), f"📦 Duplicate item IDs {times(len(hits))}. Could be duping or a mod bug.\n　{esc(detail)}", None)]


def denied_joins(lines):
    out = Counter()
    last = {}
    for line in lines:
        m = re.search(r'access denied: user "([^"]*)" (is banned|has no validated Steam session)', line)
        if m:
            out[m.groups()] += 1
            last[m.groups()] = line_time(line)
    return [(last[k], f"⛔ **{esc(k[0])}** was refused {times(n)}: {k[1]}", k[0]) for k, n in out.items()]


def pve_attacks(lines):
    """Player against player inside a PvE town. Elsewhere killing on sight is allowed."""
    groups = defaultdict(lambda: [0, None, "", False])
    for line in lines:
        m = re.search(r'Combat: wielder="([^"]*)" coords="([^"]*)" hit target="([^"]*)" coords="([^"]*)" weapon="([^"]*)"', line)
        kill = None if m else re.search(r'Kill: "([^"]*)" (\([^)]*\)) killed "([^"]*)" (\([^)]*\))', line)
        if m:
            attacker, at, target, target_at, weapon = m.groups()
        elif kill:
            attacker, at, target, target_at = kill.groups()
            weapon = ""
        else:
            continue
        if attacker == target or weapon == "zombie":
            continue
        towns = [pve_town(int(c.group(1)), int(c.group(2))) for c in map(COORDS.search, (at, target_at)) if c]
        town = next((t for t in towns if t), None)
        if town:
            g = groups[(attacker, target, town)]
            g[0] += 0 if kill else 1
            g[1] = line_time(line)
            g[2] = weapon or g[2]
            g[3] = g[3] or bool(kill)
    out = []
    for (attacker, target, town), (hits, when, weapon, killed) in groups.items():
        did = " and ".join(filter(None, [f"hit **{esc(target)}** {times(hits)}" if hits else "",
                                         f"killed **{esc(target)}**" if killed else ""]))
        out.append((when, f"⚔️ **{esc(attacker)}** {did} in the **{town}** PvE town"
                          + (f" ({esc(weapon)})" if weapon else ""), attacker))
    return out


def fires_in_towns(lines, staff):
    groups = {}
    for line in lines:
        m = re.search(r"\] (.+) threw (\S+) at (-?\d+),(-?\d+),", line)
        if m and m.group(1) not in staff:
            town = pve_town(int(m.group(3)), int(m.group(4)))
            if town:
                n = groups.get((m.group(1), m.group(2), town), (0,))[0]
                groups[(m.group(1), m.group(2), town)] = (n + 1, line_time(line))
    return [(when, f"🔥 **{esc(name)}** threw {esc(item)} {times(n)} in the **{town}** PvE town", name)
            for (name, item, town), (n, when) in groups.items()]


def demolition(lines, staff):
    groups = defaultdict(list)
    for line in lines:
        m = re.search(r'\] \S+ "([^"]*)" (?:destroyed|removed) .* at (-?\d+)(?:\.\d+)?,(-?\d+)', line)
        if m and m.group(1) not in staff:
            groups[m.group(1)].append((line_time(line), m.group(2), m.group(3)))
    return [(hits[-1][0], f"🔨 **{esc(name)}** broke or removed {len(hits)} objects, last at {hits[-1][1]}, {hits[-1][2]}", name)
            for name, hits in groups.items() if len(hits) >= DEMOLITION_MIN]


def fast_travel(cmd_lines, perk_lines, staff):
    """Position jumps no vehicle could make. Joining, dying and respawning reset the track."""
    events = []
    for line in cmd_lines:
        m = re.search(r'\] \S+ "([^"]*)" \S+ @ (-?\d+),(-?\d+),', line)
        if m:
            events.append((line_time(line) or 0, 1, m.group(1), (int(m.group(2)), int(m.group(3)))))
    for line in perk_lines:
        m = re.search(r"\] \[\d+\]\[(.*?)\]\[[-\d,]+\]\[(Login|Died|Created Player)", line)
        if m:
            events.append((line_time(line) or 0, 0, m.group(1), None))
    last, worst = {}, {}
    for when, _, name, pos in sorted(events, key=lambda e: e[:2]):
        if name in staff:
            continue
        if pos and name in last:
            t0, p0 = last[name]
            tiles = math.dist(pos, p0)
            speed = tiles / max(when - t0, 1)
            if tiles >= TRAVEL_MIN_TILES and speed >= TRAVEL_MIN_TILES_PER_S and tiles > worst.get(name, (0,))[0]:
                worst[name] = (tiles, max(when - t0, 1), p0, pos, when)
        if pos:
            last[name] = (when, pos)
        else:
            last.pop(name, None)
    return [(when, f"💨 **{esc(name)}** moved {tiles:.0f} tiles in {secs} s, from {a[0]}, {a[1]} to {b[0]}, {b[1]}", name)
            for name, (tiles, secs, a, b, when) in worst.items()]


def skill_bursts(lines, staff):
    ups = defaultdict(list)
    for line in lines:
        m = re.search(r"\] \[\d+\]\[(.*?)\]\[[-\d,]+\]\[Level Changed\]\[(\w+)\]\[(\d+)\]", line)
        if m and m.group(1) not in staff:
            ups[m.group(1)].append((line_time(line) or 0, m.group(2), m.group(3)))
    out = []
    for name, rows in ups.items():
        for i in range(len(rows) - SKILL_BURST_LEVELS + 1):
            if rows[i + SKILL_BURST_LEVELS - 1][0] - rows[i][0] <= SKILL_BURST_WINDOW_S:
                best = {}
                for _, perk, level in rows:
                    best[perk] = level
                skills = ", ".join(f"{p} {l}" for p, l in best.items())
                out.append((rows[-1][0], f"📈 **{esc(name)}** had {len(rows)} skill changes in a few minutes: {esc(skills)}", name))
                break
    return out


def shared_accounts(new_joins, all_joins, staff):
    """First join of a username whose Steam account or connection already belongs to another one."""
    out = []
    for name in dict.fromkeys(j[4] for j in new_joins):
        mine = [j for j in all_joins if j[4] == name]
        first_new = next(j for j in new_joins if j[4] == name)
        if name in staff or not mine or mine[0][:2] != first_new[:2]:
            continue
        when, steam, ip = first_new[:3]
        others = [j for j in all_joins if j[4] != name and (j[0] or 0) <= (when or 0)]
        same_steam = sorted({j[4] for j in others if steam not in ("", "0") and j[1] == steam})
        same_ip = sorted({j[4] for j in others if ip not in ("", "null") and j[2] == ip} - set(same_steam))
        if same_steam:
            # An admin's second account is about the admin.
            about = next((n for n in same_steam if n in staff), name)
            out.append((when, f"👥 New player **{esc(name)}** uses the same Steam account as {names(same_steam)}", about))
        if same_ip:
            out.append((when, f"👥 New player **{esc(name)}** joined from the same internet connection as {names(same_ip)}"
                              " (can be family or roommates)", name))
    return out


ADMIN_ROUTINE = re.compile(r"^(?:.* )?closed server$")
ADMIN_COUNTED = [
    (re.compile(r"^(.+?) added item (\S+) in (.+)'s inventory$"), "spawned items"),
    (re.compile(r"^(.+?) teleport(?:ed)? "), "teleported"),
]


def admin_actions(lines):
    """Everything staff do with admin powers. Spawns and teleports are summed up per person."""
    counted, out = {}, []
    for line in lines:
        text = re.sub(r"^\[[^\]]*\](?:\[\w+\])? ", "", line).rstrip(".")
        if not text or ADMIN_ROUTINE.match(text):
            continue
        for pattern, what in ADMIN_COUNTED:
            m = pattern.match(text)
            if m:
                g = counted.setdefault((m.group(1), what), [0, None, Counter()])
                g[0] += 1
                g[1] = line_time(line)
                if what == "spawned items":
                    target = "" if m.group(3) == m.group(1) else f" for {m.group(3)}"
                    g[2][m.group(2) + target] += 1
                break
        else:
            out.append((line_time(line), f"🛡️ {esc(hide_secrets(text))}"))
    for (name, what), (n, when, items) in counted.items():
        text = f"🛡️ **{esc(name)}** {what} {times(n)}"
        if items:
            top = ", ".join(i + (f" x{c}" if c > 1 else "") for i, c in items.most_common(6))
            text += f": {esc(top)}" + (" and more" if len(items) > 6 else "")
        out.append((when, text))
    return out


def hide_secrets(text):
    text = re.sub(r"(with password ).*", r"\1(hidden)", text)
    return re.sub(r"(changed option \w*(?:password|token|secret)\w*=).*", r"\1(hidden)", text, flags=re.I)


def detect(lines, all_joins, admin_log):
    """({kind: alerts about normal players}, {kind: alerts about admins}, admin activity)"""
    new_joins = parse_connections(lines["connections"])
    staff = staff_names(all_joins, admin_log)
    alerts = {
        "anti-cheat": anticheat(lines["user"]),
        "duplicate items": duplicate_items(lines["user"]),
        "refused joins": denied_joins(lines["user"]),
        "pve attacks": pve_attacks(lines["pvp"]),
        "fires": fires_in_towns(lines["map"], staff),
        "demolition": demolition(lines["map"], staff),
        "fast travel": fast_travel(lines["cmd"], lines["PerkLog"], staff),
        "skill bursts": skill_bursts(lines["PerkLog"], staff),
        "shared accounts": shared_accounts(new_joins, all_joins, staff),
    }
    players = {k: [a for a in v if a[2] not in staff] for k, v in alerts.items()}
    admins = {k: [a for a in v if a[2] in staff] for k, v in alerts.items()}
    return players, admins, admin_actions(lines["admin"])


# ---------- posting ----------

def esc(text):
    text = re.sub(r"\s+", " ", str(text)).strip()
    return re.sub(r"([\\*_~`|>\[\]()#])", r"\\\1", text)


def times(n):
    return "once" if n == 1 else f"{n} times"


def names(items):
    return ", ".join(f"**{esc(i)}**" for i in items)


def embed(title, color, rows):
    rows = sorted(rows, key=lambda r: r[0] or 0)
    shown = []
    for when, text, *_ in rows[:MAX_LINES]:
        text = text if len(text) <= MAX_LINE_CHARS else text[:MAX_LINE_CHARS].rstrip("\\*") + "…"
        shown.append((f"<t:{when}:t> " if when else "") + text)
    if len(rows) > MAX_LINES:
        shown.append(f"…and {len(rows) - MAX_LINES} more")
    return {"title": title, "color": color, "description": "\n".join(shown)[:4000]}


def build_embeds(alerts, admin):
    found = [row for rows in alerts.values() for row in rows]
    embeds = []
    if found:
        embeds.append(embed("🔴 Worth a look", RED, found))
    if admin:
        embeds.append(embed("🔵 Admin activity", BLUE, admin))
    # Discord allows 6,000 characters over all embeds of a message.
    while len(embeds) > 1 and sum(len(e["title"]) + len(e["description"]) for e in embeds) > 5900:
        embeds[1]["description"] = embeds[1]["description"][:1500] + "…"
        embeds[0]["description"] = embeds[0]["description"][:3900]
        break
    return embeds


def post(variable, embeds):
    """Send to the channel named by an env variable. Returns whether it arrived; says why not in the run log."""
    for attempt in range(3):
        if attempt:
            time.sleep(5 * attempt)
        try:
            r = requests.post(f"https://discord.com/api/v10/channels/{os.environ[variable].strip()}/messages",
                              headers={"Authorization": f"Bot {os.environ['DISCORD_BOT_TOKEN'].strip()}",
                                       "User-Agent": "DiscordBot (https://github.com/Tukutupap/pz-server-tools, 1.0)"},
                              json={"embeds": embeds, "allowed_mentions": {"parse": []}}, timeout=20)
        except requests.RequestException as e:
            problem = type(e).__name__
            continue
        if r.ok:
            return True
        problem = f"HTTP {r.status_code}"
        if r.status_code in (403, 404):
            problem = "PitBot needs View Channel, Send Messages and Embed Links there"
            break
    print(f"::error::Could not post to {variable}: {problem}")
    return False


# ---------- main ----------

def load_state(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def scan(state, now):
    root = (os.environ.get("LOGS_DIR") or "/server-data/Logs").rstrip("/")
    transport, sftp = connect()
    try:
        lines, new_state, read_all = collect(sftp, root, state, now)
        if not any(lines.values()):
            return None, new_state
        # Older boots are only needed to tell whether someone who just joined is new.
        joined = bool(parse_connections(lines["connections"]))
        joins = parse_connections(read_all("connections", everything=joined))
        return detect(lines, joins, read_all("admin")), new_state
    finally:
        transport.close()


def main():
    for name in ("DISCORD_BOT_TOKEN", CHEAT_CHANNEL, ADMIN_CHANNEL):
        if not os.environ.get(name, "").strip():
            sys.exit(f"::error::{name} is not set")
    if os.environ.get("TEST_POST") == "1":
        sent = [post(channel, [{"title": f"🟢 {what} alerts are on", "color": 0x2ECC71,
                                "description": "Checks the server logs about every 5 minutes. "
                                               "No news means nothing was found."}])
                for channel, what in ((CHEAT_CHANNEL, "Cheat"), (ADMIN_CHANNEL, "Admin"))]
        sys.exit(0 if all(sent) else 1)
    path = os.environ.get("STATE_FILE") or "cheat-alerts-state.json"
    state = load_state(path)
    for attempt in range(3):
        try:
            result, new_state = scan(state, int(time.time()))
            break
        except (paramiko.SSHException, OSError, EOFError) as e:
            if attempt == 2:
                # Usually a restart. The next run picks up from the same place.
                print(f"::warning::Could not read the server logs: {type(e).__name__}")
                return
            time.sleep(10 * (attempt + 1))
    sent = []
    if result:
        players, admins, activity = result
        for channel, alerts, actions in ((CHEAT_CHANNEL, players, []), (ADMIN_CHANNEL, admins, activity)):
            print(f"{channel}: " + ", ".join(f"{k}={len(v)}" for k, v in alerts.items())
                  + f", admin activity={len(actions)}")
            embeds = build_embeds(alerts, actions)
            if embeds:
                sent.append(post(channel, embeds))
    else:
        print("No new log lines")
    # If nothing arrived, keep the old state so the next run tries again. If only one channel failed,
    # move on: trying again would repeat the message in the other one.
    if any(sent) or not sent:
        with open(path, "w") as f:
            json.dump(new_state, f, sort_keys=True)
    if not all(sent):
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # a traceback could print player data in the public run log
        sys.exit(f"::error::Unexpected {type(e).__name__} at line {e.__traceback__.tb_next.tb_lineno if e.__traceback__ and e.__traceback__.tb_next else '?'}")
