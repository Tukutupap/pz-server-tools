"""Run: python -m unittest discover announce/tests"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import announce as an  # noqa: E402


@mock.patch("builtins.print")
@mock.patch.dict(os.environ, {"DISCORD_BOT_TOKEN": "t", "GENERAL_CHANNEL_ID": "5"})
class Announce(unittest.TestCase):
    def test_links_to_the_post_and_pings_nobody(self, _):
        with mock.patch.object(an.requests, "post", return_value=mock.Mock(ok=True, status_code=200)) as post:
            self.assertTrue(an.announce("New:", "10", "20"))
        self.assertIn("/channels/5/messages", post.call_args.args[0])
        self.assertEqual(post.call_args.kwargs["json"], {
            "content": f"New: https://discord.com/channels/{an.GUILD}/10/20", "allowed_mentions": {"parse": []}})

    def test_failure_never_stops_the_job(self, _):
        with mock.patch.object(an.requests, "post", return_value=mock.Mock(ok=False, status_code=403)):
            self.assertFalse(an.announce("New:", "10", "20"))
        with mock.patch.object(an.requests, "post", side_effect=an.requests.ConnectionError):
            self.assertFalse(an.announce("New:", "10", "20"))

    def test_waits_when_told_to_slow_down(self, _):
        slow = mock.Mock(ok=False, status_code=429, json=lambda: {"retry_after": 0.1})
        with mock.patch.object(an.requests, "post", side_effect=[slow, mock.Mock(ok=True, status_code=200)]), \
                mock.patch.object(an.time, "sleep") as sleep:
            self.assertTrue(an.announce("New:", "10", "20"))
        sleep.assert_called_once()


if __name__ == "__main__":
    unittest.main()
