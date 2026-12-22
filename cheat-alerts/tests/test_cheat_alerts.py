"""Run: python -m unittest discover cheat-alerts/tests   (made-up players only: this repo is public)"""
import io
import os
import stat
import sys
import types
import unittest
from collections import defaultdict

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import cheat_alerts as ca

SID_A, SID_B = "76561190000000001", "76561190000000002"


def join(clock, name, sid, ip="10.0.0.1", role="user"):
    return (f'[20-12-26 {clock}.000] event="fully-connected" message="" guid="1" ip="{ip}" '
            f'steam-id="{sid}" role="{role}" username="{name}" connection-type="UDPRakNet".')


def cmd(clock, name, x, y):
    return f'[20-12-26 {clock}.000] {SID_A} "{name}" SomeMod.sync @ {x},{y},0.'


def perk(clock, name, rest):
    return f"[20-12-26 {clock}.000] [{SID_A}][{name}][100,100,0]{rest}[Hours Survived: 5]."


def run(history=(), **logs):
    lines = defaultdict(list, logs)
    lines["connections"] = list(logs.get("connections", []))
    alerts, admin = ca.detect(lines, ca.parse_connections(list(history) or lines["connections"]))
    return {k: [t for _, t in v] for k, v in alerts.items() if v}, [t for _, t in admin]


class Detect(unittest.TestCase):
    def test_anticheat_is_grouped(self):
        line = ('[20-12-26 10:00:0{}.000] Anti-cheat="XPUpdate" is triggered for connection="Ann" '
                'server-option="AntiCheatXP" reason="perk Axe xp growth is too high: xp=9.0 max-xp=1.0" '
                'counter=1/2 action="Log" ping=40.')
        found, _ = run(user=[line.format(1), line.format(2)])
        self.assertEqual(list(found), ["anti-cheat"])
        self.assertIn("**Ann** set off the **XPUpdate** check 2 times (action: log)", found["anti-cheat"][0])

    def test_pvp_only_counts_inside_pve_towns(self):
        hit = ('[20-12-26 10:00:00.000][INFO] Combat: wielder="Ann" coords="({0},0)" hit target="Bob" '
               'coords="({0},0)" weapon="Axe" damage=1.000000.')
        self.assertEqual(run(pvp=[hit.format("100,100")])[0], {})
        found, _ = run(pvp=[hit.format("8000,11500"),
                            '[20-12-26 10:00:01.000][IMPORTANT] Kill: "Ann" (8000,11500,0) killed "Bob" (8000,11501,0).'])
        self.assertEqual(found["pve attacks"],
                         ["⚔️ **Ann** hit **Bob** once and killed **Bob** in the **Rosewood** PvE town (Axe)"])

    def test_zombie_hits_are_ignored(self):
        self.assertEqual(run(pvp=['[20-12-26 10:00:00.000][INFO] Combat: wielder="Ann" coords="(8000,11500,0)" hit '
                                  'target="Ann" coords="(8000,11500,0)" weapon="zombie" damage=-1.000000.'])[0], {})

    def test_fast_travel(self):
        self.assertIn("fast travel", run(cmd=[cmd("10:00:00", "Ann", 0, 0), cmd("10:00:05", "Ann", 5000, 0)])[0])
        # a car, a long quiet gap, and a respawn are all fine
        self.assertEqual(run(cmd=[cmd("10:00:00", "Ann", 0, 0), cmd("10:00:10", "Ann", 400, 0)])[0], {})
        self.assertEqual(run(cmd=[cmd("10:00:00", "Ann", 0, 0), cmd("10:05:00", "Ann", 5000, 0)])[0], {})
        self.assertEqual(run(cmd=[cmd("10:00:00", "Ann", 0, 0), cmd("10:00:20", "Ann", 5000, 0)],
                             PerkLog=[perk("10:00:10", "Ann", "[Created Player 1]")])[0], {})

    def test_staff_are_exempt_from_movement_checks(self):
        found, _ = run(cmd=[cmd("10:00:00", "Ann", 0, 0), cmd("10:00:05", "Ann", 5000, 0)],
                       admin=["[20-12-26 09:00:00.000] Boss granted admin access level on Ann."])
        self.assertEqual(found, {})

    def test_skill_burst(self):
        ups = [perk(f"10:00:{i:02d}", "Ann", f"[Level Changed][Axe][{i}]") for i in range(1, 9)]
        self.assertIn("skill bursts", run(PerkLog=ups)[0])
        slow = [perk(f"1{i}:00:00", "Ann", f"[Level Changed][Axe][{i}]") for i in range(1, 9)]
        self.assertEqual(run(PerkLog=slow)[0], {})

    def test_shared_account_only_on_first_join(self):
        old, new = join("08:00:00", "Ann", SID_A), join("09:00:00", "Bob", SID_A)
        self.assertEqual(run([old, new], connections=[new])[0]["shared accounts"],
                         ["👥 New player **Bob** uses the same Steam account as **Ann**"])
        again = join("10:00:00", "Bob", SID_A)
        self.assertEqual(run([old, new, again], connections=[again])[0], {})
        ip = join("09:00:00", "Cat", SID_B)
        text = run([old, ip], connections=[ip])[0]["shared accounts"][0]
        self.assertIn("same internet connection as **Ann**", text)
        self.assertNotIn("10.0.0.1", text)

    def test_griefing_in_towns(self):
        fire = "[20-12-26 10:00:00.000] Ann threw Base.Molotov at 8048,11576,0."
        self.assertIn("fires", run(map=[fire])[0])
        self.assertEqual(run(map=[fire.replace("8048", "48")])[0], {})
        broke = f'[20-12-26 10:00:00.000] {SID_A} "Ann" removed IsoThumpable (wall_1) at 10,20,0.'
        self.assertIn("demolition", run(map=[broke] * ca.DEMOLITION_MIN)[0])
        self.assertEqual(run(map=[broke] * (ca.DEMOLITION_MIN - 1))[0], {})

    def test_admin_actions(self):
        stamp = "[20-12-26 10:00:00.000] "
        found, admin = run(admin=[stamp + "Boss added item Base.Axe in Boss's inventory.",
                                  stamp + "Boss added item Base.Axe in Ann's inventory.",
                                  stamp + "Boss teleported to 1,2,0.",
                                  stamp + "Boss granted admin access level on Ann.",
                                  stamp + "Boss created user Ann with password hunter2.",
                                  stamp + "Boss changed option RCONPassword=hunter2.",
                                  stamp + "admin closed server."])
        text = "\n".join(admin)
        self.assertEqual(found, {})
        self.assertIn("**Boss** spawned items 2 times: Base.Axe, Base.Axe for Ann", text)
        self.assertIn("granted admin access level on Ann", text)
        self.assertNotIn("hunter2", text)
        self.assertNotIn("closed server", text)

    def test_message_fits_discord(self):
        rows = [(1, "x" * 1000)] * 100
        embeds = ca.build_embeds({"a": rows}, rows)
        self.assertLessEqual(sum(len(e["title"]) + len(e["description"]) for e in embeds), 6000)


class FakeSFTP:
    def __init__(self, files):
        self.files = files  # path -> bytes

    def listdir_attr(self, folder):
        out = {}
        for path, data in self.files.items():
            if path.startswith(folder + "/"):
                name, _, rest = path[len(folder) + 1:].partition("/")
                out[name] = types.SimpleNamespace(filename=name, st_size=len(data),
                                                  st_mode=stat.S_IFDIR if rest else stat.S_IFREG)
        return list(out.values())

    def open(self, path, mode):
        return io.BytesIO(self.files[path])


class Collect(unittest.TestCase):
    NAME = "2026-12-20_10-00_admin.txt"
    A = b"[20-12-26 10:00:00.000] one.\n"
    B = b"[20-12-26 10:01:00.000] two.\n"

    def test_reads_only_new_whole_lines_and_follows_moved_files(self):
        now = ca.line_time(self.A.decode()) + 60
        sftp = FakeSFTP({f"/L/{self.NAME}": self.A + self.B[:10]})
        lines, state, _ = ca.collect(sftp, "/L", {}, now)
        self.assertEqual(lines["admin"], [self.A.decode().strip()])
        # the server restarted: same file, now in a dated folder, with the rest of the line
        sftp = FakeSFTP({f"/L/logs_2026-12-20_10-00/{self.NAME}": self.A + self.B})
        lines, state, _ = ca.collect(sftp, "/L", state, now)
        self.assertEqual(lines["admin"], [self.B.decode().strip()])
        self.assertFalse(any(ca.collect(sftp, "/L", state, now)[0].values()))

    def test_first_run_skips_old_lines(self):
        sftp = FakeSFTP({f"/L/{self.NAME}": self.A})
        lines, state, _ = ca.collect(sftp, "/L", {}, ca.line_time(self.A.decode()) + 86400)
        self.assertEqual(lines["admin"], [])
        self.assertEqual(state["offsets"][self.NAME], len(self.A))

    def test_stops_at_the_first_fully_read_folder(self):
        names = [f"2026-12-{d}_10-00_admin.txt" for d in (18, 19, 20)]
        files = {f"/L/logs_{n[:16]}/{n}": self.A for n in names}
        sftp = FakeSFTP({**files, "/L/2026-12-21_10-00_connections.txt": b"x\n"})
        # 18 was never read, but 19 was: only the newer 20 is new
        lines, state, joins = ca.collect(sftp, "/L", {"offsets": {names[1]: len(self.A)}}, 0)
        self.assertEqual(len(lines["admin"]), 1)
        self.assertNotIn(names[0], state["offsets"])
        self.assertEqual(joins(everything=True), ["x"])


if __name__ == "__main__":
    unittest.main()
