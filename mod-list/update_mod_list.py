"""Keep a Discord mod list channel in sync with the server's WorkshopItems= line.

Reads pzserver.ini over SFTP (only the WorkshopItems= line is used; nothing else is
logged or stored), looks up each Workshop item's title on Steam, and edits the
webhook's messages so the channel always shows the current list with Steam links.

Env (GitHub secrets/vars):
  SFTP_HOST, SFTP_PORT, SFTP_USER, SFTP_PASSWORD - IndifferentBroccoli SFTP login (same as the status card)
  DISCORD_MODLIST_WEBHOOK - webhook URL of the #mod-list channel
  INI_PATH      - default /server-data/Server/pzserver.ini
  EXCLUDE_IDS   - comma list of Workshop IDs to leave out (default: our own unlisted mods, which Steam returns no title for)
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
# ThePitStatus, ThePitAirdrops, HGOExpansionFixes, DCSFixedRotatingVendors: unlisted, so they would show as "Workshop item <id>"
DEFAULT_EXCLUDE_IDS = "3859963029,3861245152,3861270881,3861458349"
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


FIELD_MAX = 1024  # Discord embed field value limit
BLANK = "\u200b"  # zero-width name, so extra fields read as a continuation


def chunks(lines, limit):
    out, cur = [], ""
    for line in lines:
        if cur and len(cur) + 1 + len(line) > limit:
            out.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        out.append(cur)
    return out


def embed_size(embed):
    return (len(embed["title"]) + len(embed["description"])
            + sum(len(f["name"]) + len(f["value"]) for f in embed.get("fields", [])))


def section_embeds(name, lines):
    """One box per section. A section too long for one description (4096) spills into
    untitled fields of the same embed; only one too big for a whole message gets split."""
    title = f"{name} ({len(lines)})"
    desc, *rest = chunks(lines, MAX_DESC)
    embed = {"title": title, "description": desc, "color": COLOR}
    fields = [{"name": BLANK, "value": v} for v in chunks("\n".join(rest).split("\n"), FIELD_MAX)] if rest else []
    embed["fields"] = fields
    if embed_size(embed) <= MSG_LIMIT - 100 and len(fields) <= 25:
        if not fields:
            del embed["fields"]
        return [embed]
    parts = chunks(lines, MAX_DESC)  # fallback: split into numbered boxes
    return [{"title": title + (f" · {n}" if n > 1 else ""), "description": d, "color": COLOR}
            for n, d in enumerate(parts, 1)]


def build_messages(ids, details):
    groups = {name: [] for name, _ in SECTIONS}
    for wid in ids:
        title, tags = details.get(wid) or (f"Workshop item {wid}", set())
        section = next(name for name, match in SECTIONS if match(title, tags))
        name = clean(title)
        groups[section].append((name.lower(), f"• [{name}]({LINK}{wid})"))

    embeds = [{
        "title": f"🧩 The Pit · Mod List ({len(ids)} mods)",
        "description": ("Every Workshop mod running on the server. Click a name to open it on Steam.\n"
                        "No need to subscribe: the game downloads them when you join.\n"
                        "Sections come from the mods' Steam tags, so a few may sit in an odd spot."),
        "color": COLOR,
    }]
    for name, _ in SECTIONS:
        lines = [line for _, line in sorted(groups[name])]
        if not lines:
            continue
        embeds.extend(section_embeds(name, lines))

    # Pack embeds into messages: max 10 embeds and 6000 characters per message.
    msgs, cur, size = [], [], 0
    for e in embeds:
        n = embed_size(e)
        if cur and (size + n > MSG_LIMIT or len(cur) == 10):
            msgs.append(cur)
            cur, size = [], 0
        cur.append(e)
        size += n
    if cur:
        msgs.append(cur)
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
    exclude = {x.strip() for x in (os.environ.get("EXCLUDE_IDS") or DEFAULT_EXCLUDE_IDS).split(",") if x.strip()}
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
