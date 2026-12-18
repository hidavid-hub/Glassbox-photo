--[[
  GlassBox Photo — darktable Bridge (Lua Script)
  Version: 9.13.0

  Reads primarily unified catalog actions (schema v2, provider == "darktable") from:
    Windows:     %USERPROFILE%\.GlassBoxPhoto\catalog_actions.json
    Linux/macOS: ~/.GlassBoxPhoto/catalog_actions.json

  Falls back automatically to legacy ~/.DupFinderPro/ and v1 reject lists:
    Windows:     %USERPROFILE%\.GlassBoxPhoto\darktable_rejects.json
    Linux/macOS: ~/.GlassBoxPhoto/darktable_rejects.json

  Applies:
    - picks   -> img.green = true
    - rejects -> img.rating = -1, img.red = true
    - labels  -> img.green / img.red
    - groups  -> member:group_with(leader) + leader:make_group_leader()
    - tags    -> dt.tags.create("dupfinder|" .. term) + dt.tags.attach(tag, img)

  Setup (add these 2 lines to your darktable `luarc` file):
    package.path = package.path .. ";<PATH_TO_GLASSBOXPHOTO>/darktable_plugin/?.lua"
    require "dupfinder_bridge"
]]

local dt = require "darktable"

local IS_WINDOWS = (dt.configuration.running_os == "windows")

local function file_exists(path)
  local f = io.open(path, "r")
  if f then
    f:close()
    return true
  end
  return false
end

local function get_app_dir()
  local sep = IS_WINDOWS and "\\" or "/"
  local home = IS_WINDOWS and (os.getenv("USERPROFILE") or "") or (os.getenv("HOME") or "")
  local primary = home .. sep .. ".GlassBoxPhoto"
  local legacy = home .. sep .. ".DupFinderPro"
  if file_exists(primary .. sep .. "catalog_actions.json") or file_exists(primary .. sep .. "darktable_rejects.json") then
    return primary
  end
  if file_exists(legacy .. sep .. "catalog_actions.json") or file_exists(legacy .. sep .. "darktable_rejects.json") then
    return legacy
  end
  return primary
end

local function get_actions_file_path()
  local sep = IS_WINDOWS and "\\" or "/"
  return get_app_dir() .. sep .. "catalog_actions.json"
end

local function get_rejects_file_path()
  local sep = IS_WINDOWS and "\\" or "/"
  return get_app_dir() .. sep .. "darktable_rejects.json"
end

local function normalize_path(path)
  if type(path) ~= "string" then
    return ""
  end
  local norm = path:gsub("\\", "/")
  norm = norm:gsub("/+", "/")
  norm = norm:gsub("/+$", "")
  if IS_WINDOWS then
    norm = norm:lower()
  end
  return norm
end

--- Minimal, dependency-free JSON decoder (Lua 5.1–5.4 compatible).
local function decode_json(str)
  if type(str) ~= "string" or str == "" then
    return nil
  end
  local pos = 1
  local len = #str

  local function skip_ws()
    while pos <= len do
      local b = str:byte(pos)
      if b == 32 or b == 9 or b == 10 or b == 13 then
        pos = pos + 1
      else
        break
      end
    end
  end

  local parse_value

  local function parse_string()
    pos = pos + 1
    local out = {}
    while pos <= len do
      local ch = str:sub(pos, pos)
      if ch == '"' then
        pos = pos + 1
        return table.concat(out)
      elseif ch == "\\" and pos < len then
        local nxt = str:sub(pos + 1, pos + 1)
        if nxt == '"' or nxt == "\\" or nxt == "/" then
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
            elseif utf8 and utf8.char then
              out[#out + 1] = utf8.char(code)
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

  local function parse_number()
    local start_pos = pos
    while pos <= len do
      local ch = str:sub(pos, pos)
      if ch:match("[0-9eE%.%+%-]") then
        pos = pos + 1
      else
        break
      end
    end
    return tonumber(str:sub(start_pos, pos - 1))
  end

  local function parse_array()
    pos = pos + 1
    local arr = {}
    skip_ws()
    if str:sub(pos, pos) == "]" then
      pos = pos + 1
      return arr
    end
    while pos <= len do
      skip_ws()
      arr[#arr + 1] = parse_value()
      skip_ws()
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

  local function parse_object()
    pos = pos + 1
    local obj = {}
    skip_ws()
    if str:sub(pos, pos) == "}" then
      pos = pos + 1
      return obj
    end
    while pos <= len do
      skip_ws()
      if str:sub(pos, pos) ~= '"' then
        break
      end
      local key = parse_string()
      skip_ws()
      if str:sub(pos, pos) == ":" then
        pos = pos + 1
      end
      skip_ws()
      obj[key] = parse_value()
      skip_ws()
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

  parse_value = function()
    skip_ws()
    if pos > len then
      return nil
    end
    local ch = str:sub(pos, pos)
    if ch == '"' then
      return parse_string()
    elseif ch == "{" then
      return parse_object()
    elseif ch == "[" then
      return parse_array()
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
      return parse_number()
    end
  end

  local ok, result = pcall(parse_value)
  if ok then
    return result
  end
  return nil
end

local function read_file_content(path)
  local fh = io.open(path, "r")
  if not fh then
    return nil
  end
  local content = fh:read("*a")
  fh:close()
  return content
end

local function apply_color_label(img, choice)
  if type(choice) ~= "string" then
    return
  end
  local c = choice:lower()
  if c == "green" then
    img.green = true
  elseif c == "red" then
    img.red = true
  elseif c == "yellow" then
    img.yellow = true
  elseif c == "blue" then
    img.blue = true
  elseif c == "purple" then
    img.purple = true
  end
end

local chk_apply_picks = dt.new_widget("check_button") {
  label = "Apply Picks",
  value = true,
  tooltip = "Apply Pick color labels from GlassBox Photo.",
}

local chk_apply_rejects = dt.new_widget("check_button") {
  label = "Apply Rejects",
  value = true,
  tooltip = "Mark rejected duplicates (rating = -1) and apply Reject color label.",
}

local chk_apply_groups = dt.new_widget("check_button") {
  label = "Apply Groups",
  value = true,
  tooltip = "Group duplicate sets and promote the BEST image as group leader.",
}

local chk_apply_tags = dt.new_widget("check_button") {
  label = "Apply Tags",
  value = true,
  tooltip = "Attach dupfinder|<term> keyword tags to matched images.",
}

local chk_auto_select = dt.new_widget("check_button") {
  label = "Auto-Select Matched",
  value = true,
  tooltip = "Automatically select all matched images in Lighttable after import.",
}

local cmb_pick_label = dt.new_widget("combobox") {
  label = "Pick Label",
  tooltip = "Color label applied to DupFinder Pro Picks (choose None to preserve existing labels).",
  value = 1,
  "Green",
  "None",
  "Red",
  "Yellow",
  "Blue",
  "Purple",
}

local cmb_reject_label = dt.new_widget("combobox") {
  label = "Reject Label",
  tooltip = "Color label applied to DupFinder Pro Rejects (choose None to preserve existing labels).",
  value = 1,
  "Red",
  "None",
  "Yellow",
  "Green",
  "Blue",
  "Purple",
}

local function import_actions_from_dupfinder()
  local actions_path = get_actions_file_path()
  local rejects_path = get_rejects_file_path()

  local payload = nil
  local use_v2 = false

  local raw_actions = read_file_content(actions_path)
  if raw_actions and raw_actions ~= "" then
    local parsed = decode_json(raw_actions)
    if type(parsed) == "table" and parsed.provider == "darktable" then
      payload = parsed
      use_v2 = true
    end
  end

  if not use_v2 then
    local raw_rejects = read_file_content(rejects_path)
    if not raw_rejects or raw_rejects == "" then
      dt.print("DupFinder Pro: No catalog_actions.json or darktable_rejects.json found. Export from DupFinder Pro first.")
      return
    end
    local parsed = decode_json(raw_rejects)
    if type(parsed) ~= "table" or type(parsed.paths) ~= "table" or #parsed.paths == 0 then
      dt.print("GlassBox Photo: No reject paths found in darktable_rejects.json.")
      return
    end
    payload = {
      picks = {},
      rejects = parsed.paths,
      labels = {},
      groups = {},
      tags = {},
    }
  end

  local do_picks = chk_apply_picks.value
  local do_rejects = chk_apply_rejects.value
  local do_groups = chk_apply_groups.value
  local do_tags = chk_apply_tags.value
  local do_auto_select = chk_auto_select.value
  local pick_label = cmb_pick_label.value or "Green"
  local reject_label = cmb_reject_label.value or "Red"

  -- Build normalized path -> list of dt_lua_image_t lookup table
  local db_by_path = {}
  for _, img in ipairs(dt.database) do
    local full = normalize_path(img.path .. "/" .. img.filename)
    if full ~= "" then
      local bucket = db_by_path[full]
      if not bucket then
        bucket = {}
        db_by_path[full] = bucket
      end
      bucket[#bucket + 1] = img
    end
  end

  local matched_images = {}
  local matched_ids = {}
  local function record_matched(img)
    if img and img.id and not matched_ids[img.id] then
      matched_ids[img.id] = true
      matched_images[#matched_images + 1] = img
    end
  end

  local pick_count = 0
  local reject_count = 0
  local group_count = 0
  local tag_count = 0

  -- 1. Picks -> selected Pick Label
  if do_picks and type(payload.picks) == "table" then
    for _, p in ipairs(payload.picks) do
      local bucket = db_by_path[normalize_path(p)]
      if bucket then
        for _, img in ipairs(bucket) do
          apply_color_label(img, pick_label)
          record_matched(img)
          pick_count = pick_count + 1
        end
      end
    end
  end

  -- 2. Rejects -> rating = -1 & selected Reject Label
  if do_rejects and type(payload.rejects) == "table" then
    for _, p in ipairs(payload.rejects) do
      local bucket = db_by_path[normalize_path(p)]
      if bucket then
        for _, img in ipairs(bucket) do
          img.rating = -1
          apply_color_label(img, reject_label)
          record_matched(img)
          reject_count = reject_count + 1
        end
      end
    end
  end

  -- 3. Explicit color labels (if provided and corresponding category enabled)
  if type(payload.labels) == "table" then
    if do_picks and pick_label ~= "None" and type(payload.labels.green) == "table" then
      for _, p in ipairs(payload.labels.green) do
        local bucket = db_by_path[normalize_path(p)]
        if bucket then
          for _, img in ipairs(bucket) do
            apply_color_label(img, pick_label)
            record_matched(img)
          end
        end
      end
    end
    if do_rejects and reject_label ~= "None" and type(payload.labels.red) == "table" then
      for _, p in ipairs(payload.labels.red) do
        local bucket = db_by_path[normalize_path(p)]
        if bucket then
          for _, img in ipairs(bucket) do
            apply_color_label(img, reject_label)
            record_matched(img)
          end
        end
      end
    end
  end

  -- 4. Groups -> member:group_with(leader) + leader:make_group_leader()
  if do_groups and type(payload.groups) == "table" then
    for _, grp in ipairs(payload.groups) do
      if type(grp) == "table" and type(grp.leader) == "string" then
        local leader_bucket = db_by_path[normalize_path(grp.leader)]
        local leader_img = leader_bucket and leader_bucket[1] or nil
        if leader_img and type(grp.members) == "table" then
          local grouped_any = false
          for _, mp in ipairs(grp.members) do
            local mem_bucket = db_by_path[normalize_path(mp)]
            if mem_bucket then
              for _, mem_img in ipairs(mem_bucket) do
                if mem_img.id ~= leader_img.id then
                  mem_img:group_with(leader_img)
                  record_matched(mem_img)
                  grouped_any = true
                end
              end
            end
          end
          if grouped_any then
            leader_img:make_group_leader()
            record_matched(leader_img)
            group_count = group_count + 1
          end
        end
      end
    end
  end

  -- 5. Tags -> dt.tags.create(full_tag) + dt.tags.attach(tag, img)
  --    Preserves pre-prefixed hierarchical tags (e.g. "dupfinder|ai|scene|mountain")
  --    without double-prefixing.
  if do_tags and type(payload.tags) == "table" then
    for _, item in ipairs(payload.tags) do
      if type(item) == "table" and type(item.tag) == "string" and item.tag ~= "" then
        local full_tag = item.tag
        if full_tag:sub(1, 10) ~= "dupfinder|" then
          full_tag = "dupfinder|" .. full_tag
        end
        local tag_obj = dt.tags.create(full_tag)
        if tag_obj and type(item.paths) == "table" then
          local tagged_any = false
          for _, p in ipairs(item.paths) do
            local bucket = db_by_path[normalize_path(p)]
            if bucket then
              for _, img in ipairs(bucket) do
                dt.tags.attach(tag_obj, img)
                record_matched(img)
                tagged_any = true
              end
            end
          end
          if tagged_any then
            tag_count = tag_count + 1
          end
        end
      end
    end
  end

  if do_auto_select and #matched_images > 0 then
    dt.gui.selection(matched_images)
  end

  if pick_count == 0 and reject_count == 0 and group_count == 0 and tag_count == 0 then
    dt.print("GlassBox Photo: No exported paths matched images in this darktable library.")
  else
    dt.print(
      string.format(
        "GlassBox Photo: Applied %d pick(s), %d reject(s), %d group(s), %d tag(s) (%d matched).",
        pick_count,
        reject_count,
        group_count,
        tag_count,
        #matched_images
      )
    )
  end
end

local import_button = dt.new_widget("button") {
  label = "Import Actions from GlassBox Photo",
  tooltip = "Reads ~/.GlassBoxPhoto/catalog_actions.json (or legacy ~/.DupFinderPro) and applies selected picks, rejects, groups, and tags.",
  clicked_callback = import_actions_from_dupfinder,
}

local module_widget = dt.new_widget("box") {
  orientation = "vertical",
  chk_apply_picks,
  chk_apply_rejects,
  chk_apply_groups,
  chk_apply_tags,
  chk_auto_select,
  cmb_pick_label,
  cmb_reject_label,
  import_button,
}

dt.register_lib(
  "dupfinder_pro_bridge",
  "GlassBox Photo",
  true,
  false,
  {
    [dt.gui.views.lighttable] = { "DT_UI_CONTAINER_PANEL_RIGHT_CENTER", 100 },
  },
  module_widget,
  nil,
  nil
)
