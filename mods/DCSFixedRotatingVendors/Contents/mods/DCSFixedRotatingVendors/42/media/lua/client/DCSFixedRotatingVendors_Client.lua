-- Dynamic Challenges only offers "Add Static Vendor" in Static Locations mode.
-- Offer it in Rotate Locations mode too, and say in the admin menu what each mode does now.

if isServer() and not isClient() then return end

require "DCS_UI_StaticTraderPlacement"
require "DCS_UI_Debug"

local function onFillWorldObjectContextMenu(playerNum, context, worldObjects, test)
    if test then return end
    if not (DCS_StaticTraderPlacement and DCS_StaticTraderPlacement.start) then return end
    if not (DCS_UI_Debug and DCS_UI_Debug.hasAdminAccess and DCS_UI_Debug.hasAdminAccess()) then return end

    -- In Static Locations mode the original option is already there.
    local settings = DCS_Sync and DCS_Sync.State and DCS_Sync.State.dcsSettings
    if not settings or settings.vendorLocationMode == "static" then return end

    -- The server checks admin rights again when the vendor is placed.
    local option = context:addOption(getText("IGUI_DCS_Context_AddStaticVendor"), getSpecificPlayer(playerNum),
        DCS_StaticTraderPlacement.start)
    option.iconTexture = getTexture("media/textures/dcs_vendor_add_icon.png")
end

Events.OnFillWorldObjectContextMenu.Add(onFillWorldObjectContextMenu)

local MODE_LABELS = {
    rotate = "IGUI_DCSFixedRotatingVendors_Rotate",
    static = "IGUI_DCSFixedRotatingVendors_Static",
}

local window = DCS_SettingsPanel_Window
if window and window.addInlineCombo and window.setControlTooltip then
    local addInlineCombo = window.addInlineCombo
    function window:addInlineCombo(panel, key, labelKey, tooltipKey, order, labels, ...)
        if key == "vendorLocationMode" then labels = MODE_LABELS end
        return addInlineCombo(self, panel, key, labelKey, tooltipKey, order, labels, ...)
    end

    local setControlTooltip = window.setControlTooltip
    function window:setControlTooltip(panel, control, text)
        if control and control == self.inlineCombos.vendorLocationMode then
            text = getText("IGUI_DCSFixedRotatingVendors_Tooltip")
        end
        return setControlTooltip(self, panel, control, text)
    end
end
