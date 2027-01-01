"""Run: python -m unittest discover radio/tests   (made-up players only: this repo is public)"""
import json
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import build_digest as bd
import post_episode as pe

START, END = bd.day_bounds(date(2026, 12, 20))
ALICE, BOB = "The Fox", "Newcomer 1"
PLAYERS = {"alice99": ALICE, "bobby99": BOB}


def at(clock):
    """Dec 21 UTC, so 01:00 is 8 PM on Dec 20 in New York."""
    return f"[21-12-26 {clock}.000]"


def cmd(clock, name, x, y, what="SomeMod.sync"):
    return f'{at(clock)} 7656 "{name}" {what} @ {x},{y},0.'


def perk(clock, name, x, y, rest):
    return f"{at(clock)} [7656][{name}][{x},{y},0]{rest}[Hours Survived: 5]."


def car(clock, name, action, x, y):
    return f"{at(clock)} [7656][IS{action}Vehicle][{name}][{x},{y},0][90bmwE30sedan4]."


def join(clock, name):
    return f'{at(clock)} event="fully-connected" message="" ip="1.2.3.4" steam-id="7656" role="user" username="{name}" x="".'


def logs(**kinds):
    base = {k: [] for k in ("connections", "user", "PerkLog", "cmd", "pvp", "ClientActionLog", "map", "admin")}
    return {**base, **kinds}


def build(**kinds):
    return bd.build(logs(**kinds), PLAYERS, START, END)


class Digest(unittest.TestCase):
    def test_day_is_six_to_six_in_new_york(self):
        self.assertEqual(END - START, 24 * 3600)
        self.assertEqual(bd.part_of_day(START), "morning")
        self.assertEqual(bd.part_of_day(END - 1), "before dawn")

    def test_visit_death_and_new_survivor(self):
        rows = [cmd(f"01:{m:02d}:00", "alice99", 11654, 6864) for m in range(0, 20)]
        out = build(cmd=rows, PerkLog=[perk("01:19:30", "alice99", 11654, 6864, "[Died]"),
                                       perk("01:20:00", "alice99", 6300, 5400, "[Created Player 1]")])
        self.assertEqual([e["what"] for e in out["events_in_order"]],
                         ["was in West Point", "died", "woke up as a new survivor"])
        self.assertEqual(out["events_in_order"][2]["where"], "Riverside")
        self.assertEqual(out["players"][ALICE]["deaths_today"], 1)

    def test_death_only_the_server_saw(self):
        gone = f"{at('01:19:30')} user alice99 died at (11654,6864,0) (non pvp)."
        both = f"{at('01:30:01')} user alice99 died at (11654,6864,0) (non pvp)."
        rows = [cmd(f"01:{m:02d}:00", "alice99", 11654, 6864) for m in range(0, 20)]
        out = build(cmd=rows, user=[gone, both], PerkLog=[perk("01:30:00", "alice99", 11654, 6864, "[Died]")])
        self.assertEqual(out["players"][ALICE]["deaths_today"], 2)
        self.assertEqual(out["players"][ALICE]["deaths_this_season"], 2)

    def test_everyday_life(self):
        rows = [cmd(f"01:{m:02d}:00", "alice99", 11654, 6864, "NewMusic.moodInterval") for m in range(50)]
        rows.append(cmd("01:50:00", "alice99", 11654, 6864, "CompanionDogs.feed"))
        read = [f"{at('01:10:00')} [7656][ISReadABook][alice99][11654,6864,0]."] * 2
        out = build(cmd=rows, ClientActionLog=read, PerkLog=[perk("01:00:00", "alice99", 1, 1, "[Login]").replace("d: 5", "d: 50")])
        me = out["players"][ALICE]
        self.assertEqual((me["listened_to_music"], me["hardly_any_fighting"]), ("a lot", True))
        self.assertEqual((me["everyday_things_they_did"], me["game_days_this_survivor_has_lasted"]), ({"read": 2}, 2))
        self.assertIn("fed a dog", [e["what"] for e in out["events_in_order"]])
        # Logging back in as a dead survivor doesn't bring them back.
        out = build(cmd=rows, user=[f"{at('01:20:00')} user alice99 died at (1,1,0) (non pvp)."],
                    PerkLog=[perk("01:30:00", "alice99", 1, 1, "[Login]").replace("d: 5", "d: 50")])
        self.assertNotIn("game_days_this_survivor_has_lasted", out["players"][ALICE])

    def test_only_nicknames_and_no_coordinates(self):
        out = json.dumps(build(
            cmd=[cmd("01:00:00", "alice99", 11654, 6864), cmd("01:05:00", "alice99", 11655, 6864),
                 cmd("01:05:00", "stranger", 11655, 6864)],
            PerkLog=[perk("01:06:00", "stranger", 11655, 6864, "[Died]"), perk("01:06:00", "alice99", 11655, 6864, "[Died]")]))
        for secret in ("alice", "bobby", "stranger", "11654", "11655", "7656"):
            self.assertNotIn(secret, out)

    def test_landmark_hidden_when_someone_sleeps_there(self):
        rows = [cmd(f"01:{m:02d}:00", "alice99", 7640, 11850) for m in range(0, 20)]
        off = f'{at("01:20:00")} 7656 "alice99" disconnected player (7640,11850,0).'
        self.assertIn("State Prison", json.dumps(build(cmd=rows)))
        self.assertNotIn("State Prison", json.dumps(build(cmd=rows, user=[off])))
        # Back ten minutes later: a crash, not a place to sleep.
        self.assertIn("State Prison", json.dumps(build(cmd=rows, user=[off], connections=[join("01:30:00", "alice99")])))

    def test_landmark_shown_to_someone_living_in_the_next_town(self):
        rows = [cmd(f"01:{m:02d}:00", "alice99", 7640, 11850) for m in range(0, 20)]
        off = f'{at("02:20:00")} 7656 "alice99" disconnected player (8100,11700,0).'
        self.assertIn("State Prison", json.dumps(build(cmd=rows, user=[off])))

    def test_how_someone_spent_the_day(self):
        rows = [cmd(f"0{h}:{m:02d}:00", "alice99", 11654, 6864, "SWMG.consumeRound") for h in (1, 2) for m in range(60)]
        rows += [cmd("02:59:30", "alice99", 11654, 6864, "KillCount.kills")] * 12
        me = build(cmd=rows)["players"][ALICE]
        self.assertEqual((me["time_played"], me["shots_fired_about"]), ("a few hours", 120))
        self.assertEqual((me["most_kills_where"], me["most_kills_when"]), (["West Point"], ["late evening"]))

    def test_shared_ride_with_a_passenger_put_back(self):
        out = build(ClientActionLog=[
            car("01:00:00", "alice99", "Enter", 10130, 12801), car("01:00:20", "bobby99", "Enter", 10131, 12801),
            car("01:05:00", "alice99", "Exit", 7640, 11850), car("01:05:00", "bobby99", "Exit", 10131, 12801)])
        rides = {e["who"]: e for e in out["events_in_order"]}
        self.assertEqual(rides[ALICE]["with"], [BOB])
        self.assertEqual(rides[ALICE]["to"], "the Kentucky State Prison")
        self.assertTrue(rides[BOB]["ended_up_back_where_they_started"])

    def test_picked_up_on_the_way(self):
        out = build(ClientActionLog=[
            car("01:00:00", "alice99", "Enter", 10130, 12801), car("01:04:00", "bobby99", "Enter", 9000, 12400),
            car("01:06:00", "alice99", "Exit", 7640, 11850), car("01:06:05", "bobby99", "Exit", 7641, 11850)])
        self.assertEqual([e["with"] for e in out["events_in_order"]], [[BOB], [ALICE]])

    def test_moving_the_car_is_not_a_ride(self):
        self.assertEqual(build(ClientActionLog=[car("01:00:00", "alice99", "Enter", 10130, 12801),
                                                car("01:04:00", "alice99", "Exit", 10150, 12801)])["events_in_order"], [])

    def test_killed_by_player(self):
        out = build(pvp=[f'{at("01:06:00")}[INFO] Kill: "bobby99" (11654,6864,0) killed "alice99" (11655,6864,0).'],
                    PerkLog=[perk("01:06:01", "alice99", 11655, 6864, "[Died]")])
        self.assertEqual(out["events_in_order"][0]["killed_by"], BOB)

    def test_kills_use_the_lower_counter(self):
        rows = [cmd("01:00:00", "alice99", 1, 1, "KillCount.kills")] * 30
        rows += [cmd("01:00:00", "alice99", 1, 1, "DailyChallengeSystem.reportWeaponKill")] * 24
        self.assertEqual(build(cmd=rows)["players"][ALICE]["zombies_killed_at_least_about"], 20)

    def test_admin_plays_like_everyone_but_teleports_stay_out(self):
        teleport = f"{at('01:00:00')} alice99 teleported to 10130,12801,0."
        friend = [cmd(f"01:{m:02d}:00", "bobby99", 10130, 12801) for m in range(20)]
        watching = [cmd(f"01:{m:02d}:00", "alice99", 10130, 12801) for m in range(20)]
        out = build(cmd=friend + watching, admin=[teleport])
        self.assertNotIn(ALICE, json.dumps(out))      # only watched, so not there at all
        fight = [cmd(f"01:10:{s:02d}", "alice99", 10130, 12801, c) for s in range(20)
                 for c in ("KillCount.kills", "DailyChallengeSystem.reportWeaponKill")]
        out = build(cmd=sorted(friend + watching + fight), admin=[teleport])
        self.assertEqual(out["players"][ALICE]["zombies_killed_at_least_about"], 20)
        self.assertIn("was in March Ridge", [e["what"] for e in out["events_in_order"] if e["who"] == ALICE])
        self.assertNotIn("teleport", json.dumps(out))

    def test_own_horde_and_given_xp_stay_out(self):
        rows = [cmd("01:01:00", "alice99", 1, 1, c) for c in ("KillCount.kills", "DailyChallengeSystem.reportWeaponKill")] * 5
        out = build(cmd=rows + [cmd("01:30:00", "alice99", 1, 1, "KillCount.kills")],
                    PerkLog=[perk("01:31:00", "alice99", 1, 1, "[Level Changed][Axe][9]")],
                    admin=[f"{at('01:00:00')}[IMPORTANT] alice99 created a horde of 11 zombies near 1,1.",
                           f"{at('01:30:30')} alice99 added 9000.0 Axe xp's to alice99."])
        self.assertEqual(out["players"], {})

    def test_quiet_day(self):
        self.assertEqual(build()["players"], {})


@mock.patch.dict(os.environ, {"DISCORD_BOT_TOKEN": "test"})
class Labels(unittest.TestCase):
    def test_first_run_then_newcomers(self):
        book = {"first": [False, "The Fox"], "players": {}}
        self.assertEqual(bd.label_players(["boss", "alice99", "bobby99"], book), {"alice99": "The Fox", "bobby99": "Newcomer 1"})
        self.assertNotIn("first", book)
        self.assertNotIn("alice99", json.dumps(book))
        pe.add_nicknames(book, {"Newcomer 1": "The Owl"})
        self.assertEqual(bd.label_players(["boss", "alice99", "bobby99", "carl99"], book),
                         {"alice99": "The Fox", "bobby99": "The Owl", "carl99": "Newcomer 1"})

    def test_changed_key_stops(self):
        with self.assertRaises(SystemExit):
            bd.label_players(["alice99"], {"players": {"0" * 16: "The Fox"}})

    def test_nickname_is_never_reused(self):
        with self.assertRaises(SystemExit):
            pe.add_nicknames({"players": {"a": "The Fox", "b": None}}, {"Newcomer 1": "The Fox"})


class Episode(unittest.TestCase):
    def test_checks(self):
        for bad in ("at 11:49 they left", "by 6 PM", "twenty then 45 minutes", "at 7640,11850", "see https://x.y",
                    "@everyone up", "Newcomer 2 came", "poor alice99", "ALICE99!"):
            self.assertTrue(pe.problems(bad, ["alice99"]), bad)
        self.assertEqual(pe.problems("The Cat: 13 deaths. Close to midnight. Mark my words, mark them.", ["Marky", "alice99"]), [])

    def test_saved_episodes_pass(self):
        for path in (Path(pe.HERE) / "episodes").glob("*.md"):
            text = path.read_text()
            title, body = pe.split_title(text)
            self.assertTrue(title, path.name)
            self.assertLessEqual(len(body), pe.MAX_CHARS)
            self.assertEqual(pe.problems(text, []), [], path.name)

    def run_main(self, **env):
        folder = Path(tempfile.mkdtemp())
        (folder / "episodes").mkdir()
        (folder / "players.json").write_text('{"season_start": "2026-12-19T00:00:00-05:00", "players": {"a": null}}')
        sent, self.announced = [], []
        with mock.patch.multiple(pe, HERE=folder, PLAYERS=folder / "players.json", POSTED=folder / "posted.json",
                                 CHARACTERS=folder / "CHARACTERS.md", fetch=lambda w: {"connections": [join("01:00:00", "alice99")]},
                                 send=lambda c, m, e: sent.append((m, e)) or "55",
                                 announce=lambda *what: self.announced.append(what)), \
                mock.patch.dict(os.environ, {"RADIO_CHANNEL_ID": "1", "EPISODE_DATE": "2026-12-27", **env}):
            for _ in range(2):
                pe.main()
                os.environ["NICKNAMES"] = ""
        return folder, sent

    def test_posts_once_then_edits(self):
        folder, sent = self.run_main(EPISODE_TEXT="# Episode 2: Rain\n\nHello.", NICKNAMES='{"Newcomer 1": "The Owl"}')
        self.assertEqual([m for m, _ in sent], [None, "55"])
        self.assertEqual(self.announced, [("📻 A new Pit Radio episode is out:", "1", "55")])
        self.assertIn("The Owl", (folder / "players.json").read_text())
        self.assertTrue((folder / "episodes" / "2026-12-27.md").exists())

    def test_real_name_is_refused_without_repeating_it(self):
        with self.assertRaises(SystemExit) as stop:
            self.run_main(EPISODE_TEXT="# Episode 2: Rain\n\nHello alice99.")
        self.assertNotIn("alice", str(stop.exception))


if __name__ == "__main__":
    unittest.main()
