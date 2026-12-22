-- Moodle Framework starts every moodle at 0.5, which HGO-Expansion counts as
-- "high" level 2. Plain Moodles then draws level bars with no icon behind them.
-- Reset the moodle once per character, unless it is really on screen.

local function resetPhantomHigh()
    -- One shot: OnCreatePlayer arms it again. Running on the first tick means
    -- HGO has already set its thresholds, so 0 is neutral and not "bad".
    Events.OnTick.Remove(resetPhantomHigh)
    if not (MF and MF.getMoodle) then return end
    for playerNum = 0, getNumActivePlayers() - 1 do
        local moodle = MF.getMoodle("moodleHGO", playerNum)
        if moodle and not moodle.disable and not moodle.addedToUIManager and moodle:getLevel() ~= 0 then
            moodle:setValue(0)
        end
    end
end

Events.OnCreatePlayer.Add(function()
    Events.OnTick.Remove(resetPhantomHigh)
    Events.OnTick.Add(resetPhantomHigh)
end)
