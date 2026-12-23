"""Runs DCSFixedRotatingVendors against a stand-in for the game and the vendor mod. Needs: pip install lupa pytest"""
from pathlib import Path

import pytest
from lupa import LuaRuntime

LUA = Path(__file__).parents[1] / "DCSFixedRotatingVendors/Contents/mods/DCSFixedRotatingVendors/42/media/lua"
SERVER = (LUA / "server/DCSFixedRotatingVendors_Server.lua").read_text()
CLIENT = (LUA / "client/DCSFixedRotatingVendors_Client.lua").read_text()

GAME = """
require = function() end
printed = {}
print = function(s) table.insert(printed, s) end
isServer = function() return false end
isClient = function() return true end
getText = function(k) return k end
getTexture = function(p) return p end
getSpecificPlayer = function(n) return "player" .. n end
Events = { OnFillWorldObjectContextMenu = { Add = function(f) fill = f end } }
"""

CLIENT_MOD = """
admin = true
DCS_UI_Debug = { hasAdminAccess = function() return admin end }
DCS_StaticTraderPlacement = { start = function(p) started = p end }
DCS_Sync = { State = { dcsSettings = { vendorLocationMode = "rotate" } } }
DCS_SettingsPanel_Window = { inlineCombos = {} }
function DCS_SettingsPanel_Window:addInlineCombo(panel, key, labelKey, tip, order, labels, field, y)
    self.inlineCombos[key] = { labels = labels, field = field }
    return y + 1
end
function DCS_SettingsPanel_Window:setControlTooltip(panel, control, text) control.tip = text end
function menu(test)
    local options = {}
    fill(0, { addOption = function(_, name, target, fn)
        local o = { name = name, click = function() fn(target) end }
        table.insert(options, o)
        return o
    end }, {}, test)
    return options
end
"""


@pytest.fixture
def client():
    lua = LuaRuntime()
    lua.execute(GAME)
    lua.execute(CLIENT_MOD)
    lua.execute(CLIENT)
    return lua


def test_reset_keeps_fixed_vendors():
    lua = LuaRuntime()
    lua.execute(GAME)
    lua.execute("""
        vendors = { 1, 2 }
        DCS_Objects = {
            clearStaticTraders = function() vendors = {} end,
            getStaticTraderData = function() return vendors end,
        }
    """)
    lua.execute(SERVER)
    assert lua.eval("DCS_Objects.clearStaticTraders()") == 0
    assert lua.eval("#vendors") == 2
    assert "kept 2" in lua.eval("printed[#printed]")


def test_server_reports_a_missing_or_changed_vendor_mod():
    lua = LuaRuntime()
    lua.execute(GAME)
    lua.execute(SERVER)
    assert "ERROR" in lua.eval("printed[1]")


def test_admin_can_add_a_fixed_vendor_while_rotating(client):
    options = client.eval("menu()")
    assert len(options) == 1
    options[1].click()
    assert client.globals().started == "player0"


@pytest.mark.parametrize("change", [
    "admin = false",
    "DCS_Sync.State.dcsSettings.vendorLocationMode = 'static'",
    "DCS_Sync.State.dcsSettings = nil",
])
def test_no_extra_option_otherwise(client, change):
    client.execute(change)
    assert len(client.eval("menu()")) == 0


def test_only_the_vendor_mode_is_relabelled(client):
    client.execute("""
        w = DCS_SettingsPanel_Window
        y = w:addInlineCombo({}, "vendorLocationMode", "l", "t", {}, { rotate = "old" }, "_field", 5)
        w:addInlineCombo({}, "currencyMode", "l", "t", {}, { tokens = "old" }, "_field", 5)
        for _, combo in pairs(w.inlineCombos) do w:setControlTooltip({}, combo, "old tip") end
    """)
    combos = client.eval("w.inlineCombos")
    assert client.eval("y") == 6
    assert combos.vendorLocationMode.labels.rotate == "IGUI_DCSFixedRotatingVendors_Rotate"
    assert combos.vendorLocationMode.field == "_field"
    assert combos.vendorLocationMode.tip == "IGUI_DCSFixedRotatingVendors_Tooltip"
    assert combos.currencyMode.labels.tokens == "old"
    assert combos.currencyMode.tip == "old tip"
