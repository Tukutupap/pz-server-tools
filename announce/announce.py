"""Tell #general about a new PitBot post, with a link to it.

The other jobs call this once, right after they post something new. Later edits of a post aren't announced.
It never raises: the post itself is already out, and a job that failed here could post it again.

Env: DISCORD_BOT_TOKEN - PitBot's token
     GENERAL_CHANNEL_ID - optional: channel that gets the line (default #general)
"""
import os
import time

import requests

GUILD = "439804674376466442"
DEFAULT_CHANNEL = "1018332790045028382"  # #general


def announce(text, channel, message):
    """Post `text` and a link to the message. True if it worked."""
    general = os.environ.get("GENERAL_CHANNEL_ID", "").strip() or DEFAULT_CHANNEL
    content = f"{text} https://discord.com/channels/{GUILD}/{channel}/{message}"
    try:
        for attempt in range(3):
            r = requests.post(f"https://discord.com/api/v10/channels/{general}/messages", timeout=20,
                              headers={"Authorization": f"Bot {os.environ['DISCORD_BOT_TOKEN'].strip()}",
                                       "User-Agent": "DiscordBot (https://github.com/Tukutupap/pz-server-tools, 1.0)"},
                              json={"content": content, "allowed_mentions": {"parse": []}})
            if r.status_code != 429 or attempt == 2:
                break
            time.sleep(min(float(r.json().get("retry_after", 5)) + 1, 30))
        problem = None if r.ok else f"HTTP {r.status_code}"
    except Exception as e:
        problem = type(e).__name__
    if problem:
        print(f"::warning::Not announced in #general: {problem}. PitBot needs View Channel and Send Messages there.")
        return False
    print("Announced in #general")
    return True
