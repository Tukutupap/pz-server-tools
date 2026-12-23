-- In Rotate Locations mode, Dynamic Challenges deletes every fixed ("static")
-- vendor at each rotation reset, and nothing else calls clearStaticTraders.
-- Keep them instead. Admins still remove them one by one from the right-click menu.

require "DCS_ObjectManager"

if not (DCS_Objects and DCS_Objects.clearStaticTraders and DCS_Objects.getStaticTraderData) then
    print("[DCSFixedRotatingVendors] ERROR: Dynamic Challenges has changed or is missing; fixed vendors are NOT protected")
    return
end

function DCS_Objects.clearStaticTraders()
    print("[DCSFixedRotatingVendors] rotation reset: kept " .. #DCS_Objects.getStaticTraderData() .. " fixed vendor(s)")
    return 0
end

print("[DCSFixedRotatingVendors] active: fixed vendors stay through rotation resets")
