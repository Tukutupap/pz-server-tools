-- The Pit Status: writes a tiny JSON file with the game clock, player count and whether staff are online.
-- Server-side only. Never sends anything to chat.
-- Output: <server data dir>/Lua/thepit_status.json  (on IndifferentBroccoli: /server-data/Lua/)

if isClient() then return end

local FILE_NAME = "thepit_status.json"
local INTERVAL_MS = 60 * 1000  -- write once per real minute
local lastWrite = 0

local function q(s)
    s = tostring(s or "")
    s = s:gsub("\\", "\\\\"):gsub('"', '\\"')
    return '"' .. s .. '"'
end

local function safe(fn, default)
    local ok, v = pcall(fn)
    if ok and v ~= nil then return v end
    return default
end

-- Staff = anyone whose access level / role is above a normal player.
-- 42.x moved from access levels to roles, so try both.
local STAFF = { admin = true, moderator = true, overseer = true, gm = true, observer = true }

local function isStaff(p)
    local lvl = safe(function() return p:getAccessLevel() end, nil)
    if type(lvl) == "string" and STAFF[string.lower(lvl)] then return true end
    local role = safe(function()
        local r = p:getRole()
        return r and r:getName()
    end, nil)
    if type(role) == "string" and STAFF[string.lower(role)] then return true end
    return false
end

local function countStaff()
    local list = getOnlinePlayers()
    if not list then return 0 end
    local n = 0
    for i = 0, list:size() - 1 do
        local p = list:get(i)
        if p and safe(function() return isStaff(p) end, false) then n = n + 1 end
    end
    return n
end

local function writeStatus()
    local gt = getGameTime()
    if not gt then return end

    local year   = safe(function() return gt:getYear() end, 0)
    local month  = safe(function() return gt:getMonth() + 1 end, 0)  -- 0-based in game
    local day    = safe(function() return gt:getDay() + 1 end, 0)    -- 0-based in game
    local hour   = safe(function() return gt:getHour() end, 0)
    local minute = safe(function() return gt:getMinutes() end, 0)
    local daysSurvived = safe(function() return math.floor(gt:getWorldAgeHours() / 24) + 1 end, 0)

    local players = safe(function()
        local list = getOnlinePlayers()
        return list and list:size() or 0
    end, 0)
    local admins = safe(countStaff, 0)
    local maxPlayers = safe(function() return getServerOptions():getMaxPlayers() end, 0)

    local raining = safe(function() return RainManager.isRaining() end, false)
    local temp = safe(function() return getClimateManager():getTemperature() end, nil)
    local season = safe(function() return getClimateManager():getSeasonName() end, "")

    local parts = {
        '"year":' .. year,
        '"month":' .. month,
        '"day":' .. day,
        '"hour":' .. hour,
        '"minute":' .. minute,
        '"daysSurvived":' .. daysSurvived,
        '"players":' .. players,
        '"maxPlayers":' .. maxPlayers,
        '"adminsOnline":' .. admins,
        '"raining":' .. tostring(raining == true),
        '"season":' .. q(season),
        '"writtenAtMs":' .. tostring(safe(function() return getTimestampMs() end, 0)),
    }
    if type(temp) == "number" then
        table.insert(parts, '"tempC":' .. string.format("%.1f", temp))
    end

    local writer = getFileWriter(FILE_NAME, true, false)  -- create, overwrite
    if not writer then return end
    writer:write("{" .. table.concat(parts, ",") .. "}\n")
    writer:close()
end

-- OnTick keeps running even when the world is paused (no players online),
-- so the file stays fresh and "online" is detected correctly.
local function onTick()
    local now = getTimestampMs()
    if now - lastWrite < INTERVAL_MS then return end
    lastWrite = now
    local ok, err = pcall(writeStatus)
    if not ok then print("[ThePitStatus] write failed: " .. tostring(err)) end
end

Events.OnServerStarted.Add(function() pcall(writeStatus) end)
Events.OnTick.Add(onTick)
