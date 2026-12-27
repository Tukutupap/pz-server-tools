"""Check a Pit Radio episode, save it and post it to Discord as PitBot.

The daily writing task starts this through the "Pit Radio episode" workflow. The checks catch what must
never go out: real player names, coordinates, clock times, links and pings. If one fails, nothing is posted.
Sending the same day again edits the message that is already there.

Env: EPISODE_DATE (YYYY-MM-DD, the day the episode covers), EPISODE_TEXT (empty: use the saved file),
     NICKNAMES - optional JSON, {"Newcomer 1": "The Lamplighter"}
     CHARACTERS - optional new content for CHARACTERS.md
     CHECK_ONLY - 1 runs the checks and stops
     GENERAL_CHANNEL_ID - optional: channel that gets a line with a link to each new episode (default #general)
     RADIO_CHANNEL_ID, DISCORD_BOT_TOKEN, SFTP_* as in the other jobs
"""
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import requests

from logs import fetch, join_times

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "announce"))
from announce import announce  # noqa: E402

HERE = Path(__file__).parent
PLAYERS, POSTED, CHARACTERS = HERE / "players.json", HERE / "posted.json", HERE / "CHARACTERS.md"
COLOR = 0xE67E22
MAX_CHARS = 3900           # Discord allows 4096 in an embed

BANNED = [
    (r"\b\d{1,2}[:.]\d\d\b|\b\d{1,2} ?[AaPp]\.?[Mm]\b", "a clock time"),
    (r"\b\d+[- ](?:minute|hour|second)s?\b", "an exact duration"),
    (r"\b\d{3,5} ?[,x] ?\d{4,5}\b", "coordinates"),
    (r"https?://|discord\.gg|www\.", "a link"),
    (r"@everyone|@here|<[@#]", "a ping"),
    (r"\bNewcomer \d", "a newcomer without a nickname"),
    (r"\b\d{17}\b|\b\d{1,3}(?:\.\d{1,3}){3}\b", "a Steam ID or an IP"),
]


def problems(text, names):
    """What is wrong with a text, without repeating the text: the run log is public."""
    found = [what for pattern, what in BANNED if re.search(pattern, text)]
    if any(re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text, re.I if len(n) >= 6 else 0) for n in names if len(n) >= 3):
        found.append("a real player name")
    return found


def split_title(text):
    title, _, body = text.strip().partition("\n")
    m = re.fullmatch(r"# (Episode \d+: .{1,80})", title.strip())
    return (m.group(1), body.strip()) if m else (None, body.strip())


def add_nicknames(book, given):
    """Fill in newcomers by their number in the fact sheet. Names already given never change."""
    unnamed = [i for i, nickname in book["players"].items() if nickname is None]
    used = {n.lower() for n in book["players"].values() if n}
    new = {}
    for label, nickname in given.items():
        m = re.fullmatch(r"Newcomer (\d+)", label)
        if not m or not 1 <= int(m.group(1)) <= len(unnamed):
            sys.exit("::error::NICKNAMES names a newcomer who isn't in players.json")
        if not re.fullmatch(r"The [A-Z][A-Za-z' -]{1,24}", nickname) or nickname.lower() in used:
            sys.exit("::error::A nickname is already used, or doesn't look like 'The Something'")
        used.add(nickname.lower())
        new[unnamed[int(m.group(1)) - 1]] = nickname
    book["players"].update(new)


def send(channel, message_id, embed):
    """Post, or edit when there is a message id. Returns the message id."""
    url = f"https://discord.com/api/v10/channels/{channel}/messages" + (f"/{message_id}" if message_id else "")
    r = requests.request("PATCH" if message_id else "POST", url, timeout=20,
                         headers={"Authorization": f"Bot {os.environ['DISCORD_BOT_TOKEN'].strip()}",
                                  "User-Agent": "DiscordBot (https://github.com/Tukutupap/pz-server-tools, 1.0)"},
                         json={"embeds": [embed], "allowed_mentions": {"parse": []}})
    if r.status_code == 429:
        time.sleep(float(r.json().get("retry_after", 5)) + 1)
        return send(channel, message_id, embed)
    if not r.ok:
        sys.exit(f"::error::Discord said HTTP {r.status_code}. PitBot needs View Channel, Send Messages and Embed Links.")
    return r.json()["id"]


def main():
    day = os.environ["EPISODE_DATE"].strip()
    datetime.strptime(day, "%Y-%m-%d")
    path = HERE / "episodes" / f"{day}.md"
    text = os.environ.get("EPISODE_TEXT", "").replace("\r\n", "\n").strip() or path.read_text().strip()
    characters = os.environ.get("CHARACTERS", "").replace("\r\n", "\n").strip()
    nicknames = json.loads(os.environ.get("NICKNAMES", "").strip() or "{}")
    book = json.loads(PLAYERS.read_text())
    add_nicknames(book, nicknames)

    season = int(datetime.fromisoformat(book["season_start"]).timestamp())
    names = list(join_times(fetch({"connections": season})["connections"]))
    title, body = split_title(text)
    wrong = problems(text, names) + [f"{p} (nicknames)" for p in problems(" ".join(nicknames.values()), names)]
    wrong += [f"{p} (characters)" for p in problems(characters, names)]
    if not title:
        wrong.append("no '# Episode N: Title' on the first line")
    if len(body) > MAX_CHARS:
        wrong.append(f"{len(body)} characters, the limit is {MAX_CHARS}")
    if wrong:
        sys.exit("::error::Not posted. The episode has " + "; ".join(wrong))
    print(f"{day}: checks passed, {len(body)} characters")
    if os.environ.get("CHECK_ONLY") == "1":
        return

    posted = json.loads(POSTED.read_text()) if POSTED.exists() else {}
    channel, is_new = os.environ["RADIO_CHANNEL_ID"].strip(), day not in posted
    posted[day] = send(channel, posted.get(day),
                       {"title": f"📻 {title}", "description": body, "color": COLOR})
    POSTED.write_text(json.dumps(posted, indent=1) + "\n")
    path.write_text(text + "\n")
    PLAYERS.write_text(json.dumps(book, indent=2, ensure_ascii=False) + "\n")
    if characters:
        CHARACTERS.write_text(characters + "\n")
    if is_new:
        announce("📻 A new Pit Radio episode is out:", channel, posted[day])


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # a traceback could print player data in the public run log
        tb = e.__traceback__
        while tb and tb.tb_next:
            tb = tb.tb_next
        sys.exit(f"::error::Unexpected {type(e).__name__} at line {tb.tb_lineno if tb else '?'}")
