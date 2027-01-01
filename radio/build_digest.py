"""Turn one day of server logs into an anonymous fact sheet for The Pit Radio.

A "day" runs from 6 AM to 6 AM New York time, so a late night stays in one episode.

This repo is public, so the fact sheet must be safe to read by any player:
  - players appear under their season nickname, never their name or Steam ID
  - places are towns and well-known landmarks only, never coordinates
  - a landmark is left out for anyone who has logged off there (it could be a base)
  - times are only "evening", "late at night" and so on
  - nothing about stashes, airdrops or chat
  - admins are characters like everyone else, but only for normal play: what they do with admin powers
    is left out, and nothing marks them as admins (see off_air)

radio/players.json links a keyed hash of each username to a nickname. The key is the bot token,
so the hashes can't be turned back into names. If the token ever changes, the job stops instead of
mixing people up.

Env: SFTP_HOST, SFTP_PORT, SFTP_USER, SFTP_PASSWORD, DISCORD_BOT_TOKEN,
     DIGEST_DATE - optional: the day to cover, YYYY-MM-DD (default: the last full day)
"""
import hashlib
import hmac
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from logs import fetch, join_times, line_time

HERE = Path(__file__).parent
PLAYERS = HERE / "players.json"
NEW_YORK = ZoneInfo("America/New_York")
DAY_STARTS = 6

# name, x, y, radius in tiles, town or landmark
PLACES = [(n, x, y, r, "town") for n, x, y, r in [
    ("West Point", 11654, 6864, 600), ("Riverside", 6300, 5400, 600), ("Muldraugh", 10754, 9926, 700),
    ("Brandenburg", 2056, 6070, 500), ("Ekron", 634, 9746, 450), ("Irvington", 2427, 14185, 600),
    ("Echo Creek", 3589, 10952, 350), ("Louisville", 13077, 2238, 1700), ("March Ridge", 10130, 12801, 500),
    ("Fallas Lake", 7253, 8279, 350), ("Rosewood", 8159, 11661, 380), ("Valley Station", 13447, 5278, 450)]]
PLACES += [(n, x, y, r, "landmark") for n, x, y, r in [
    ("the Kentucky State Prison", 7640, 11850, 320), ("Crossroads Mall", 13936, 5832, 220),
    ("the Irvington Speedway", 928, 13044, 250), ("the Louisville airport", 15466, 2914, 500),
    ("the Muldraugh trainyard", 11651, 9890, 200), ("McCoy's Logging", 10321, 9331, 200)]]
BASE_MARGIN = 50           # around a landmark's own radius
BACK_SOON_S = 30 * 60      # a shorter absence is a crash or a reconnect, not a place to sleep

STAY_MIN_S = 3 * 60        # shorter visits are just driving through
NEARBY_TILES = 60
HORDE_S = 10 * 60          # fighting zombies you spawned yourself isn't normal play
NOTES = {
    "CompanionDogs.rename": "gave a dog a name",
    "CompanionDogs.pet": "petted a dog",
    "CompanionDogs.feed": "fed a dog",
    "CompanionDogs.water": "gave a dog water",
    "CompanionDogs.vettreat": "treated a hurt dog",
    "CompanionDogs.cdfrequipscarf": "put a scarf on a dog",
    "CompanionDogs.killzombieack": "had their dog take down a zombie",
    "stove.setOvenParamsAndToggle": "used an oven or a microwave",
    "player.onVehicleSleep": "slept in a vehicle",
    "ProjectArcade.PayCoins": "played an arcade machine",
    "ZVirusVaccine42BETA.TakeAlbumin": "took a dose of albumin, a lab medicine used with the zombie vaccine",
    "SnackTime89.OpenMysteryBox": "opened a mystery snack box",
}
# Everyday actions in ClientActionLog. The server only writes the ones named in its ClientActionLogs setting.
DAILY_LIFE = {
    "ISReadABook": "read", "ISWriteSomething": "wrote something down", "ISFitnessAction": "exercised",
    "ISEatFoodAction": "ate or smoked something", "ISDrinkFluidAction": "drank something", "ISTakePillAction": "took pills",
    "ISPickupFishAction": "caught a fish", "ISCheckTrapAction": "checked a trap", "ISChopTreeAction": "chopped down a tree",
    "ISHarvestPlantAction": "harvested a plant", "ISSeedActionNew": "planted something", "ISMilkAnimal": "milked an animal",
    "ISPetAnimal": "petted a farm animal", "ISHandcraftAction": "made something by hand", "ISRepairClothing": "mended clothes",
    "ISCutHair": "cut their hair", "ISTrimBeard": "trimmed their beard", "ISDyeHair": "dyed their hair",
    "ISApplyMakeUp": "put on makeup", "ISWashYourself": "washed up", "ISApplyBandage": "put on a bandage",
    "ISStitch": "stitched a wound", "ISSplint": "splinted a broken bone", "ISSitOnGround": "sat down on the ground",
    "ISRestAction": "stopped to rest", "ISBuryCorpse": "buried a body", "ISBurnCorpseAction": "burned a body",
    "ISHotwireVehicle": "hotwired a vehicle", "ISRepairEngine": "repaired an engine", "ISHorn": "honked a horn",
}
DIED = re.compile(r"\] user (.+?) died at \((-?\d+),(-?\d+),")


def day_bounds(day):
    start = datetime(day.year, day.month, day.day, DAY_STARTS, tzinfo=NEW_YORK)
    nxt = day + timedelta(days=1)
    return int(start.timestamp()), int(datetime(nxt.year, nxt.month, nxt.day, DAY_STARTS, tzinfo=NEW_YORK).timestamp())


def part_of_day(when):
    hour = datetime.fromtimestamp(when, NEW_YORK).hour
    for limit, label in ((4, "after midnight"), (6, "before dawn"), (12, "morning"), (17, "afternoon"),
                         (21, "evening"), (24, "late evening")):
        if hour < limit:
            return label


def place_at(x, y):
    """(name, kind) or None"""
    best = min(PLACES, key=lambda p: math.hypot(p[1] - x, p[2] - y) / p[3])
    return (best[0], best[4]) if math.hypot(best[1] - x, best[2] - y) <= best[3] else None


def about(n):
    """A loose number."""
    return n if n < 20 else round(n, -1) if n < 300 else round(n / 50) * 50


def how_long(minutes):
    return ("" if minutes < 10 else "a short while" if minutes < 45 else "a good while" if minutes < 120
            else "a few hours" if minutes < 300 else "most of the day")


def top(counts):
    """The places or times of day that hold most of the count, most first."""
    total = sum(counts.values())
    return [k for k, n in counts.most_common(3) if n >= 10 and n >= total * 0.15]


def positions(cmd):
    """{username: [(time, x, y)]}"""
    out = defaultdict(list)
    for line in cmd:
        m = re.search(r'\] \S+ "([^"]*)" \S+ @ (-?\d+),(-?\d+),', line)
        if m and (m.group(2), m.group(3)) != ("0", "0"):
            out[m.group(1)].append((line_time(line), int(m.group(2)), int(m.group(3))))
    return out


def logoff_points(user_log, connections):
    """{username: [(x, y)]} for every log off that wasn't followed by a quick return."""
    joins = defaultdict(list)
    for line in connections:
        m = re.search(r' username="([^"]*)"', line)
        if m and 'event="fully-connected"' in line:
            joins[m.group(1)].append(line_time(line))
    out = defaultdict(list)
    for line in user_log:
        m = re.search(r'"([^"]*)" disconnected player \((-?\d+),(-?\d+),', line)
        if m:
            when = line_time(line)
            if not any(when <= t <= when + BACK_SOON_S for t in joins[m.group(1)]):
                out[m.group(1)].append((int(m.group(2)), int(m.group(3))))
    return out


def off_air(admin, played):
    """{username: [(from, until)]}: when someone was using admin powers, not playing.

    After a teleport they may just be watching, so they count as playing again from their next normal
    action: a kill, a zombie hit, getting into a car, a death or a new login. played: {username: [times]}
    """
    out = defaultdict(list)
    for line in admin:
        m = re.search(r"\] (.+?) (teleport(?:ed)? |created a horde )", line)
        if m:
            name, when = m.group(1), line_time(line)
            until = when + HORDE_S if m.group(2).startswith("created") else when + 1
            out[name].append((when, min((t for t in played[name] if t >= until), default=math.inf)))
    return out


def build(lines, players, start, end):
    """The fact sheet. players: {username: label}; anyone not in it is left out."""
    homes = logoff_points(lines["user"], lines["connections"])

    def inside(rows):
        return [l for l in rows if start <= line_time(l) < end]

    def place(name, x, y):
        found = place_at(x, y)
        if found and found[1] == "landmark":
            _, cx, cy, radius, _ = next(p for p in PLACES if p[0] == found[0])
            if any(math.dist((cx, cy), h) <= radius + BASE_MARGIN for h in homes[name]):
                return None
        return found and found[0]

    played = defaultdict(list)
    for kind, pattern in (("cmd", r'\] \S+ "([^"]*)" (?:KillCount\.kills|DailyChallengeSystem\.reportWeaponKill) @'),
                          ("pvp", r'hit target="([^"]*)" .*weapon="zombie"'),
                          ("ClientActionLog", r"\]\[ISEnterVehicle\]\[(.*?)\]"),
                          ("PerkLog", r"\] \[\w+\]\[(.*?)\]\[[-\d,]+\]\[Died\]"),
                          ("user", DIED.pattern),
                          ("connections", r'event="fully-connected".* username="([^"]*)"')):
        for line in inside(lines[kind]):
            m = re.search(pattern, line)
            if m:
                played[m.group(1)].append(line_time(line))
    admin = inside(lines["admin"])
    away = off_air(admin, played)
    # XP handed out by an admin: that day's levels weren't earned.
    given_xp = {m.group(1) for m in (re.search(r" xp's to (.+?)\.?$", l) for l in admin) if m}

    def playing(name, when):
        return not any(a <= when < b for a, b in away[name])

    track = {n: [p for p in rows if playing(n, p[0])] for n, rows in positions(inside(lines["cmd"])).items() if n in players}
    track = {n: rows for n, rows in track.items() if rows}
    events, facts = [], {}

    def add(when, name, what, **more):
        events.append((when, {"when": part_of_day(when), "who": players[name], "what": what,
                              **{k: v for k, v in more.items() if v not in (None, [], 0)}}))

    def near(name, when, x, y):
        return sorted(players[o] for o, rows in track.items() if o != name
                      and any(abs(t - when) <= 120 and math.dist((x, y), (a, b)) <= NEARBY_TILES for t, a, b in rows))

    # Where people went.
    for name, rows in track.items():
        stays = []
        for when, x, y in rows:
            where = place(name, x, y)
            if stays and stays[-1][0] == where and when - stays[-1][2] <= 1800:
                stays[-1][2] = when
            else:
                stays.append([where, when, when, x, y])
        previous, left = None, 0
        for where, first, last, x, y in stays:
            if where and last - first >= STAY_MIN_S:
                if where != previous or first - left > 3600:
                    add(first, name, "was in " + where, with_=near(name, first, x, y))
                previous, left = where, last

    # Zombie hits, kills between players.
    hits, killed_by = defaultdict(list), {}
    for line in inside(lines["pvp"]):
        m = re.search(r'hit target="([^"]*)" .*weapon="zombie"', line)
        if m:
            hits[m.group(1)].append(line_time(line))
        m = re.search(r'Kill: "([^"]*)" \([^)]*\) killed "([^"]*)"', line)
        if m:
            killed_by[m.group(2)] = (line_time(line), m.group(1))

    # Deaths, new characters, skills.
    skills, season_deaths, lived_for = defaultdict(dict), Counter(), {}
    dead = set()
    # The player's own game writes PerkLog, so a death is missing there when they quit right away.
    # The server writes the user log, so add the deaths only it has.
    in_perk_log = defaultdict(list)
    for line in lines["PerkLog"]:
        m = re.search(r"\] \[\w+\]\[(.*?)\]\[[-\d,]+\]\[Died\]", line)
        if m:
            in_perk_log[m.group(1)].append(line_time(line))
    missed = []
    for line in lines["user"]:
        m = DIED.search(line)
        if m and not any(abs(line_time(line) - t) <= 60 for t in in_perk_log[m.group(1)]):
            missed.append(f"{line[:line.index(']') + 1]} [0][{m.group(1)}][{m.group(2)},{m.group(3)},0][Died]")
    for line in sorted(lines["PerkLog"] + missed, key=line_time):
        m = re.search(r"\] \[\w+\]\[(.*?)\]\[(-?\d+),(-?\d+),-?\d+\]\[(.+?)\](.*)", line)
        if not m or m.group(1) not in players or line_time(line) >= end:
            continue
        name, x, y, what, rest = m.group(1), int(m.group(2)), int(m.group(3)), m.group(4), m.group(5)
        when = line_time(line)
        season_deaths[name] += what == "Died"
        hours = re.search(r"Hours Survived: (\d+)", what + rest)
        if what.startswith("Created Player"):
            dead.discard(name)
        if what == "Died":
            dead.add(name)      # logging in as a dead survivor still writes their old hours
            lived_for.pop(name, None)
        elif hours and name not in dead:
            lived_for[name] = int(hours.group(1))
        if when < start:
            continue
        if what == "Died":
            lived = re.search(r"Hours Survived: (\d+)", rest)
            killer = killed_by.get(name, (0, None))
            add(when, name, "died", where=place(name, x, y), with_=near(name, when, x, y),
                swarmed_by_zombies=sum(when - 120 <= t <= when for t in hits[name]) >= 10 or None,
                killed_by=players.get(killer[1]) if abs(when - killer[0]) <= 30 else None,
                game_hours_lived=int(lived.group(1)) if lived else None)
        elif what.startswith("Created Player"):
            add(when, name, "woke up as a new survivor", where=place(name, x, y))
        elif what == "Level Changed":
            level = re.match(r"\[(\w+)\]\[(\d+)\]", rest)
            if level:
                skills[name][level.group(1)] = int(level.group(2))

    # Rides. Everyone who gets into the same kind of vehicle at the same spot rode together.
    rides, inside_now = [], {}
    for line in inside(lines["ClientActionLog"]):
        m = re.search(r"\] \[\w+\]\[IS(Enter|Exit)Vehicle\]\[(.*?)\]\[(-?\d+),(-?\d+),-?\d+\]\[(\w+)\]", line)
        if not m or m.group(2) not in players or not playing(m.group(2), line_time(line)):
            continue
        action, name, x, y, vehicle = m.group(1), m.group(2), int(m.group(3)), int(m.group(4)), m.group(5)
        if action == "Enter":
            inside_now[name] = (line_time(line), x, y, vehicle)
        elif name in inside_now:
            when, x0, y0, vehicle = inside_now.pop(name)
            rides.append((when, name, vehicle, (x0, y0), (x, y), line_time(line)))
    def shared(one, other):
        """Got in together, or one was picked up on the way and they got out together."""
        return other[1] != one[1] and other[2] == one[2] and (
            (abs(other[0] - one[0]) <= 180 and math.dist(other[3], one[3]) <= 40)
            or (other[0] <= one[5] and one[0] <= other[5]
                and abs(other[5] - one[5]) <= 60 and math.dist(other[4], one[4]) <= NEARBY_TILES))

    last_ride = {}
    for ride in rides:
        when, name, vehicle, a, b, out = ride
        others = [r for r in rides if shared(ride, r)]
        if math.dist(a, b) < 150:
            # Usually just moving the car. But a passenger the game puts back where they got in still took part
            # in a ride that went somewhere, unless they got back in for the real one.
            again = any(r[1] == name and r[2] == vehicle and 0 < r[0] - when <= 300 for r in rides)
            if again or not any(math.dist(r[3], r[4]) >= 150 for r in others):
                continue
        more = {"vehicle": vehicle, "with_": sorted({players[r[1]] for r in others}),
                "from_": place(name, *a), "to": place(name, *b),
                "ended_up_back_where_they_started": math.dist(a, b) < 50 or None}
        if last_ride.get(name) != more:
            add(when, name, "got into a vehicle", **more)
        last_ride[name] = more

    # Small things worth a line.
    life, driven, on_the_road = defaultdict(Counter), Counter(), Counter()
    for line in inside(lines["ClientActionLog"]):
        m = re.search(r"\] \[\w+\]\[(\w+)\]\[(.*?)\]\[", line)
        if m and m.group(1) in DAILY_LIFE and m.group(2) in players and playing(m.group(2), line_time(line)):
            life[m.group(2)][DAILY_LIFE[m.group(1)]] += 1
    for when, name, _, a, b, out in rides:
        driven[name] += math.dist(a, b)
        on_the_road[name] += (out - when) / 60 if math.dist(a, b) >= 150 else 0
    music, fights = Counter(), defaultdict(set)
    for name, times in hits.items():
        fights[name] |= {t // 300 for t in times}
    windows, kills, seen = Counter(), defaultdict(Counter), set()
    shots, moved_items, kills_when, kills_where = Counter(), Counter(), defaultdict(Counter), defaultdict(Counter)
    for line in inside(lines["cmd"]):
        m = re.search(r'\] \S+ "([^"]*)" (\S+) @ (-?\d+),(-?\d+),', line)
        if not m or m.group(1) not in players or not playing(m.group(1), line_time(line)):
            continue
        name, command = m.group(1), m.group(2)
        if command in NOTES and (name, command) not in seen:
            add(line_time(line), name, NOTES[command])
        if command in NOTES and command != "CompanionDogs.rename":
            seen.add((name, command))
        windows[name] += command == "vehicle.damageWindow"
        music[name] += command in ("NewMusic.moodInterval", "NewMusic.reportCompletion")
        if command in ("KillCount.kills", "DailyChallengeSystem.reportWeaponKill"):
            kills[name][command] += 1
        if command == "KillCount.kills":
            fights[name].add(line_time(line) // 300)
            kills_when[name][part_of_day(line_time(line))] += 1
            kills_where[name][place(name, int(m.group(3)), int(m.group(4))) or "somewhere without a name"] += 1
        shots[name] += command == "SWMG.consumeRound"
        moved_items[name] += command == "ETW.ISInventoryTransferActionPerformed"
    for line in inside(lines["map"]):
        m = re.search(r"\] (?:\S+ )?\"?(.+?)\"? threw Base\.Molotov at", line)
        if m and m.group(1) in players and playing(m.group(1), line_time(line)):
            add(line_time(line), m.group(1), "threw a molotov")

    active = set(track) | {n for n in kills} | set(life)
    for name in active:
        # The two counters disagree a little, so use the lower one.
        killed = min(kills[name][c] for c in ("KillCount.kills", "DailyChallengeSystem.reportWeaponKill"))
        slots = {t // 300 for t, _, _ in track.get(name, [])}
        facts[players[name]] = {k: v for k, v in {
            "zombies_killed_at_least_about": about(killed),
            "deaths_today": sum(e["who"] == players[name] and e["what"] == "died" for _, e in events),
            "deaths_this_season": season_deaths[name],
            "time_played": how_long(len(slots) * 5),
            "hardly_any_fighting": len(slots) >= 9 and len(slots & fights[name]) <= len(slots) * 0.15,
            "time_on_the_road": how_long(on_the_road[name]),
            "distance_driven": "a very long way" if driven[name] >= 12000 else "a fair way" if driven[name] >= 3000 else "",
            "listened_to_music": "a lot" if music[name] >= 30 else "some" if music[name] >= 3 else "",
            "everyday_things_they_did": {what: about(n) for what, n in life[name].most_common(12)},
            "game_days_this_survivor_has_lasted": lived_for.get(name, 0) // 24,
            "most_kills_when": top(kills_when[name]),
            "most_kills_where": top(kills_where[name]),
            "times_hit_by_zombies": about(len(hits[name])),
            "shots_fired_about": about(shots[name]) if shots[name] >= 10 else 0,
            "busy_looting_or_sorting_things": moved_items[name] >= 150,
            "car_windows_broken": windows[name] if windows[name] >= 5 else 0,
            # A long list means skills were restored from a journal, not earned in a day.
            "skill_levels_reached": skills[name] if len(skills[name]) <= 8 and name not in given_xp else {},
        }.items() if v}

    # Who spent time together.
    together = Counter()
    spots = {n: {t // 60: (x, y) for t, x, y in rows} for n, rows in track.items()}
    for a in spots:
        for b in spots:
            if a < b:
                together[a, b] = sum(math.dist(p, spots[b][t]) <= NEARBY_TILES for t, p in spots[a].items() if t in spots[b])
    events.sort(key=lambda e: e[0])
    return {
        # Online but nothing to tell: not in the story.
        "players": {who: f for who, f in sorted(facts.items()) if f or any(e["who"] == who for _, e in events)},
        "events_in_order": [{k.rstrip("_"): v for k, v in e.items()} for _, e in events],
        "time_together": [{"who": sorted((players[a], players[b])),
                           "how_long": "most of the day" if n >= 180 else "a good while" if n >= 45 else "a short while"}
                          for (a, b), n in together.most_common() if n >= 5],
    }


def player_id(name):
    return hmac.new(os.environ["DISCORD_BOT_TOKEN"].strip().encode(), name.encode(), hashlib.sha256).hexdigest()[:16]


def label_players(names, book):
    """{username: label}. Adds newcomers to the book. names: in order of first join.

    book["players"] is {id: nickname}; null is a newcomer without a nickname, false is someone to leave out.
    book["first"] names the first joiners of the season, used once, when there are no players yet.
    """
    known = book["players"]
    ids = {name: player_id(name) for name in names}
    if known and not any(i in known for i in ids.values()):
        sys.exit("::error::No known player matches. Did the bot token change? Nothing was written.")
    if not known:
        for name, nickname in zip(names, book.pop("first", [])):
            known[ids[name]] = nickname
    for name in names:
        known.setdefault(ids[name], None)
    unnamed = [i for i, nickname in known.items() if nickname is None]
    return {name: known[i] or f"Newcomer {unnamed.index(i) + 1}" for name, i in ids.items() if known[i] is not False}


def main():
    wanted_day = os.environ.get("DIGEST_DATE", "").strip()
    now = datetime.now(NEW_YORK)
    day = (datetime.strptime(wanted_day, "%Y-%m-%d").date() if wanted_day
           else (now - timedelta(days=1, hours=DAY_STARTS)).date())
    start, end = day_bounds(day)
    if end > now.timestamp():
        sys.exit(f"::error::{day} isn't over yet")
    book = json.loads(PLAYERS.read_text())
    season = int(datetime.fromisoformat(book["season_start"]).timestamp())
    lines = fetch({"connections": season, "user": season, "PerkLog": season,
                   "cmd": start, "pvp": start, "ClientActionLog": start, "map": start, "admin": start})
    joined = [n for n, t in sorted(join_times(lines["connections"]).items(), key=lambda j: j[1]) if t < end]
    players = label_players(joined, book) if joined else {}
    digest = {"day": str(day), "weekday": day.strftime("%A"), **build(lines, players, start, end)}
    digest["anyone_played"] = bool(digest["players"])
    PLAYERS.write_text(json.dumps(book, indent=2, ensure_ascii=False) + "\n")
    out = HERE / "digests" / f"{day}.json"
    out.write_text(json.dumps(digest, indent=1, ensure_ascii=False) + "\n")
    print(f"{day}: {len(digest['players'])} players, {len(digest['events_in_order'])} events")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # a traceback could print player data in the public run log
        tb = e.__traceback__
        while tb and tb.tb_next:
            tb = tb.tb_next
        sys.exit(f"::error::Unexpected {type(e).__name__} at line {tb.tb_lineno if tb else '?'}")
