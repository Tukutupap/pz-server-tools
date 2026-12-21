"""Keep a Discord mod list channel in sync with the server's WorkshopItems= line.

Reads pzserver.ini over SFTP (only the WorkshopItems= line is used; nothing else is
logged or stored), looks up each Workshop item's title on Steam, and edits the
webhook's message so the channel always shows the current list in ONE message
(clickable Steam links only if they fit, plain names otherwise).

Env (GitHub secrets/vars):
  SFTP_HOST, SFTP_PORT, SFTP_USER, SFTP_PASSWORD - IndifferentBroccoli SFTP login (same as the status card)
  DISCORD_MODLIST_WEBHOOK - webhook URL of the #mod-list channel
  INI_PATH      - default /server-data/Server/pzserver.ini
  EXCLUDE_IDS   - comma list of Workshop IDs to leave out (default: the ThePitStatus helper mod)
  STATE_FILE    - where the message ids + content hash are kept (committed; holds no mod names)
"""
import hashlib
import json
import os
import re
import sys
import time

import paramiko
import requests

STATE_FILE = os.environ.get("STATE_FILE", "mod-list/state.json")
STEAM_API = "https://api.steampowered.com/ISteamRemoteStorage/GetPublishedFileDetails/v1/"
LINK = "https://steamcommunity.com/sharedfiles/filedetails/?id="
MAX_DESC = 4000  # Discord embed description limit is 4096
COLOR = 0x8E44AD
MSG_LIMIT = 5800  # Discord allows 6000 characters of embeds per message


def read_workshop_ids():
    """Read the ini, retrying a few times: the SFTP server drops connections while it restarts."""
    for attempt in range(4):
        try:
            return _read_workshop_ids()
        except (paramiko.SSHException, OSError, EOFError) as e:
            if attempt == 3:
                raise
            print(f"SFTP attempt {attempt + 1} failed ({type(e).__name__}), retrying", file=sys.stderr)
            time.sleep(15 * (attempt + 1))


def _read_workshop_ids():
    host = os.environ["SFTP_HOST"]
    port = int(os.environ.get("SFTP_PORT") or 22)
    path = os.environ.get("INI_PATH") or "/server-data/Server/pzserver.ini"
    transport = paramiko.Transport((host, port))
    try:
        transport.connect(username=os.environ["SFTP_USER"], password=os.environ["SFTP_PASSWORD"])
        sftp = paramiko.SFTPClient.from_transport(transport)
        with sftp.open(path, "r") as f:
            text = f.read().decode("utf-8", "replace")
    finally:
        transport.close()
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("WorkshopItems="):
            ids = [x.strip() for x in line.split("=", 1)[1].split(";")]
            return [x for x in dict.fromkeys(ids) if x.isdigit()]
    raise RuntimeError("WorkshopItems= line not found")


def steam_details(ids):
    """Workshop id -> (title, tags) from Steam's public API (no key needed)."""
    info = {}
    for i in range(0, len(ids), 100):
        chunk = ids[i:i + 100]
        data = {"itemcount": len(chunk)}
        for n, wid in enumerate(chunk):
            data[f"publishedfileids[{n}]"] = wid
        r = requests.post(STEAM_API, data=data, timeout=30)
        r.raise_for_status()
        for item in r.json()["response"].get("publishedfiledetails", []):
            if item.get("result") == 1 and item.get("title"):
                tags = {t.get("tag", "") for t in item.get("tags", [])}
                info[item["publishedfileid"]] = (item["title"].strip(), tags)
    return info


# Sections, checked top to bottom; a mod goes in the first one that matches.
# Based on Steam tags (mod authors pick them), with a few title hints.
SECTIONS = [
    ("🧱 Frameworks & libraries", lambda t, tags: re.search(r"framework|librar|\blib\b|\bcore\b", t, re.I)),
    ("🔫 Weapons", lambda t, tags: "Weapons" in tags),
    ("🍳 Food & cooking", lambda t, tags: "Food" in tags),
    ("👕 Clothing, gear & looks", lambda t, tags: "Clothing/Armor" in tags
        or re.search(r"hair|armor|backpack|body", t, re.I)),
    ("🚗 Vehicles", lambda t, tags: "Vehicles" in tags or re.search(r"vehicle|engine", t, re.I)),
    ("🖥️ Interface & quality of life", lambda t, tags: "Interface" in tags),
    ("🔨 Building & crafting", lambda t, tags: "building" in tags),
    ("🎲 Gameplay & fun", lambda t, tags: True),
]
VERSION_TAG = re.compile(r"\s*[\[(][^\])]*(?:\b4[12]|\bB4|MP\b|SP\b|STABLE)[^\])]*[\])]\s*", re.I)


def clean(title):
    title = VERSION_TAG.sub(" ", title)  # drop "[B42]", "[42.21MP]", "(BUILD 42 STABLE)"...
    title = re.sub(r"\s+", " ", title).strip(" -|") or title
    title = title.replace("[", "(").replace("]", ")")  # brackets break [text](link)
    title = re.sub(r"([\\*_~`])", r"\\\1", title).replace("||", "|")  # escape markdown; a lone | is fine
    return title[:80]


def build_embeds(groups, linked):
    """One embed per section. Linked: one '• [name](link)' per line; plain: 'name · name · ...'."""
    if linked:
        intro = "Every Workshop mod running on the server. Click a name to open it on Steam."
        sep, fmt = "\n", lambda name, wid: f"• [{name}]({LINK}{wid})"
    else:
        intro = "Every Workshop mod running on the server. Search a name on the Steam Workshop to read about it."
        sep, fmt = " · ", lambda name, wid: name
    total = sum(len(v) for v in groups.values())
    embeds = [{
        "title": f"🧩 The Pit · Mod List ({total} mods)",
        "description": (intro + "\nNo need to subscribe: the game downloads them when you join.\n"
                        "Sections come from the mods' Steam tags, so a few may sit in an odd spot."),
        "color": COLOR,
    }]
    for section, _ in SECTIONS:
        items = [fmt(name, wid) for _, name, wid in sorted(groups[section])]
        if not items:
            continue
        part, cur = 1, ""
        for item in items:
            if cur and len(cur) + len(sep) + len(item) > MAX_DESC:
                embeds.append({"title": f"{section} ({len(items)})" + (f" · {part}" if part > 1 else ""),
                               "description": cur, "color": COLOR})
                part, cur = part + 1, item
            else:
                cur = f"{cur}{sep}{item}" if cur else item
        embeds.append({"title": f"{section} ({len(items)})" + (f" · {part}" if part > 1 else ""),
                       "description": cur, "color": COLOR})
    return embeds


def pack(embeds):
    """Pack embeds into messages: max 10 embeds and 6000 characters per message."""
    msgs, cur, size = [], [], 0
    for e in embeds:
        n = len(e["title"]) + len(e["description"])
        if cur and (size + n > MSG_LIMIT or len(cur) == 10):
            msgs.append(cur)
            cur, size = [], 0
        cur.append(e)
        size += n
    if cur:
        msgs.append(cur)
    return msgs


def build_messages(ids, details):
    """Prefer clickable Steam links, but only if the whole list fits in ONE message.
    About 150 linked mods take ~14k characters (a message holds 6k), so in practice
    the list goes out as plain names, which fit in one message with room to spare."""
    groups = {name: [] for name, _ in SECTIONS}
    for wid in ids:
        title, tags = details.get(wid) or (f"Workshop item {wid}", set())
        section = next(name for name, match in SECTIONS if match(title, tags))
        name = clean(title)
        groups[section].append((name.lower(), name, wid))

    msgs = pack(build_embeds(groups, linked=True))
    if len(msgs) > 1:
        msgs = pack(build_embeds(groups, linked=False))
    msgs[-1][-1]["footer"] = {"text": "Updates automatically when the server's mods change"}
    return [{"embeds": m, "allowed_mentions": {"parse": []}} for m in msgs]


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


def sync(webhook, msgs, old_ids):
    """Edit existing messages in place; post extra ones or delete surplus. Returns new id list."""
    for mid in old_ids[len(msgs):]:
        requests.delete(f"{webhook}/messages/{mid}", timeout=20)
    ids = []
    for n, payload in enumerate(msgs):
        if n < len(old_ids):
            r = requests.patch(f"{webhook}/messages/{old_ids[n]}", json=payload, timeout=20)
            if r.status_code == 404:
                return None  # someone deleted a message: start over
            r.raise_for_status()
            ids.append(old_ids[n])
        else:
            r = requests.post(f"{webhook}?wait=true", json=payload, timeout=20)
            r.raise_for_status()
            ids.append(r.json()["id"])
        time.sleep(1)  # stay well under webhook rate limits
    return ids


def main():
    webhook = os.environ["DISCORD_MODLIST_WEBHOOK"].rstrip("/")
    exclude = {x.strip() for x in (os.environ.get("EXCLUDE_IDS") or "3859963029").split(",") if x.strip()}
    try:
        ids = [x for x in read_workshop_ids() if x not in exclude]
    except (paramiko.SSHException, OSError, EOFError) as e:
        # Server unreachable (restart, host hiccup): not worth a failure email, the next run retries.
        print(f"::warning::Server unreachable, skipping this run: {type(e).__name__}")
        return
    except Exception as e:  # don't print details: keep the ini out of public logs
        print(f"Could not read the server ini: {type(e).__name__}", file=sys.stderr)
        sys.exit(1)
    if not ids:
        print("WorkshopItems is empty, leaving the channel alone", file=sys.stderr)
        return

    details = steam_details(ids)
    msgs = build_messages(ids, details)
    digest = hashlib.sha256(json.dumps(msgs, sort_keys=True).encode()).hexdigest()
    state = load_state()
    print(f"{len(ids)} mods, {len(details)} found on Steam, {len(msgs)} message(s)")

    if digest == state.get("hash") and state.get("message_ids") and not os.environ.get("FORCE"):
        print("No change")
        return

    old = state.get("message_ids") or []
    new = sync(webhook, msgs, old)
    if new is None:
        for mid in old:
            requests.delete(f"{webhook}/messages/{mid}", timeout=20)
        new = sync(webhook, msgs, [])
    save_state({"message_ids": new, "hash": digest})
    print("Mod list updated")


if __name__ == "__main__":
    main()
