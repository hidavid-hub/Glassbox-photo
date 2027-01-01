--[[----------------------------------------------------------------------------
ImportRejects.lua — GlassBox Photo Bridge for Adobe Lightroom Classic (v9.30.13)
Reads primarily ~/.GlassBoxPhoto/catalog_actions.json (schema v2, provider == "lightroom")
with automatic fallback to legacy ~/.DupFinderPro/catalog_actions.json and lightroom_rejects.json (v1).

Applies (configurable via confirmation dialog):
  - picks   -> pickStatus = 1 (Flagged / Pick) + optional color label
  - rejects -> pickStatus = -1 (Rejected) + "GlassBox Photo — Rejects" collection + optional color label
  - ratings -> rating = 1..5 (1★–5★ star ratings)
  - labels  -> colorNameForLabel (Keep Existing / red / yellow / green / blue / purple)
  - groups  -> Collection Set "GlassBox Photo — Review Sets" with sub-collections
  - tags    -> Hierarchical keywords under parent "GlassBox Photo"
------------------------------------------------------------------------------]]

local LrApplication = import "LrApplication"
local LrBinding = import "LrBinding"
local LrDialogs = import "LrDialogs"
local LrFileUtils = import "LrFileUtils"
local LrFunctionContext = import "LrFunctionContext"
local LrPathUtils = import "LrPathUtils"
local LrTasks = import "LrTasks"
local LrView = import "LrView"

--- Minimal, dependency-free JSON decoder (Lua 5.1+ compatible).
local function decodeJson(str)
    if type(str) ~= "string" or str == "" then
        return nil
    end
    local pos = 1
    local len = #str

    local function skipWs()
        while pos <= len do
            local b = str:byte(pos)
            if b == 32 or b == 9 or b == 10 or b == 13 then
                pos = pos + 1
            else
                break
            end
        end
    end

    local parseValue

    local function parseString()
        pos = pos + 1 -- skip opening quote
        local out = {}
        while pos <= len do
            local ch = str:sub(pos, pos)
            if ch == "\"" then
                pos = pos + 1
                return table.concat(out)
            elseif ch == "\\" and pos < len then
                local nxt = str:sub(pos + 1, pos + 1)
                if nxt == "\"" or nxt == "\\" or nxt == "/" then
                    out[#out + 1] = nxt
                    pos = pos + 2
                elseif nxt == "n" then
                    out[#out + 1] = "\n"
                    pos = pos + 2
                elseif nxt == "r" then
                    out[#out + 1] = "\r"
                    pos = pos + 2
                elseif nxt == "t" then
                    out[#out + 1] = "\t"
                    pos = pos + 2
                elseif nxt == "b" then
                    out[#out + 1] = "\b"
                    pos = pos + 2
                elseif nxt == "f" then
                    out[#out + 1] = "\f"
                    pos = pos + 2
                elseif nxt == "u" and pos + 5 <= len then
                    local hex = str:sub(pos + 2, pos + 5)
                    local code = tonumber(hex, 16)
                    if code then
                        if code < 0x80 then
                            out[#out + 1] = string.char(code)
                        elseif code < 0x800 then
                            out[#out + 1] = string.char(
                                0xC0 + math.floor(code / 0x40),
                                0x80 + (code % 0x40)
                            )
                        else
                            out[#out + 1] = string.char(
                                0xE0 + math.floor(code / 0x1000),
                                0x80 + (math.floor(code / 0x40) % 0x40),
                                0x80 + (code % 0x40)
                            )
                        end
                        pos = pos + 6
                    else
                        out[#out + 1] = ch
                        pos = pos + 1
                    end
                else
                    out[#out + 1] = nxt
                    pos = pos + 2
                end
            else
                out[#out + 1] = ch
                pos = pos + 1
            end
        end
        return table.concat(out)
    end

    local function parseNumber()
        local startPos = pos
        while pos <= len do
            local ch = str:sub(pos, pos)
            if ch:match("[0-9eE%.%+%-]") then
                pos = pos + 1
            else
                break
            end
        end
        return tonumber(str:sub(startPos, pos - 1))
    end

    local function parseArray()
        pos = pos + 1 -- skip '['
        local arr = {}
        skipWs()
        if str:sub(pos, pos) == "]" then
            pos = pos + 1
            return arr
        end
        while pos <= len do
            skipWs()
            arr[#arr + 1] = parseValue()
            skipWs()
            local ch = str:sub(pos, pos)
            if ch == "," then
                pos = pos + 1
            elseif ch == "]" then
                pos = pos + 1
                break
            else
                break
            end
        end
        return arr
    end

    local function parseObject()
        pos = pos + 1 -- skip '{'
        local obj = {}
        skipWs()
        if str:sub(pos, pos) == "}" then
            pos = pos + 1
            return obj
        end
        while pos <= len do
            skipWs()
            if str:sub(pos, pos) ~= "\"" then
                break
            end
            local key = parseString()
            skipWs()
            if str:sub(pos, pos) == ":" then
                pos = pos + 1
            end
            skipWs()
            obj[key] = parseValue()
            skipWs()
            local ch = str:sub(pos, pos)
            if ch == "," then
                pos = pos + 1
            elseif ch == "}" then
                pos = pos + 1
                break
            else
                break
            end
        end
        return obj
    end

    parseValue = function()
        skipWs()
        if pos > len then
            return nil
        end
        local ch = str:sub(pos, pos)
        if ch == "\"" then
            return parseString()
        elseif ch == "{" then
            return parseObject()
        elseif ch == "[" then
            return parseArray()
        elseif ch == "t" and str:sub(pos, pos + 3) == "true" then
            pos = pos + 4
            return true
        elseif ch == "f" and str:sub(pos, pos + 4) == "false" then
            pos = pos + 5
            return false
        elseif ch == "n" and str:sub(pos, pos + 3) == "null" then
            pos = pos + 4
            return nil
        else
            return parseNumber()
        end
    end

    local ok, result = pcall(parseValue)
    if ok then
        return result
    end
    return nil
end

--- Finds a photo in the active catalog, trying both backslash and slash forms.
local function findPhoto(catalog, filePath, cache)
    if type(filePath) ~= "string" or filePath == "" then
        return nil
    end
    if cache[filePath] ~= nil then
        return cache[filePath] or nil
    end
    local photo = catalog:findPhotoByPath(filePath)
    if not photo then
        local altPath = filePath:gsub("\\", "/")
        if altPath ~= filePath then
            photo = catalog:findPhotoByPath(altPath)
        end
    end
    cache[filePath] = photo or false
    return photo
end

local function collectUniquePhotos(catalog, pathList, cache)
    local photos = {}
    local seenIds = {}
    if type(pathList) ~= "table" then
        return photos
    end
    for _, filePath in ipairs(pathList) do
        local photo = findPhoto(catalog, filePath, cache)
        if photo then
            local localId = photo.localIdentifier
            if not seenIds[localId] then
                seenIds[localId] = true
                photos[#photos + 1] = photo
            end
        end
    end
    return photos
end

LrTasks.startAsyncTask(function()
    local homeDir = LrPathUtils.getStandardFilePath("home")
    local primaryAppDir = LrPathUtils.child(homeDir, ".GlassBoxPhoto")
    local legacyAppDir = LrPathUtils.child(homeDir, ".DupFinderPro")
    local appDir = primaryAppDir
    if not LrFileUtils.exists(LrPathUtils.child(primaryAppDir, "catalog_actions.json"))
        and not LrFileUtils.exists(LrPathUtils.child(primaryAppDir, "lightroom_rejects.json"))
        and (LrFileUtils.exists(LrPathUtils.child(legacyAppDir, "catalog_actions.json"))
            or LrFileUtils.exists(LrPathUtils.child(legacyAppDir, "lightroom_rejects.json"))) then
        appDir = legacyAppDir
    end
    local actionsFile = LrPathUtils.child(appDir, "catalog_actions.json")
    local rejectsFile = LrPathUtils.child(appDir, "lightroom_rejects.json")

    local useV2 = false
    local payload = nil

    if LrFileUtils.exists(actionsFile) then
        local rawActions = LrFileUtils.readFile(actionsFile)
        local parsed = decodeJson(rawActions)
        if type(parsed) == "table" and parsed.provider == "lightroom" then
            payload = parsed
            useV2 = true
        end
    end

    if not useV2 then
        if not LrFileUtils.exists(rejectsFile) then
            LrDialogs.message(
                "GlassBox Photo Bridge",
                "No GlassBox Photo actions or reject list found at:\n"
                    .. actionsFile .. "\n" .. rejectsFile
                    .. "\n\nExport actions or rejects from GlassBox Photo first.",
                "info"
            )
            return
        end
        local rawRejects = LrFileUtils.readFile(rejectsFile)
        local parsed = decodeJson(rawRejects)
        if type(parsed) ~= "table" or type(parsed.paths) ~= "table" or #parsed.paths == 0 then
            LrDialogs.message(
                "GlassBox Photo Bridge",
                "No photo paths were found in:\n" .. rejectsFile,
                "info"
            )
            return
        end
        payload = {
            picks = {},
            rejects = parsed.paths,
            ratings = {},
            labels = {},
            groups = {},
            tags = {},
        }
    end

    local catalog = LrApplication.activeCatalog()
    local photoCache = {}

    local pickPhotos = collectUniquePhotos(catalog, payload.picks, photoCache)
    local rejectPhotos = collectUniquePhotos(catalog, payload.rejects, photoCache)

    local pickIdSet = {}
    for _, photo in ipairs(pickPhotos) do
        pickIdSet[photo.localIdentifier] = true
    end
    local rejectIdSet = {}
    for _, photo in ipairs(rejectPhotos) do
        rejectIdSet[photo.localIdentifier] = true
    end

    local resolvedRatings = { {}, {}, {}, {}, {} }
    local totalRatedPhotos = 0
    if type(payload.ratings) == "table" then
        for star = 1, 5 do
            local starPaths = payload.ratings[tostring(star)] or payload.ratings[star]
            local starPhotos = collectUniquePhotos(catalog, starPaths, photoCache)
            resolvedRatings[star] = starPhotos
            totalRatedPhotos = totalRatedPhotos + #starPhotos
        end
    end

    local colorNames = { "red", "yellow", "green", "blue", "purple" }
    local labelsTbl = type(payload.labels) == "table" and payload.labels or {}
    local allColorPhotos = {}
    for _, colorName in ipairs(colorNames) do
        allColorPhotos[colorName] = collectUniquePhotos(catalog, labelsTbl[colorName], photoCache)
    end
    local greenPhotos = allColorPhotos.green
    local redPhotos = allColorPhotos.red

    local explicitColorBuckets = {
        red = {},
        yellow = allColorPhotos.yellow,
        green = {},
        blue = allColorPhotos.blue,
        purple = allColorPhotos.purple,
    }
    for _, photo in ipairs(greenPhotos) do
        if not pickIdSet[photo.localIdentifier] then
            explicitColorBuckets.green[#explicitColorBuckets.green + 1] = photo
        end
    end
    for _, photo in ipairs(redPhotos) do
        if not rejectIdSet[photo.localIdentifier] then
            explicitColorBuckets.red[#explicitColorBuckets.red + 1] = photo
        end
    end

    local extraColorPhotosCount = 0
    for _, colorName in ipairs(colorNames) do
        extraColorPhotosCount = extraColorPhotosCount + #explicitColorBuckets[colorName]
    end

    local resolvedGroups = {}
    if type(payload.groups) == "table" then
        for idx, grp in ipairs(payload.groups) do
            if type(grp) == "table" then
                local grpPaths = {}
                if type(grp.leader) == "string" and grp.leader ~= "" then
                    grpPaths[#grpPaths + 1] = grp.leader
                end
                if type(grp.members) == "table" then
                    for _, mp in ipairs(grp.members) do
                        grpPaths[#grpPaths + 1] = mp
                    end
                end
                local grpPhotos = collectUniquePhotos(catalog, grpPaths, photoCache)
                if #grpPhotos > 0 then
                    local lbl = (type(grp.label) == "string" and grp.label ~= "")
                        and grp.label
                        or string.format("Set %d", idx)
                    resolvedGroups[#resolvedGroups + 1] = {
                        label = lbl,
                        photos = grpPhotos,
                    }
                end
            end
        end
    end

    local resolvedTags = {}
    if type(payload.tags) == "table" then
        for _, item in ipairs(payload.tags) do
            if type(item) == "table" and type(item.tag) == "string" and item.tag ~= "" then
                local tPhotos = collectUniquePhotos(catalog, item.paths, photoCache)
                if #tPhotos > 0 then
                    resolvedTags[#resolvedTags + 1] = {
                        tag = item.tag,
                        photos = tPhotos,
                    }
                end
            end
        end
    end

    if #pickPhotos == 0 and #rejectPhotos == 0 and totalRatedPhotos == 0
        and extraColorPhotosCount == 0 and #greenPhotos == 0 and #redPhotos == 0
        and #resolvedGroups == 0 and #resolvedTags == 0 then
        LrDialogs.message(
            "GlassBox Photo Bridge",
            "None of the exported paths matched photos in the currently open Lightroom catalog.",
            "info"
        )
        return
    end

    local rejectCollectionName = "GlassBox Photo — Rejects"
    local reviewSetName = "GlassBox Photo — Review Sets"
    local parentKeywordName = "GlassBox Photo"

    local opts = {
        confirmed = false,
        applyPicks = (#pickPhotos > 0),
        applyRejects = (#rejectPhotos > 0),
        applyRatings = (totalRatedPhotos > 0),
        applyColorLabels = (extraColorPhotosCount > 0),
        applyGroups = (#resolvedGroups > 0),
        applyTags = (#resolvedTags > 0),
        pickLabel = (#greenPhotos > 0) and "green" or "keep",
        rejectLabel = (#redPhotos > 0) and "red" or "keep",
    }

    local labelItems = {
        { title = "Keep Existing", value = "keep" },
        { title = "Green", value = "green" },
        { title = "Red", value = "red" },
        { title = "Yellow", value = "yellow" },
        { title = "Blue", value = "blue" },
        { title = "Purple", value = "purple" },
    }

    LrFunctionContext.callWithContext("DupFinderProImportConfirm", function(context)
        local props = LrBinding.makePropertyTable(context)
        props.applyPicks = opts.applyPicks
        props.applyRejects = opts.applyRejects
        props.applyRatings = opts.applyRatings
        props.applyColorLabels = opts.applyColorLabels
        props.applyGroups = opts.applyGroups
        props.applyTags = opts.applyTags
        props.pickLabel = opts.pickLabel
        props.rejectLabel = opts.rejectLabel

        local f = LrView.osFactory()
        local bind = LrView.bind

        local summaryParts = {
            string.format("%d Picks", #pickPhotos),
            string.format("%d Rejects", #rejectPhotos),
        }
        if totalRatedPhotos > 0 then
            summaryParts[#summaryParts + 1] = string.format("%d Ratings", totalRatedPhotos)
        end
        if extraColorPhotosCount > 0 then
            summaryParts[#summaryParts + 1] = string.format("%d Color Labels", extraColorPhotosCount)
        end
        summaryParts[#summaryParts + 1] = string.format("%d Review Sets", #resolvedGroups)
        summaryParts[#summaryParts + 1] = string.format("%d Tags", #resolvedTags)
        local summaryText = "Loaded: " .. table.concat(summaryParts, ", ")

        local contents = f:column {
            bind_to_object = props,
            spacing = f:control_spacing(),
            f:static_text {
                title = summaryText,
                font = "<system/bold>",
            },
            f:separator { fill_horizontal = 1 },
            f:checkbox {
                title = string.format("Apply Picks (%d)", #pickPhotos),
                value = bind "applyPicks",
                enabled = (#pickPhotos > 0),
            },
            f:checkbox {
                title = string.format("Apply Rejects (%d)", #rejectPhotos),
                value = bind "applyRejects",
                enabled = (#rejectPhotos > 0),
            },
            f:checkbox {
                title = string.format("Apply Star Ratings 1-5★ (%d)", totalRatedPhotos),
                value = bind "applyRatings",
                enabled = (totalRatedPhotos > 0),
            },
            f:checkbox {
                title = string.format("Apply Color Labels (%d)", extraColorPhotosCount),
                value = bind "applyColorLabels",
                enabled = (extraColorPhotosCount > 0),
            },
            f:checkbox {
                title = string.format("Create Review Collection Set (%d)", #resolvedGroups),
                value = bind "applyGroups",
                enabled = (#resolvedGroups > 0),
            },
            f:checkbox {
                title = string.format("Apply AI Keywords (%d)", #resolvedTags),
                value = bind "applyTags",
                enabled = (#resolvedTags > 0),
            },
            f:separator { fill_horizontal = 1 },
            f:row {
                spacing = f:label_spacing(),
                f:static_text {
                    title = "Pick Color Label:",
                    width = 130,
                },
                f:popup_menu {
                    value = bind "pickLabel",
                    items = labelItems,
                    width = 150,
                },
            },
            f:row {
                spacing = f:label_spacing(),
                f:static_text {
                    title = "Reject Color Label:",
                    width = 130,
                },
                f:popup_menu {
                    value = bind "rejectLabel",
                    items = labelItems,
                    width = 150,
                },
            },
        }

        local result = LrDialogs.presentModalDialog {
            title = "GlassBox Photo Bridge — Confirm Import",
            contents = contents,
            actionVerb = "Apply",
            cancelVerb = "Cancel",
        }

        if result == "ok" then
            opts.confirmed = true
            opts.applyPicks = props.applyPicks
            opts.applyRejects = props.applyRejects
            opts.applyRatings = props.applyRatings
            opts.applyColorLabels = props.applyColorLabels
            opts.applyGroups = props.applyGroups
            opts.applyTags = props.applyTags
            opts.pickLabel = props.pickLabel
            opts.rejectLabel = props.rejectLabel
        end
    end)

    if not opts.confirmed then
        return
    end

    local appliedPickLabels = 0
    local appliedRejectLabels = 0
    local appliedRatingsCount = 0
    local appliedExplicitColorLabels = 0

    catalog:withWriteAccessDo("GlassBox Photo: Apply Catalog Actions", function()
        if opts.applyPicks then
            for _, photo in ipairs(pickPhotos) do
                photo:setRawMetadata("pickStatus", 1)
                if opts.pickLabel ~= "keep" then
                    photo:setRawMetadata("colorNameForLabel", opts.pickLabel)
                    appliedPickLabels = appliedPickLabels + 1
                end
            end
        end

        if opts.applyRejects then
            for _, photo in ipairs(rejectPhotos) do
                photo:setRawMetadata("pickStatus", -1)
                if opts.rejectLabel ~= "keep" then
                    photo:setRawMetadata("colorNameForLabel", opts.rejectLabel)
                    appliedRejectLabels = appliedRejectLabels + 1
                end
            end
            if #rejectPhotos > 0 then
                local rejectCol = catalog:createCollection(rejectCollectionName, nil, true)
                if rejectCol then
                    rejectCol:addPhotos(rejectPhotos)
                end
            end
        end

        if opts.applyRatings and totalRatedPhotos > 0 then
            for star = 1, 5 do
                for _, photo in ipairs(resolvedRatings[star]) do
                    photo:setRawMetadata("rating", star)
                    appliedRatingsCount = appliedRatingsCount + 1
                end
            end
        end

        if opts.applyColorLabels and extraColorPhotosCount > 0 then
            for _, colorName in ipairs(colorNames) do
                for _, photo in ipairs(explicitColorBuckets[colorName]) do
                    photo:setRawMetadata("colorNameForLabel", colorName)
                    appliedExplicitColorLabels = appliedExplicitColorLabels + 1
                end
            end
        end

        if opts.applyGroups and #resolvedGroups > 0 then
            local reviewSet = catalog:createCollectionSet(reviewSetName, nil, true)
            for _, grp in ipairs(resolvedGroups) do
                local subCol = catalog:createCollection(grp.label, reviewSet, true)
                if subCol then
                    subCol:addPhotos(grp.photos)
                end
            end
        end

        if opts.applyTags and #resolvedTags > 0 then
            local flatParentKw = nil
            for _, item in ipairs(resolvedTags) do
                local kw = nil
                if item.tag:find("|", 1, true) then
                    local parts = {}
                    for part in item.tag:gmatch("[^|]+") do
                        local trimmed = part:match("^%s*(.-)%s*$")
                        if trimmed ~= "" then
                            parts[#parts + 1] = trimmed
                        end
                    end
                    local parent = nil
                    for idx, part in ipairs(parts) do
                        local includeOnExport = (idx == #parts)
                        parent = catalog:createKeyword(part, {}, includeOnExport, parent, true)
                    end
                    kw = parent
                else
                    if not flatParentKw then
                        flatParentKw = catalog:createKeyword(parentKeywordName, {}, false, nil, true)
                    end
                    kw = catalog:createKeyword(item.tag, {}, true, flatParentKw, true)
                end
                if kw then
                    for _, photo in ipairs(item.photos) do
                        photo:addKeyword(kw)
                    end
                end
            end
        end
    end)

    local summaryLines = {}
    if opts.applyPicks and #pickPhotos > 0 then
        summaryLines[#summaryLines + 1] = string.format("• Picks (Flagged): %d", #pickPhotos)
    end
    if opts.applyRejects and #rejectPhotos > 0 then
        summaryLines[#summaryLines + 1] = string.format(
            "• Rejects (X): %d (added to \"%s\")",
            #rejectPhotos,
            rejectCollectionName
        )
    end
    if appliedRatingsCount > 0 then
        summaryLines[#summaryLines + 1] = string.format("• Star Ratings (1–5★): %d", appliedRatingsCount)
    end
    if appliedPickLabels > 0 or appliedRejectLabels > 0 then
        summaryLines[#summaryLines + 1] = string.format(
            "• Color Labels: %d pick (%s), %d reject (%s)",
            appliedPickLabels,
            opts.pickLabel,
            appliedRejectLabels,
            opts.rejectLabel
        )
    end
    if appliedExplicitColorLabels > 0 then
        summaryLines[#summaryLines + 1] = string.format("• Explicit Color Labels: %d", appliedExplicitColorLabels)
    end
    if opts.applyGroups and #resolvedGroups > 0 then
        summaryLines[#summaryLines + 1] = string.format(
            "• Review Groups: %d (in \"%s\")",
            #resolvedGroups,
            reviewSetName
        )
    end
    if opts.applyTags and #resolvedTags > 0 then
        summaryLines[#summaryLines + 1] = string.format(
            "• Keywords Applied: %d (under \"%s\")",
            #resolvedTags,
            parentKeywordName
        )
    end

    if #summaryLines == 0 then
        LrDialogs.message(
            "GlassBox Photo Bridge",
            "No actions were selected to apply.",
            "info"
        )
        return
    end

    LrDialogs.message(
        "GlassBox Photo Bridge",
        "Applied GlassBox Photo actions:\n\n"
            .. table.concat(summaryLines, "\n")
            .. "\n\nTip: Press Ctrl+Backspace (macOS: Cmd+Delete) to review and delete rejected photos.",
        "info"
    )
end)
