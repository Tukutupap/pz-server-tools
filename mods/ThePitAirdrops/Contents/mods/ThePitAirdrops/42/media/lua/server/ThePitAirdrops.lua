-- The Pit Airdrops: lets the server owner choose where airdrops land and what is in the crate.
-- Server-side add-on for "Airdrop Mod" (AirdropMod, Workshop 3738819163). It changes none of that mod's files.
--
-- Everything is read from a text file that exists only on the server, so players can't look it up in this mod:
--   <server data dir>/mod_storage/thepitairdrops/airdrops.txt
-- See airdrops.example.txt in the repo for the format. The file is read again for every drop, so edits need no
-- restart. If the file is missing or a section is empty, the airdrop mod keeps its own locations or loot.

if isClient() then return end

ThePitAirdrops = ThePitAirdrops or {}

local FILE_NAME = "airdrops.txt"
local MAX_QUANTITY = 50
local storage = getModStorage and getModStorage() or nil

local function log(message)
    print("[ThePitAirdrops] " .. tostring(message))
end

local function trim(s)
    return (tostring(s or ""):gsub("^%s+", ""):gsub("%s+$", ""))
end

-- Splits on a single plain character and trims every part.
local function split(s, separator)
    local parts = {}
    local from = 1
    while true do
        local at = string.find(s, separator, from, true)
        if not at then break end
        table.insert(parts, trim(string.sub(s, from, at - 1)))
        from = at + 1
    end
    table.insert(parts, trim(string.sub(s, from)))
    return parts
end

-- "Base.Axe + Base.NailsBox x3" -> { {item="Base.Axe", quantity=1}, {item="Base.NailsBox", quantity=3} }
local function parseBundle(text)
    local bundle = {}
    for _, part in ipairs(split(text, "+")) do
        local item, quantity = string.match(part, "^(%S+)%s+x(%d+)$")
        item = item or part
        if not string.match(item, "^[%w_]+%.[%w_%-]+$") then return nil end
        quantity = math.max(1, math.min(MAX_QUANTITY, tonumber(quantity) or 1))
        table.insert(bundle, { item = item, quantity = quantity })
    end
    return bundle
end

local function parseBundles(text)
    local bundles = {}
    for _, part in ipairs(split(text, ";")) do
        if part ~= "" then
            local bundle = parseBundle(part)
            if not bundle then return nil end
            table.insert(bundles, bundle)
        end
    end
    if #bundles == 0 then return nil end
    return bundles
end

local function parseLocation(line)
    local fields = split(line, "|")
    local x, y = string.match(fields[2] or "", "^(%d+)%s*,%s*(%d+)$")
    if fields[1] == "" or not x then return nil end
    return { name = fields[1], x = tonumber(x), y = tonumber(y), z = 0 }
end

local function parseRule(line)
    local keyword, amount, rest = string.match(line, "^(%a+)%s*(%d*)%s*:%s*(.+)$")
    if not keyword then return nil end
    keyword = string.lower(keyword)
    amount = tonumber(amount)
    local bundles = parseBundles(rest)
    if not bundles then return nil end
    if keyword == "give" then return { kind = "give", bundles = bundles } end
    if keyword == "pick" then return { kind = "pick", count = amount or 1, bundles = bundles } end
    if keyword == "chance" and amount then return { kind = "chance", percent = amount, bundles = bundles } end
    return nil
end

function ThePitAirdrops.parse(lines)
    local config = { locations = {}, crates = {}, errors = {} }
    local section, crate = nil, nil
    for number, raw in ipairs(lines) do
        local line = trim(raw)
        if line ~= "" and string.sub(line, 1, 1) ~= "#" then
            local ok = true
            local header = string.match(line, "^%[(.+)%]$")
            if header then
                local fields = split(header, "|")
                local crateName = string.match(fields[1], "^[Cc]rate%s+(.+)$")
                section, crate = nil, nil
                if string.lower(fields[1]) == "locations" then
                    section = "locations"
                elseif crateName then
                    section = "crate"
                    crate = { name = crateName, weight = tonumber(fields[2]) or 1, rules = {} }
                    table.insert(config.crates, crate)
                else
                    ok = false
                end
            elseif section == "locations" then
                local location = parseLocation(line)
                if location then table.insert(config.locations, location) else ok = false end
            elseif section == "crate" then
                local rule = parseRule(line)
                if rule then table.insert(crate.rules, rule) else ok = false end
            else
                ok = false
            end
            if not ok then table.insert(config.errors, "line " .. tostring(number) .. " ignored") end
        end
    end
    return config
end

local function readLines()
    if not storage then return nil end
    local reader = storage:reader(FILE_NAME)
    if not reader then return nil end
    local lines = {}
    local line = reader:readLine()
    while line do
        table.insert(lines, line)
        line = reader:readLine()
    end
    reader:close()
    return lines
end

function ThePitAirdrops.load()
    local ok, lines = pcall(readLines)
    if not ok then
        log("WARNING: could not read " .. FILE_NAME .. ": " .. tostring(lines))
        return nil
    end
    if not lines then return nil end
    local config = ThePitAirdrops.parse(lines)
    -- Never print the line itself: server logs may be shared and the file holds the exact spots.
    for _, message in ipairs(config.errors) do log("WARNING: " .. FILE_NAME .. " " .. message) end
    return config
end

-- Adds a bundle only if every item in it exists, so nobody gets magazines without the gun.
local function addBundle(container, bundle)
    for _, entry in ipairs(bundle) do
        if not getScriptManager():FindItem(entry.item) then
            log("WARNING: unknown item " .. entry.item .. ", skipped the items listed with it")
            return 0
        end
    end
    local added = 0
    for _, entry in ipairs(bundle) do
        for _ = 1, entry.quantity do
            if container:AddItem(entry.item) then added = added + 1 end
        end
    end
    return added
end

local function applyRule(container, rule)
    local pool = {}
    for _, bundle in ipairs(rule.bundles) do table.insert(pool, bundle) end
    local count = #pool
    if rule.kind == "pick" then count = math.min(rule.count, #pool) end
    if rule.kind == "chance" then count = ZombRand(100) < rule.percent and 1 or 0 end

    local added = 0
    for _ = 1, count do
        local index = rule.kind == "give" and 1 or ZombRand(#pool) + 1
        added = added + addBundle(container, table.remove(pool, index))
    end
    return added
end

local function rollCrate(crates)
    local total = 0
    for _, crate in ipairs(crates) do total = total + crate.weight end
    if total <= 0 then return nil end
    local roll = ZombRand(total)
    for _, crate in ipairs(crates) do
        roll = roll - crate.weight
        if roll < 0 then return crate end
    end
    return nil
end

function ThePitAirdrops.fill(container)
    local config = ThePitAirdrops.load()
    local crate = config and rollCrate(config.crates)
    if not crate then return 0 end
    local added = 0
    for _, rule in ipairs(crate.rules) do added = added + applyRule(container, rule) end
    if added > 0 then
        container:setDirty(true)
        log("Filled a " .. crate.name .. " crate with " .. tostring(added) .. " items")
    end
    return added
end

-- The airdrop mod's replies to admin commands are written in Portuguese in its server code, outside its
-- translation files. Each piece is swapped for English; text that isn't listed here is left alone.
local ENGLISH = {
    { "Ja existe um airdrop ativo no servidor.", "There is already an active airdrop on the server." },
    { "AirdropMod esta desativado nas SandboxVars.", "AirdropMod is turned off in the sandbox settings." },
    { "Zona global marcada; o airdrop vai spawnar quando um player chegar a 60 tiles.",
        "The area is marked for everyone. The crate lands when a player comes within 60 tiles." },
    { "Marcador global enviado.", "The marker was sent to everyone." },
    { "Marcador privado aproximado enviado.", "An approximate marker was sent to one player." },
    { "Airdrop forcado criado", "Airdrop created" },
    { "Airdrop nivel ", "Airdrop level " },
    { " criado com sucesso.", " created." },
    { " criado. ", " created. " },
    { "Airdrop created com sucesso.", "Airdrop created." },
    { "Nao foi possivel criar o airdrop agora. Veja o log do servidor.",
        "Could not create the airdrop right now. Check the server log." },
    { "Coordenadas invalidas para o airdrop.", "Invalid coordinates for the airdrop." },
    { "A categoria de loot selecionada nao existe mais.", "The selected loot category no longer exists." },
    { "Nao e possivel pousar o airdrop neste tile: ", "The airdrop can't land on this tile: " },
    { "Nao foi possivel criar o airdrop neste tile.", "Could not create the airdrop on this tile." },
    { "Airdrop criado exatamente no tile selecionado.", "Airdrop created on the selected tile." },
    { "Nao existe airdrop ativo para remover.", "There is no active airdrop to remove." },
    { "Airdrop ativo removido.", "Active airdrop removed." },
    { "Sem permissao para usar /drop.", "You don't have permission to use /drop." },
    { "Sem permissao para usar /nodrop.", "You don't have permission to use /nodrop." },
    { "Sem permissao para spawnar um airdrop neste local.", "You don't have permission to spawn an airdrop here." },
}

function ThePitAirdrops.toEnglish(message)
    for _, pair in ipairs(ENGLISH) do
        local from, to = string.find(message, pair[1], 1, true)
        if from then message = string.sub(message, 1, from - 1) .. pair[2] .. string.sub(message, to + 1) end
    end
    return message
end

-- The airdrop mod builds these replies in local functions, so the only place to catch them is the send itself.
-- Every other command, from any mod, passes through untouched.
local function translateReplies()
    local send = sendServerCommand
    sendServerCommand = function(...)
        local _, module, command, args = ...
        if command == "CommandFeedback" and module == Airdrop.Config.Module
            and type(args) == "table" and type(args.message) == "string" then
            args.message = ThePitAirdrops.toEnglish(args.message)
        end
        return send(...)
    end
end

local function install()
    if ThePitAirdrops.installed then return end
    if not (Airdrop and Airdrop.Config and Airdrop_ServerSpawner and Airdrop_ServerLoot
        and Airdrop_ServerSpawner.chooseFixedDropPoint and Airdrop_ServerLoot.generate) then
        log("Airdrop Mod not found or changed; doing nothing")
        return
    end
    ThePitAirdrops.installed = true

    local choosePoint = Airdrop_ServerSpawner.chooseFixedDropPoint
    Airdrop_ServerSpawner.chooseFixedDropPoint = function(excludedIndex)
        local config = ThePitAirdrops.load()
        if config and #config.locations > 0 then Airdrop.Config.FixedDropPoints = config.locations end
        return choosePoint(excludedIndex)
    end

    local generate = Airdrop_ServerLoot.generate
    Airdrop_ServerLoot.generate = function(container, customCategoryId)
        -- A category the admin picked in game always wins.
        if container and not customCategoryId then
            local ok, added = pcall(ThePitAirdrops.fill, container)
            if ok and added > 0 then return added end
            if not ok then
                log("WARNING: custom loot failed, using the airdrop mod's own: " .. tostring(added))
                container:clear()
            end
        end
        return generate(container, customCategoryId)
    end

    translateReplies()

    local config = ThePitAirdrops.load()
    log("Ready: " .. tostring(config and #config.locations or 0) .. " locations, "
        .. tostring(config and #config.crates or 0) .. " crate types")
end

-- Runs before OnServerStarted, which is the first moment the airdrop mod can start a drop.
Events.OnInitGlobalModData.Add(install)
