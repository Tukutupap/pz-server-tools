"""Reply to Discord's own "X joined" messages in #welcome with our welcome message, as PitBot.

Keeps no state: a join counts as done once a bot has replied to it, so a missed or failed run is made up for
by the next one.

This repo and its Actions logs are public, so member names and ids are never printed.

Env (GitHub secrets/vars):
  DISCORD_BOT_TOKEN  - PitBot's token (same as the other jobs)
  WELCOME_CHANNEL_ID - optional: the channel where Discord announces joins (default #welcome)
"""
import datetime
import os
import sys

import requests

API = "https://discord.com/api/v10"
DEFAULT_CHANNEL = "439804674376466444"  # #welcome
USER_JOIN = 7           # Discord's message type for "X joined"
LOOKBACK_H = 24         # older joins are left alone
MAX_PER_RUN = 10        # after a raid, the rest wait for the next run

# <#id> shows as a link to that channel. {user} is the new member.
MESSAGE = (
    "Welcome to **The Pit**, {user}! 🧟\n"
    "Modded B42.23, PVP with 4 PvE towns.\n\n"
    "📌 Start with <#1045440055616999485> for the rules and how to join\n"
    "📡 Check <#1584320755628249108> to see if the server is up\n"
    "💬 Say hi in <#1018332790045028382>"
)


def joins_to_welcome(messages, now):
    """Recent joins by people that no bot has replied to yet, oldest first."""
    answered = {(m.get("message_reference") or {}).get("message_id") for m in messages if m["author"].get("bot")}
    oldest = now - datetime.timedelta(hours=LOOKBACK_H)
    return [m for m in sorted(messages, key=lambda m: int(m["id"]))
            if m["type"] == USER_JOIN and not m["author"].get("bot") and m["id"] not in answered
            and datetime.datetime.fromisoformat(m["timestamp"]) >= oldest]


def build_reply(join):
    user = join["author"]["id"]
    return {"content": MESSAGE.format(user=f"<@{user}>"),
            "message_reference": {"message_id": join["id"]},
            "allowed_mentions": {"users": [user], "replied_user": True}}


def call(method, channel, **kwargs):
    token = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
    if not token:
        sys.exit("::error::Secret DISCORD_BOT_TOKEN is not set")
    try:
        r = requests.request(method, f"{API}/channels/{channel}/messages", timeout=20, headers={
            "Authorization": f"Bot {token}",
            "User-Agent": "DiscordBot (https://github.com/Tukutupap/pz-server-tools, 1.0)"}, **kwargs)
    except requests.RequestException as e:
        sys.exit(f"Discord request failed: {type(e).__name__}")
    if r.status_code == 403:
        sys.exit("::error::PitBot needs View Channel, Send Messages and Read Message History in the welcome channel")
    if not r.ok:
        sys.exit(f"Discord request failed: HTTP {r.status_code}")
    return r.json()


def main():
    channel = os.environ.get("WELCOME_CHANNEL_ID", "").strip() or DEFAULT_CHANNEL
    messages = call("GET", channel, params={"limit": 100})
    joins = joins_to_welcome(messages, datetime.datetime.now(datetime.timezone.utc))
    for join in joins[:MAX_PER_RUN]:
        call("POST", channel, json=build_reply(join))
    print(f"New members welcomed: {min(len(joins), MAX_PER_RUN)}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # a traceback could print member data in the public run log
        sys.exit(f"::error::Unexpected {type(e).__name__}")
