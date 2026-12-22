"""Runs ThePitAirdrops.lua against a stand-in for the game and the airdrop mod. Needs: pip install lupa pytest"""
from pathlib import Path

import pytest
from lupa import LuaRuntime

MOD = Path(__file__).parents[1] / "ThePitAirdrops/Contents/mods/ThePitAirdrops/42/media/lua/server/ThePitAirdrops.lua"
EXAMPLE = Path(__file__).parents[1] / "airdrops.example.txt"

GAME = """
isClient = function() return false end
hooks = {}
Events = { OnInitGlobalModData = { Add = function(f) table.insert(hooks, f) end } }
ZombRand = function(n) return math.random(0, n - 1) end
getScriptManager = function() return { FindItem = function(_, id) return not id:find("Missing") and {} or nil end } end
file = nil
getModStorage = function() return { reader = function()
    if not file then return nil end
    local next_line = (file .. "\\n"):gmatch("(.-)\\r?\\n")
    return { readLine = function() return next_line() end, close = function() end }
end } end
newContainer = function()
    local c = { items = {} }
    function c:AddItem(id) table.insert(self.items, id); return {} end
    function c:clear() self.items = {} end
    function c:setDirty() end
    return c
end
sent = {}
sendServerCommand = function(...) table.insert(sent, { n = select("#", ...), ... }) end
Airdrop = { Config = { Module = "AirdropMod", FixedDropPoints = { { x = 1, y = 1, z = 0 } } } }
Airdrop_ServerSpawner = { chooseFixedDropPoint = function() return Airdrop.Config.FixedDropPoints[1], 1 end }
Airdrop_ServerLoot = { generate = function(c, category) c:AddItem(category or "default"); return 1 end }
"""


@pytest.fixture
def lua():
    runtime = LuaRuntime()
    runtime.execute(GAME)
    runtime.execute(MOD.read_text())
    runtime.execute("for _, f in ipairs(hooks) do f() end")
    return runtime


def crate(lua, text, category=None):
    lua.globals().file = text
    container = lua.eval("newContainer()")
    lua.globals().Airdrop_ServerLoot.generate(container, category)
    return list(container["items"].values())


def test_keeps_the_mods_own_behaviour_without_a_file(lua):
    assert crate(lua, None) == ["default"]
    assert lua.globals().Airdrop_ServerSpawner.chooseFixedDropPoint(None)[0].x == 1


def test_locations_come_from_the_file_without_a_restart(lua):
    choose = lua.globals().Airdrop_ServerSpawner.chooseFixedDropPoint
    lua.globals().file = "[locations]\nA | 10,20"
    point = choose(None)[0]
    assert (point.x, point.y, point.z) == (10, 20, 0)
    lua.globals().file = "[locations]\r\nB | 30, 40\r\n"
    assert choose(None)[0].x == 30


def test_rules(lua):
    items = crate(lua, "[crate A | 5]\ngive: B.X x2 + B.Y ; B.Z\npick 2: B.1 ; B.2 ; B.3\nchance 0: B.No\nchance 100: B.Yes")
    assert items[:4] == ["B.X", "B.X", "B.Y", "B.Z"]
    assert len(set(items[4:6])) == 2 and set(items[4:6]) <= {"B.1", "B.2", "B.3"}
    assert items[6:] == ["B.Yes"]


def test_admin_category_wins(lua):
    assert crate(lua, "[crate A | 1]\ngive: B.X", "custom-1") == ["custom-1"]


def test_unknown_item_skips_its_bundle_only(lua):
    assert crate(lua, "[crate A | 1]\ngive: B.Mag + B.Missing ; B.Ok") == ["B.Ok"]


def test_falls_back_when_nothing_could_be_added(lua):
    assert crate(lua, "[crate A | 1]\ngive: B.Missing") == ["default"]
    assert crate(lua, "nonsense\n[crate A | 0]\ngive: B.X\nbroken: B.X") == ["default"]


def test_weights(lua):
    text = "[crate A | 90]\ngive: B.A\n[crate C | 10]\ngive: B.C"
    rolls = [crate(lua, text)[0] for _ in range(1000)]
    assert 830 < rolls.count("B.A") < 960


def test_example_file_is_valid(lua):
    lines = lua.table_from(EXAMPLE.read_text().splitlines())
    config = lua.globals().ThePitAirdrops.parse(lines)
    assert len(config.errors) == 0 and len(config.locations) == 2 and len(config.crates) == 2


@pytest.mark.parametrize("portuguese, english", [
    ("Airdrop forcado criado. Zona global marcada; o airdrop vai spawnar quando um player chegar a 60 tiles.",
     "Airdrop created. The area is marked for everyone. The crate lands when a player comes within 60 tiles."),
    ("Airdrop forcado criado com sucesso.", "Airdrop created."),
    ("Airdrop nivel 3 criado. Marcador global enviado.", "Airdrop level 3 created. The marker was sent to everyone."),
    ("Airdrop nivel 3 criado com sucesso.", "Airdrop level 3 created."),
    ("Nao e possivel pousar o airdrop neste tile: tree", "The airdrop can't land on this tile: tree"),
    ("Some new message", "Some new message"),
])
def test_admin_replies_are_in_english(lua, portuguese, english):
    lua.globals().text = portuguese
    lua.execute('sendServerCommand("player", "AirdropMod", "CommandFeedback", { message = text })')
    assert lua.eval("sent[1][4].message") == english


def test_other_commands_pass_through_untouched(lua):
    lua.execute('sendServerCommand("Other", "CommandFeedback", { message = "Airdrop ativo removido." })')
    lua.execute('sendServerCommand("player", "Other", "CommandFeedback", { message = "Airdrop ativo removido." })')
    lua.execute('sendServerCommand("AirdropMod", "StopPrivateMarker", nil)')
    assert lua.eval("sent[1][3].message") == lua.eval("sent[2][4].message") == "Airdrop ativo removido."
    assert [lua.eval(f"sent[{i}].n") for i in (1, 2, 3)] == [3, 4, 3]
