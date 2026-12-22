import datetime
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import welcome as w  # noqa: E402

NOW = datetime.datetime(2026, 12, 23, 0, 0, tzinfo=datetime.timezone.utc)


def msg(id, type=7, bot=False, hours_ago=1, reply_to=None):
    m = {"id": str(id), "type": type, "author": {"id": f"9{id}", "bot": bot},
         "timestamp": (NOW - datetime.timedelta(hours=hours_ago)).isoformat()}
    if reply_to:
        m["message_reference"] = {"message_id": str(reply_to)}
    return m


class JoinsTest(unittest.TestCase):
    def ids(self, *messages):
        return [m["id"] for m in w.joins_to_welcome(list(messages), NOW)]

    def test_new_joins_oldest_first(self):
        self.assertEqual(self.ids(msg(12), msg(9)), ["9", "12"])

    def test_skips_bots_chat_and_old_joins(self):
        self.assertEqual(self.ids(msg(1, bot=True), msg(2, type=0), msg(3, hours_ago=25)), [])

    def test_welcomed_once(self):
        self.assertEqual(self.ids(msg(2, type=19, bot=True, reply_to=1), msg(1)), [])

    def test_a_members_wave_does_not_count(self):
        self.assertEqual(self.ids(msg(2, type=19, reply_to=1), msg(1)), ["1"])


class MainTest(unittest.TestCase):
    def run_main(self, messages):
        with mock.patch.object(w, "call", side_effect=lambda method, *a, **k: messages if method == "GET" else {}) as call:
            w.main()
        return [c.kwargs["json"] for c in call.call_args_list if c.args[0] == "POST"]

    def test_replies_and_pings_only_the_new_member(self):
        join = {**msg(5), "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat()}
        [body] = self.run_main([join])
        self.assertEqual(body["message_reference"], {"message_id": "5"})
        self.assertEqual(body["allowed_mentions"], {"users": ["95"], "replied_user": True})
        self.assertIn("<@95>", body["content"])

    def test_limits_a_raid(self):
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self.assertEqual(len(self.run_main([{**msg(i), "timestamp": now} for i in range(1, 40)])), w.MAX_PER_RUN)


if __name__ == "__main__":
    unittest.main()
