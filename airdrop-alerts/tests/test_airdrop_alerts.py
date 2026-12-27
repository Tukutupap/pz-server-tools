import io
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import airdrop_alerts as a  # noqa: E402

P = "[22-12-26 {}.930] LOG  : Lua          f:99062 st:15,475,375,543> [AirdropMod] {}."
MARKED = P.format("19:15:08", "Pending Modo 2 airdrop zone marked at x=7601 y=11751 z=0")
LANDED = P.format("19:23:12", "Pending Modo 2 airdrop materialized at x=7601 y=11751 z=0 level=2")
LOOTED = P.format("19:30:00", "Airdrop 1-2 was completely looted; announcement sent")
CLEANED = P.format("19:53:12", "Cleanup executed for airdrop 1-2 reason=expired vehicle=true zombies=kept")
NODROP = P.format("19:20:00", "/nodrop requested by Someone")
T = a.line_time(MARKED)
OPEN = {"area": "Kentucky State Prison", "map": [7650, 11700], "pvp": True, "status": "marked", "since": T}
NAME1, NAME2 = "2026-12-22_16-03_DebugLog-server.txt", "2026-12-22_20-00_DebugLog-server.txt"


class FakeSFTP:
    def __init__(self, files):
        self.files = {k: v.encode() for k, v in files.items()}

    def listdir_attr(self, folder):
        names = {}
        for path, data in self.files.items():
            if path.startswith(folder + "/"):
                rest = path[len(folder) + 1:].split("/")
                names[rest[0]] = len(data) if len(rest) == 1 else 0
        return [types.SimpleNamespace(filename=n, st_size=s) for n, s in names.items()]

    def open(self, path, mode):
        f = io.BytesIO(self.files[path])
        wrapper = mock.MagicMock(wraps=f)
        wrapper.__enter__.return_value = wrapper
        wrapper.prefetch = lambda size: None
        return wrapper


class Follow(unittest.TestCase):
    def status(self, lines, drop=None, now=T):
        return [d["status"] for d in a.follow(lines, drop, now)]

    def test_time_is_utc(self):
        self.assertEqual(T, 1797966908)

    def test_life_of_a_drop(self):
        self.assertEqual(self.status([MARKED]), ["marked"])
        self.assertEqual(self.status([MARKED, LANDED]), ["landed"])
        self.assertEqual(self.status([LANDED], OPEN), ["landed"])
        self.assertEqual(self.status([LANDED, LOOTED, CLEANED], OPEN), ["looted"])
        self.assertEqual(self.status([LANDED, CLEANED], OPEN), ["gone"])
        self.assertEqual(self.status([NODROP], OPEN), ["gone"])

    def test_new_drop_closes_the_old_one(self):
        self.assertEqual(self.status([MARKED], OPEN), ["gone", "marked"])

    def test_direct_spawn(self):
        line = P.format("19:15:08", "Airdrop spawned at x=5 y=6 z=0 level=2 mode=2")
        self.assertEqual(self.status([line]), ["landed"])

    def test_clock_closes_silent_ends(self):
        self.assertEqual(self.status([], OPEN, T + a.WAIT_S - 60), ["marked"])
        self.assertEqual(self.status([], OPEN, T + a.WAIT_S + a.GRACE_S + 1), ["gone"])
        landed = dict(OPEN, status="landed")
        self.assertEqual(self.status([], landed, T + a.LIFETIME_S + a.GRACE_S + 1), ["gone"])

    def test_nothing(self):
        self.assertEqual(self.status([]), [])


class Reading(unittest.TestCase):
    def test_only_new_lines(self):
        first, both = f"noise\n{MARKED}\n", f"noise\n{MARKED}\n{LANDED}\nhalf a li"
        lines, name, offset = a.read_new(FakeSFTP({f"/L/{NAME1}": first}), "/L", {}, T)
        self.assertEqual((lines, name, offset), ([MARKED], NAME1, len(first)))
        lines, _, offset = a.read_new(FakeSFTP({f"/L/{NAME1}": both}), "/L", {"log": name, "offset": offset}, T)
        self.assertEqual((lines, offset), ([LANDED], len(both) - len("half a li")))

    def test_first_run_skips_old_drops(self):
        sftp = FakeSFTP({f"/L/{NAME1}": MARKED + "\n"})
        self.assertEqual(a.read_new(sftp, "/L", {}, T + 3600)[0], [])

    def test_restart_reads_the_rest_of_the_old_log(self):
        old = f"{MARKED}\n{LANDED}\n"
        sftp = FakeSFTP({f"/L/logs_2026-12-22_16-03/{NAME1}": old, f"/L/{NAME2}": LOOTED + "\n"})
        lines, name, _ = a.read_new(sftp, "/L", {"log": NAME1, "offset": len(MARKED) + 1}, T)
        self.assertEqual((lines, name), ([LANDED, LOOTED], NAME2))


class Publishing(unittest.TestCase):
    def test_post_edit_and_close(self):
        with mock.patch.object(a, "send", side_effect=lambda e, m=None: m or "77") as send, mock.patch("builtins.print"), \
                mock.patch.object(a, "announce") as announce:
            drop = a.publish(a.follow([MARKED], None, T), None)
            self.assertEqual(drop["message"], "77")
            self.assertEqual(a.publish(a.follow([], drop, T), drop), drop)
            self.assertEqual(send.call_count, 1)
            landed = a.publish(a.follow([LANDED], drop, T), drop)
            self.assertEqual(send.call_args.args[1], "77")
            self.assertIsNone(a.publish(a.follow([LOOTED], landed, T), landed))
            self.assertEqual(send.call_count, 3)
            announce.assert_called_once_with("📦 An airdrop is on its way. Details:", a.DEFAULT_CHANNEL, "77")

    def test_drop_that_is_already_over_is_not_posted(self):
        with mock.patch.object(a, "send") as send, mock.patch.object(a, "announce") as announce:
            self.assertIsNone(a.publish(a.follow([MARKED, NODROP], None, T), None))
            send.assert_not_called()
            announce.assert_not_called()

    def test_no_player_names(self):
        for d in a.follow([MARKED, NODROP], None, T):
            self.assertNotIn("Someone", str(a.build_embed(d)))

    def test_area_only(self):
        for lines in ([MARKED], [MARKED, LANDED], [MARKED, LANDED, LOOTED]):
            drop = a.follow(lines, None, T)[-1]
            text = str(drop) + str(a.build_embed(drop))
            self.assertIn("Kentucky State Prison", text)
            self.assertNotIn("7601", text)
            self.assertNotIn("11751", text)

    def test_crate_placed_elsewhere(self):
        drop = a.follow([P.format("19:15:08", "Airdrop spawned at x=8021 y=11589 z=0 level=2 mode=2")], None, T)[-1]
        text = str(a.build_embed(drop))
        self.assertIsNone(drop["area"])
        for hidden in ("8021", "11589", "PVP"):
            self.assertNotIn(hidden, text)


class Locations(unittest.TestCase):
    LIST = """# comment
[locations]
Some Mall | 5000,6000
# Old Spot | 1,2
Town Square | 8000,11500

[crate Military | 25]
pick 1: A ; B
"""

    def test_parse(self):
        self.assertEqual(a.parse_locations(self.LIST), [("Some Mall", 5000, 6000), ("Town Square", 8000, 11500)])

    def test_listed_spot(self):
        line = MARKED.replace("x=7601 y=11751", "x=5008 y=5991")
        drop = a.follow([line], None, T, a.parse_locations(self.LIST))[-1]
        self.assertEqual((drop["area"], drop["pvp"]), ("Some Mall", True))
        away = a.math.dist(drop["map"], (5000, 6000))
        self.assertTrue(149 <= away <= 221, away)
        text = str(drop) + str(a.build_embed(drop))
        for hidden in ("5000", "6000", "5008", "5991"):
            self.assertNotIn(hidden, text)

    def test_map_point_is_stable_and_needs_the_secret(self):
        with mock.patch.dict(os.environ, DISCORD_BOT_TOKEN="one"):
            one, again = a.map_point("Some Mall", 5000, 6000), a.map_point("Some Mall", 5000, 6000)
        with mock.patch.dict(os.environ, DISCORD_BOT_TOKEN="two"):
            two = a.map_point("Some Mall", 5000, 6000)
        self.assertEqual(one, again)
        self.assertNotEqual(one, two)

    def test_no_pvp_line_in_a_pve_town(self):
        self.assertFalse(a.describe(8003, 11502, a.parse_locations(self.LIST))["pvp"])

    def test_missing_file(self):
        sftp = mock.Mock()
        sftp.open.side_effect = FileNotFoundError
        self.assertEqual(a.read_locations(sftp), [])


if __name__ == "__main__":
    unittest.main()
