--[[
    BadWords Bridge.lua
    ===================
    DaVinci Resolve Lua Bridge for BadWords.
    Enables communication with BadWords desktop app across all DaVinci Resolve
    versions (including DaVinci Resolve 21.1+ Free where Python scripting is removed
    and Lua sandbox is tightened).

    Runs within Resolve's Lua sandbox (including Resolve 21.1.2+ where io, loadfile,
    dofile, bmd.readfile, and fu:SavePrefs/LoadPrefs were removed).
    Uses loadfile or fu:OpenFile(ReadLine) + load() for request input and atomic files,
    fu:OpenFile(WriteLine), or fusion:SetPrefs/SavePrefs/SetData for response output.
]]

---@diagnostic disable: undefined-global

-- ---------------------------------------------------------------------------
-- 1. Pure Lua Base64 Encoder
-- ---------------------------------------------------------------------------
local B64_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
local function base64_encode(data)
    if not data or #data == 0 then return "" end
    return ((data:gsub(".", function(x)
        local r, b = "", x:byte()
        for i = 8, 1, -1 do
            r = r .. (b % 2 ^ i - b % 2 ^ (i - 1) >= 1 and "1" or "0")
        end
        return r
    end) .. "0000"):gsub("%d%d%d?%d?%d?%d?", function(x)
        if #x < 6 then return "" end
        local c = 0
        for i = 1, 6 do
            c = c + (x:sub(i, i) == "1" and 2 ^ (6 - i) or 0)
        end
        return B64_CHARS:sub(c + 1, c + 1)
    end) .. ({ "", "==", "=" })[#data % 3 + 1])
end

-- ---------------------------------------------------------------------------
-- 2. Pure Lua JSON Encoder & Decoder (dkjson 2.5 simplified)
-- ---------------------------------------------------------------------------
local json = {}

local pairs, type, tostring, tonumber = pairs, type, tostring, tonumber
local floor = math.floor
local strrep, gsub, strsub, strbyte, strchar = string.rep, string.gsub, string.sub, string.byte, string.char
local concat = table.concat

local function isarray(tbl)
    local max, n = 0, 0
    for k, v in pairs(tbl) do
        if type(k) ~= "number" or k < 1 or floor(k) ~= k then
            return false
        end
        if k > max then max = k end
        n = n + 1
    end
    if max > n * 2 then return false end
    return true, max
end

local escapecodes = {
    ["\""] = "\\\"", ["\\"] = "\\\\", ["\b"] = "\\b", ["\f"] = "\\f",
    ["\n"] = "\\n",  ["\r"] = "\\r",  ["\t"] = "\\t"
}

local function escapeutf8(uchar)
    local val = escapecodes[uchar]
    if val then return val end
    local cp = strbyte(uchar)
    if cp < 32 or cp == 127 then
        return string.format("\\u%04x", cp)
    end
    return uchar
end

function json.encode(val)
    local vtype = type(val)
    if vtype == "nil" then
        return "null"
    elseif vtype == "boolean" then
        return val and "true" or "false"
    elseif vtype == "number" then
        if val ~= val then return "null" end -- NaN
        if val >= math.huge or val <= -math.huge then return "null" end
        return tostring(val)
    elseif vtype == "string" then
        return '"' .. gsub(val, '[%z\1-\31\\"\127]', escapeutf8) .. '"'
    elseif vtype == "table" then
        local is_arr, arr_len = isarray(val)
        if is_arr then
            local parts = {}
            for i = 1, arr_len do
                parts[i] = json.encode(val[i])
            end
            return "[" .. concat(parts, ",") .. "]"
        else
            local parts = {}
            for k, v in pairs(val) do
                if type(k) == "string" or type(k) == "number" then
                    parts[#parts + 1] = json.encode(tostring(k)) .. ":" .. json.encode(v)
                end
            end
            return "{" .. concat(parts, ",") .. "}"
        end
    end
    return "null"
end

-- Minimal JSON Decoder
local function scan_white(str, pos)
    while pos <= #str do
        local c = strsub(str, pos, pos)
        if c == ' ' or c == '\t' or c == '\n' or c == '\r' then
            pos = pos + 1
        else
            break
        end
    end
    return pos
end

local scan_value

local function scan_string(str, pos)
    pos = pos + 1
    local start = pos
    local chars = {}
    while pos <= #str do
        local c = strsub(str, pos, pos)
        if c == '"' then
            chars[#chars + 1] = strsub(str, start, pos - 1)
            return concat(chars), pos + 1
        elseif c == '\\' then
            chars[#chars + 1] = strsub(str, start, pos - 1)
            pos = pos + 1
            local esc = strsub(str, pos, pos)
            if esc == '"' or esc == '\\' or esc == '/' then
                chars[#chars + 1] = esc
            elseif esc == 'b' then chars[#chars + 1] = '\b'
            elseif esc == 'f' then chars[#chars + 1] = '\f'
            elseif esc == 'n' then chars[#chars + 1] = '\n'
            elseif esc == 'r' then chars[#chars + 1] = '\r'
            elseif esc == 't' then chars[#chars + 1] = '\t'
            elseif esc == 'u' then
                local hex = strsub(str, pos + 1, pos + 4)
                if #hex == 4 and hex:match("^[0-9a-fA-F]+$") then
                    local cp = tonumber(hex, 16)
                    if cp and cp >= 0 then
                        if cp < 0x80 then
                            chars[#chars + 1] = strchar(cp)
                        elseif cp < 0x800 then
                            -- Pure-Lua 2-byte UTF-8 encoding (BMP U+0080..U+07FF)
                            chars[#chars + 1] = strchar(
                                0xC0 + floor(cp / 0x40),
                                0x80 + (cp % 0x40)
                            )
                        else
                            -- Pure-Lua 3-byte UTF-8 encoding (BMP U+0800..U+FFFF)
                            chars[#chars + 1] = strchar(
                                0xE0 + floor(cp / 0x1000),
                                0x80 + (floor(cp / 0x40) % 0x40),
                                0x80 + (cp % 0x40)
                            )
                        end
                    else
                        chars[#chars + 1] = "\\u" .. hex
                    end
                    pos = pos + 4
                end
            end
            pos = pos + 1
            start = pos
        else
            pos = pos + 1
        end
    end
    return nil, pos
end

local function scan_array(str, pos)
    pos = pos + 1
    local tbl = {}
    pos = scan_white(str, pos)
    if strsub(str, pos, pos) == ']' then return tbl, pos + 1 end
    while pos <= #str do
        local val
        val, pos = scan_value(str, pos)
        tbl[#tbl + 1] = val
        pos = scan_white(str, pos)
        local c = strsub(str, pos, pos)
        if c == ']' then return tbl, pos + 1 end
        if c ~= ',' then break end
        pos = scan_white(str, pos + 1)
    end
    return tbl, pos
end

local function scan_object(str, pos)
    pos = pos + 1
    local tbl = {}
    pos = scan_white(str, pos)
    if strsub(str, pos, pos) == '}' then return tbl, pos + 1 end
    while pos <= #str do
        pos = scan_white(str, pos)
        if strsub(str, pos, pos) ~= '"' then break end
        local key
        key, pos = scan_string(str, pos)
        pos = scan_white(str, pos)
        if strsub(str, pos, pos) ~= ':' then break end
        pos = scan_white(str, pos + 1)
        local val
        val, pos = scan_value(str, pos)
        tbl[key] = val
        pos = scan_white(str, pos)
        local c = strsub(str, pos, pos)
        if c == '}' then return tbl, pos + 1 end
        if c ~= ',' then break end
        pos = scan_white(str, pos + 1)
    end
    return tbl, pos
end

scan_value = function(str, pos)
    pos = scan_white(str, pos)
    local c = strsub(str, pos, pos)
    if c == '"' then
        return scan_string(str, pos)
    elseif c == '[' then
        return scan_array(str, pos)
    elseif c == '{' then
        return scan_object(str, pos)
    elseif c == 't' and strsub(str, pos, pos + 3) == 'true' then
        return true, pos + 4
    elseif c == 'f' and strsub(str, pos, pos + 4) == 'false' then
        return false, pos + 5
    elseif c == 'n' and strsub(str, pos, pos + 3) == 'null' then
        return nil, pos + 4
    else
        -- Number
        local start = pos
        while pos <= #str do
            local ch = strsub(str, pos, pos)
            if (ch >= '0' and ch <= '9') or ch == '-' or ch == '+' or ch == '.' or ch == 'e' or ch == 'E' then
                pos = pos + 1
            else
                break
            end
        end
        local num = tonumber(strsub(str, start, pos - 1))
        return num, pos
    end
end

function json.decode(str)
    if type(str) ~= "string" or #str == 0 then return nil end
    local ok, res = pcall(function()
        local v, _ = scan_value(str, 1)
        return v
    end)
    return ok and res or nil
end

-- ---------------------------------------------------------------------------
-- 3. Environment & Mailbox Detection
-- ---------------------------------------------------------------------------
local function detect_platform()
    local jit_global = rawget(_G, "jit")
    if jit_global and jit_global.os then
        local os_name = jit_global.os
        if os_name == "Windows" or os_name == "OSX" then
            return os_name
        end
        return "Linux"
    end
    if os.getenv("WINDIR") ~= nil then
        return "Windows"
    end
    if bmd.direxists("/Applications") then
        return "OSX"
    end
    return "Linux"
end

local platform = detect_platform()
local sep = (platform == "Windows") and "\\" or "/"

local function normalize_path(p)
    if type(p) ~= "string" or p == "" then return p end
    if platform == "Windows" then
        local is_unc = (p:sub(1, 2) == "\\\\" or p:sub(1, 2) == "//")
        p = p:gsub("/", "\\")
        p = p:gsub("\\+", "\\")
        if is_unc and p:sub(1, 2) ~= "\\\\" then
            p = "\\" .. p
        end
        if #p > 3 then
            p = p:gsub("\\+$", "")
        end
    else
        p = p:gsub("/+", "/")
        if #p > 1 then
            p = p:gsub("/+$", "")
        end
    end
    return p
end

-- Configuration: BadWords Installation Directory (injected by installer / auto-healer)
local INSTALL_DIR = [[__BADWORDS_INSTALL_DIR__]]
local SHORT_INSTALL_DIR = [[__BADWORDS_SHORT_INSTALL_DIR__]]
if INSTALL_DIR and not INSTALL_DIR:find("^__") then
    INSTALL_DIR = normalize_path(INSTALL_DIR)
end
if SHORT_INSTALL_DIR and not SHORT_INSTALL_DIR:find("^__") then
    SHORT_INSTALL_DIR = normalize_path(SHORT_INSTALL_DIR)
end

local function get_script_dir()
    local ok, info = pcall(function() return debug and debug.getinfo and debug.getinfo(1, "S") end)
    if ok and info and type(info.source) == "string" then
        local src = info.source
        if src:sub(1, 1) == "@" then
            src = src:sub(2)
        end
        local d = src:match("^(.*)[/\\][^/\\]+$")
        if d and d ~= "" then
            return normalize_path(d)
        end
    end
    return nil
end

local function get_all_mailbox_dirs()
    local dirs = {}
    local seen = {}
    local function add(d)
        if d and d ~= "" then
            d = normalize_path(d)
            local key = (platform == "Windows") and d:lower() or d
            if not seen[key] then
                seen[key] = true
                table.insert(dirs, d)
            end
        end
    end

    local script_dir = get_script_dir()
    local env_home = os.getenv("HOME") or ""
    local is_mas_sandbox = (platform == "OSX") and (
        (script_dir and script_dir:find("/Library/Containers/", 1, true) ~= nil)
        or env_home:find("/Library/Containers/", 1, true) ~= nil
    )

    if is_mas_sandbox then
        if script_dir then
            add(script_dir .. sep .. "bridge")
        end
        if env_home ~= "" then
            add(env_home .. "/Library/Application Support/BadWords/bridge")
        end
    end

    if SHORT_INSTALL_DIR and SHORT_INSTALL_DIR ~= "" and not SHORT_INSTALL_DIR:find("^__") then
        add(SHORT_INSTALL_DIR .. sep .. "bridge")
        add(SHORT_INSTALL_DIR .. sep .. ".." .. sep .. "bridge")
    end

    if INSTALL_DIR and INSTALL_DIR ~= "" and not INSTALL_DIR:find("^__") then
        add(INSTALL_DIR .. sep .. "bridge")
        add(INSTALL_DIR .. sep .. ".." .. sep .. "bridge")
    end

    if script_dir then
        add(script_dir .. sep .. "bridge")
    end

    if platform == "Windows" then
        local local_app = os.getenv("LOCALAPPDATA") or ""
        if local_app ~= "" then
            add(local_app .. "\\BadWords\\bridge")
        end
        add([[C:\ProgramData\BadWords\bridge]])
    elseif platform == "OSX" then
        add(env_home .. "/Library/Application Support/BadWords/bridge")
    else
        local xdg = os.getenv("XDG_DATA_HOME") or (env_home .. "/.local/share")
        add(xdg .. "/BadWords/bridge")
    end

    return dirs, is_mas_sandbox
end

local all_mailbox_dirs, is_mas_sandbox = get_all_mailbox_dirs()
local mailbox_dir = all_mailbox_dirs[1] or normalize_path(INSTALL_DIR .. sep .. "bridge")
local request_file = mailbox_dir .. sep .. "request.lua"
local fallback_request_file
if platform == "Windows" then
    local local_app = os.getenv("LOCALAPPDATA") or ""
    if local_app ~= "" then
        fallback_request_file = normalize_path(local_app .. "\\BadWords\\bridge\\request.lua")
    end
elseif platform == "OSX" then
    fallback_request_file = (os.getenv("HOME") or "") .. "/Library/Application Support/BadWords/bridge/request.lua"
else
    fallback_request_file = (os.getenv("XDG_DATA_HOME") or ((os.getenv("HOME") or "") .. "/.local/share")) .. "/BadWords/bridge/request.lua"
end

local fu = rawget(_G, "fusion") or rawget(_G, "fu")
if fu == nil then
    local r = rawget(_G, "resolve")
    if r and type(r.Fusion) == "function" then
        fu = r:Fusion()
    end
end

local res_app = rawget(_G, "resolve")
if res_app == nil and bmd and bmd.scriptapp then
    pcall(function() res_app = bmd.scriptapp("Resolve") end)
end

-- ---------------------------------------------------------------------------
-- 4. Bridge Request & Response Helpers (Resolve <=21.0 + 21.1.2+ / 21.2+)
-- ---------------------------------------------------------------------------
local function _dir_of_file(path_str)
    if not path_str or path_str == "" then return mailbox_dir end
    local d = path_str:match("^(.*)[/\\][^/\\]+$")
    return (d and d ~= "") and normalize_path(d) or mailbox_dir
end

local function _atomic_write_text(dir_path, filename, text_content)
    if not (io and io.open) or not dir_path or dir_path == "" then
        return false
    end
    local ok = pcall(function()
        local tmp_p = dir_path .. sep .. filename .. ".tmp"
        local dst_p = dir_path .. sep .. filename
        local f = io.open(tmp_p, "wb")
        if not f then return end
        f:write(text_content)
        f:flush()
        f:close()
        os.remove(dst_p)
        os.rename(tmp_p, dst_p)
    end)
    return ok
end

local function _openfile_write_line(file_path, text_content)
    if not (fu and type(fu.OpenFile) == "function") or not file_path or file_path == "" then
        return false
    end
    local mode_write = rawget(_G, "FILE_MODE_WRITE") or 2
    local ok, wrote = pcall(function()
        local f = fu:OpenFile(file_path, mode_write)
        if not f then return false end
        -- Resolve File:Write() does not accept Lua strings reliably; WriteLine() is required
        f:WriteLine(tostring(text_content or ""))
        pcall(function() f:Close() end)
        return true
    end)
    return ok and wrote == true
end

local function _flush_fusion_prefs()
    if not fu then return false end
    if type(fu.SavePrefs) == "function" then
        local ok, saved = pcall(function() return fu:SavePrefs() end)
        -- fu:SavePrefs() returns nil (not true) on success in DaVinci Resolve
        if ok and saved ~= false then return true end
        return false
    end
    if type(fu.SetData) == "function" then
        local ts = tostring((os and os.time and os.time()) or 0) .. "_" .. tostring((os and os.clock and os.clock()) or 0)
        local ok_d = pcall(function()
            fu:SetData("BadWordsBridge.Flush", ts)
        end)
        return ok_d
    end
    return true
end

local function read_request_lua(path)
    if not path or path == "" then return nil, "empty path" end
    local lf = rawget(_G, "loadfile")
    if type(lf) == "function" then
        return lf(path)
    end
    if fu and type(fu.OpenFile) == "function" then
        local mode_read = rawget(_G, "FILE_MODE_READ") or 1
        local ok_open, file = pcall(function() return fu:OpenFile(path, mode_read) end)
        if ok_open and file then
            local lines = {}
            while true do
                local ok_line, line = pcall(function() return file:ReadLine() end)
                if not ok_line or type(line) ~= "string" then
                    break
                end
                lines[#lines + 1] = line
            end
            pcall(function() file:Close() end)
            -- Resolve File:ReadLine() returns line endings and splits lines > 65535 bytes without adding \n.
            -- Join directly when lines already carry \r/\n, or when an interior chunk looks >= 65534 bytes (mid-line split).
            local source = ""
            if #lines > 0 then
                local has_line_endings = false
                for _, ln in ipairs(lines) do
                    local tail = ln:sub(-1)
                    if tail == "\n" or tail == "\r" then
                        has_line_endings = true
                        break
                    end
                end
                if has_line_endings then
                    source = concat(lines)
                else
                    local parts = {}
                    for i, ln in ipairs(lines) do
                        parts[#parts + 1] = ln
                        if i < #lines and #ln < 65534 then
                            parts[#parts + 1] = "\n"
                        end
                    end
                    source = concat(parts)
                end
            end
            local ld = rawget(_G, "load")
            if type(ld) == "function" then
                local chunk, err = ld(source, "@" .. path)
                if chunk then return chunk, err end
            end
            local lds = rawget(_G, "loadstring")
            if type(lds) == "function" then
                return lds(source, "@" .. path)
            end
            return nil, "no Lua chunk loader available"
        end
    end
    return nil, "cannot open request file"
end

local function bridge_write(key, value, file_path)
    local str_val = tostring(value or "")
    -- a) When io and io.open work -> atomic file write in mailbox
    if file_path and file_path ~= "" and io and io.open then
        local f_dir = _dir_of_file(file_path)
        local f_name = file_path:match("[^/\\]+$")
        if f_name and _atomic_write_text(f_dir, f_name, str_val) then
            return true
        end
    end
    if not fu then return false end
    -- b) Legacy Resolve (< 21.1.2) where fu:SavePrefs exists -> fu:SetPrefs + fu:SavePrefs()
    if type(fu.SavePrefs) == "function" then
        for _ = 1, 3 do
            local ok, saved = pcall(function()
                fu:SetPrefs(key, value)
                return fu:SavePrefs()
            end)
            -- fu:SavePrefs() returns nil (not true) on success in DaVinci Resolve
            if ok and saved ~= false then return true end
            bmd.wait(0.03)
        end
        return false
    end
    -- c) Resolve 21.1.2+ (no io and no fu.SavePrefs) -> fu:OpenFile + WriteLine, fallback SetPrefs + SetData
    if file_path and file_path ~= "" and _openfile_write_line(file_path, str_val) then
        return true
    end
    local ok_p = pcall(function()
        fu:SetPrefs(key, value)
    end)
    if ok_p then
        return _flush_fusion_prefs()
    end
    return false
end

local function bridge_ack(id, req_dir)
    local ack_name = "ack_" .. tostring(id) .. ".txt"
    local ack_path = req_dir and (req_dir .. sep .. ack_name) or nil
    local file_ok = false
    if req_dir and io and io.open then
        file_ok = _atomic_write_text(req_dir, ack_name, tostring(id))
    end
    if not fu then return file_ok end
    if type(fu.SavePrefs) == "function" then
        for _ = 1, 3 do
            local ok, saved = pcall(function()
                fu:SetPrefs("Global.BadWordsBridge.Ack", id)
                return fu:SavePrefs()
            end)
            -- fu:SavePrefs() returns nil (not true) on success in DaVinci Resolve
            if ok and saved ~= false then return true end
            bmd.wait(0.03)
        end
        return file_ok
    end
    if ack_path and _openfile_write_line(ack_path, tostring(id)) then
        return true
    end
    local ok_fb = pcall(function()
        fu:SetPrefs("Global.BadWordsBridge.Ack", id)
    end)
    if ok_fb then
        _flush_fusion_prefs()
        return true
    end
    return file_ok
end

local function bridge_respond(id, body_table, req_dir)
    local body_json = json.encode(body_table or {})
    -- Escape non-ASCII bytes as \\uE0xx markers for ASCII safety
    local safe = body_json:gsub("[\128-\255]", function(c)
        return string.format("\\u%04x", 0xE000 + c:byte())
    end)
    local resp_name = "response_" .. tostring(id) .. ".json"
    local resp_path = req_dir and (req_dir .. sep .. resp_name) or nil
    local file_ok = false
    if req_dir and io and io.open then
        file_ok = _atomic_write_text(req_dir, resp_name, safe)
    end
    if not fu then return file_ok end
    local resp_str = id .. ":" .. base64_encode(safe)
    if type(fu.SavePrefs) == "function" then
        for _ = 1, 3 do
            local ok, saved = pcall(function()
                fu:SetPrefs("Global.BadWordsBridge.Ack", id)
                fu:SetPrefs("Global.BadWordsBridge.Response", resp_str)
                return fu:SavePrefs()
            end)
            -- fu:SavePrefs() returns nil (not true) on success in DaVinci Resolve
            if ok and saved ~= false then return true end
            bmd.wait(0.03)
        end
        return file_ok
    end
    if resp_path and _openfile_write_line(resp_path, safe) then
        return true
    end
    local ok_fb = pcall(function()
        fu:SetPrefs("Global.BadWordsBridge.Ack", id)
        fu:SetPrefs("Global.BadWordsBridge.Response", resp_str)
    end)
    if ok_fb then
        _flush_fusion_prefs()
        return true
    end
    return file_ok
end

-- ---------------------------------------------------------------------------
-- 5. Resolve API Handlers for BadWords
-- ---------------------------------------------------------------------------
local handlers = rawget(_G, "BadWordsBridgeHandlers") or {}
_G.BadWordsBridgeHandlers = handlers

-- INVARIANT: Read-only handlers must use find_timeline_by_name() without calling SetCurrentTimeline().
local function find_timeline_by_name(proj, timeline_name)
    if not proj then return nil end
    local cur = proj:GetCurrentTimeline()
    if not timeline_name or timeline_name == "" then
        return cur
    end
    if cur and cur:GetName() == timeline_name then
        return cur
    end
    local count = proj:GetTimelineCount() or 0
    for i = 1, count do
        local t = proj:GetTimelineByIndex(i)
        if t and t:GetName() == timeline_name then
            return t
        end
    end
    return nil
end

local function resolve_and_activate_timeline(proj, timeline_name)
    if not proj then return nil end
    local cur = proj:GetCurrentTimeline()
    if not timeline_name or timeline_name == "" then
        return cur
    end
    if cur and cur:GetName() == timeline_name then
        return cur
    end
    local t = find_timeline_by_name(proj, timeline_name)
    if t and t ~= cur then
        pcall(function() proj:SetCurrentTimeline(t) end)
    end
    return t
end

handlers.Ping = function()
    return { ok = true, message = "Pong", platform = platform }
end

handlers.GetTimelineInfo = function(req)
    if not res_app then
        return { error = "Resolve API object not available" }
    end
    local pm = res_app:GetProjectManager()
    if not pm then return { error = "GetProjectManager failed" } end
    local proj = pm:GetCurrentProject()
    if not proj then return { error = "No project open in DaVinci Resolve" } end

    local proj_name = proj:GetName() or ""
    local tl_count = proj:GetTimelineCount() or 0
    local timelines = {}
    for i = 1, tl_count do
        local tl = proj:GetTimelineByIndex(i)
        if tl then
            timelines[#timelines + 1] = tl:GetName() or ("Timeline " .. tostring(i))
        end
    end

    local current_tl = proj:GetCurrentTimeline()
    local current_tl_name = ""
    local fps = 24.0
    local start_frame = 0

    if current_tl then
        current_tl_name = current_tl:GetName() or ""
        fps = tonumber(current_tl:GetSetting("timelineFrameRate")) or 24.0
        start_frame = tonumber(current_tl:GetStartFrame()) or 0
    else
        pcall(function()
            fps = tonumber(proj:GetSetting("timelineFrameRate")) or 24.0
        end)
    end

    local prod_name = ""
    local ver_str = ""
    pcall(function() prod_name = res_app:GetProductName() or "" end)
    pcall(function() ver_str = res_app:GetVersionString() or "" end)

    return {
        ok = true,
        project = proj_name,
        current_timeline = current_tl_name,
        timelines = timelines,
        fps = fps,
        start_frame = start_frame,
        product_name = prod_name,
        version = ver_str
    }
end

handlers.GetAudioTracks = function(req)
    if not res_app then return { error = "Resolve API object not available" } end
    local pm = res_app:GetProjectManager()
    local proj = pm and pm:GetCurrentProject()
    if not proj then return { error = "No project open" } end

    local tl = find_timeline_by_name(proj, req and req.timeline_name)
    if not tl then return { error = "Timeline not found" } end

    local track_count = tl:GetTrackCount("audio") or 0
    local tracks = {}
    for i = 1, track_count do
        local t_name = tl:GetTrackName("audio", i) or ("Audio " .. tostring(i))
        tracks[#tracks + 1] = { index = i, name = t_name }
    end

    return { ok = true, tracks = tracks }
end

handlers.GetTimelineTracks = function(req)
    if not res_app then return { error = "Resolve API object not available" } end
    local pm = res_app:GetProjectManager()
    local proj = pm and pm:GetCurrentProject()
    if not proj then return { error = "No project open" } end

    local tl = find_timeline_by_name(proj, req and req.timeline_name)
    if not tl then return { error = "Timeline not found" } end

    local a_count = tl:GetTrackCount("audio") or 0
    local a_tracks = {}
    for i = 1, a_count do
        local t_name = tl:GetTrackName("audio", i) or ("Audio " .. tostring(i))
        local st = ""
        pcall(function() st = tl:GetTrackSubType("audio", i) or "" end)
        a_tracks[#a_tracks + 1] = { index = i, name = t_name, subtype = tostring(st) }
    end

    local v_count = tl:GetTrackCount("video") or 0
    local v_tracks = {}
    for i = 1, v_count do
        local t_name = tl:GetTrackName("video", i) or ("Video " .. tostring(i))
        v_tracks[#v_tracks + 1] = { index = i, name = t_name }
    end

    return { ok = true, audio_tracks = a_tracks, video_tracks = v_tracks }
end

handlers.GetDirectAudioInfo = function(req)
    if not res_app then return { error = "Resolve API object not available" } end
    local pm = res_app:GetProjectManager()
    local proj = pm and pm:GetCurrentProject()
    if not proj then return { error = "No project open" } end

    local tl = find_timeline_by_name(proj, req and req.timeline_name)
    if not tl then return { error = "Timeline not found" } end

    local track_indices = req and req.track_indices
    if not track_indices or #track_indices == 0 then
        local total_tracks = tl:GetTrackCount("audio") or 0
        track_indices = {}
        for i = 1, total_tracks do track_indices[i] = i end
    end

    local tl_start_f = 0
    pcall(function() tl_start_f = tonumber(tl:GetStartFrame()) or 0 end)
    local tl_fps = 0
    pcall(function() tl_fps = tonumber(tl:GetSetting("timelineFrameRate")) or 0 end)

    local clips = {}
    local requires_render = false
    local render_reason = ""
    for _, tr_idx in ipairs(track_indices) do
        local track_enabled = true
        pcall(function()
            if tl.GetIsTrackEnabled then
                local te = tl:GetIsTrackEnabled("audio", tr_idx)
                if te == false then track_enabled = false end
            end
        end)
        if not track_enabled then
            -- Skip muted/disabled audio tracks (if user selected them specifically, Resolve render handles state)
            if req and req.track_indices and #req.track_indices > 0 then
                requires_render = true
                render_reason = "track_disabled"
            end
        else
            local items = tl:GetItemListInTrack("audio", tr_idx)
            if items then
                for _, item in ipairs(items) do
                    local clip_enabled = true
                    pcall(function()
                        if item.GetClipEnabled then
                            local ce = item:GetClipEnabled()
                            if ce == false then clip_enabled = false end
                        end
                    end)
                    if not clip_enabled then
                        requires_render = true
                        render_reason = "clip_disabled"
                    end

                    local clip_speed = 100.0
                    pcall(function()
                        local sp = item:GetProperty("Clip Speed")
                        if sp ~= nil and tostring(sp) ~= "" then
                            local num = tonumber((tostring(sp):gsub("%%", "")))
                            if num then clip_speed = num end
                        end
                    end)
                    if math.abs(clip_speed - 100.0) > 0.5 then
                        requires_render = true
                        render_reason = "clip_speed"
                    end

                    local audio_fx = ""
                    pcall(function()
                        local fx = item:GetProperty("Audio FX")
                        if fx ~= nil then audio_fx = tostring(fx) end
                    end)
                    if audio_fx ~= "" and audio_fx ~= "0" and audio_fx ~= "None" and audio_fx ~= "false" and audio_fx ~= "nil" then
                        requires_render = true
                        render_reason = "audio_fx"
                    end

                    local clip_name = item:GetName() or ""
                    local start_f = item:GetStart()
                    local dur_f = item:GetDuration()
                    local end_f = (start_f and dur_f) and (start_f + dur_f) or (item:GetEnd() or 0)
                    local rel_start_f = math.max(0, (tonumber(start_f) or 0) - tl_start_f)
                    local left_offset = 0
                    pcall(function() left_offset = item:GetLeftOffset() or 0 end)
                    local file_path = ""
                    local mp_item = item:GetMediaPoolItem()
                    if mp_item then
                        file_path = mp_item:GetClipProperty("File Path") or ""
                    end
                    clips[#clips + 1] = {
                        track_index = tr_idx,
                        track_type = "audio",
                        name = clip_name,
                        start_frame = start_f,
                        rel_start_frame = rel_start_f,
                        end_frame = end_f,
                        duration = dur_f,
                        left_offset = left_offset,
                        file_path = file_path,
                        clip_enabled = clip_enabled,
                        clip_speed = clip_speed,
                        audio_fx = audio_fx
                    }
                end
            end
        end
    end

    -- Also inspect video tracks so BadWords Video Preview can discover the original footage file
    local v_count = 0
    pcall(function() v_count = tl:GetTrackCount("video") or 0 end)
    for v_idx = 1, v_count do
        local items = tl:GetItemListInTrack("video", v_idx)
        if items then
            for _, item in ipairs(items) do
                local mp_item = item:GetMediaPoolItem()
                if mp_item then
                    local fp = mp_item:GetClipProperty("File Path") or ""
                    if fp ~= "" then
                        local v_start = item:GetStart()
                        clips[#clips + 1] = {
                            track_index = v_idx,
                            track_type = "video",
                            name = item:GetName() or "",
                            start_frame = v_start,
                            rel_start_frame = math.max(0, (tonumber(v_start) or 0) - tl_start_f),
                            end_frame = item:GetEnd(),
                            duration = item:GetDuration(),
                            file_path = fp
                        }
                    end
                end
            end
        end
    end

    return {
        ok = true,
        clips = clips,
        start_frame = tl_start_f,
        tl_start_frame = tl_start_f,
        fps = tl_fps,
        requires_render = requires_render,
        render_reason = render_reason
    }
end

local _active_audio_jobs = {}

local function restore_audio_render_state(proj, current_tl, job_id, muted_tracks)
    if proj then
        if job_id and job_id ~= "" then
            pcall(function() proj:DeleteRenderJob(job_id) end)
        end
        pcall(function() proj:SetRenderSettings({ SelectAllFrames = 1 }) end)
    end
    pcall(function() res_app:OpenPage("edit") end)
    if current_tl and type(muted_tracks) == "table" then
        for _, mi in ipairs(muted_tracks) do
            pcall(function()
                if current_tl.SetTrackEnable then current_tl:SetTrackEnable("audio", mi, true)
                elseif current_tl.SetTrackEnabled then current_tl:SetTrackEnabled("audio", mi, true)
                end
            end)
        end
    end
end

local function find_rendered_audio_file(export_path, unique_id)
    local expected_wav = export_path .. sep .. unique_id .. ".wav"
    if bmd.fileexists(expected_wav) then
        return expected_wav, false
    end
    local candidates = {
        export_path .. sep .. unique_id .. ".mov",
        export_path .. sep .. unique_id .. ".mp4",
        export_path .. sep .. unique_id .. ".m4a",
        export_path .. sep .. unique_id .. "_A01.wav",
        export_path .. sep .. unique_id .. "_01.wav",
    }
    for _, cand in ipairs(candidates) do
        if bmd.fileexists(cand) then
            return cand, false
        end
    end
    return expected_wav, true
end

local function queue_and_start_audio_render(proj, req)
    local export_path = req.export_path or ""
    local unique_id = req.unique_id or "badwords_render"
    local tl_name = req.timeline_name
    local track_indices = req.track_indices
    local end_frame_override = req.end_frame_override

    local current_tl = proj:GetCurrentTimeline()
    if tl_name and tl_name ~= "" and (not current_tl or current_tl:GetName() ~= tl_name) then
        local count = proj:GetTimelineCount() or 0
        for i = 1, count do
            local t = proj:GetTimelineByIndex(i)
            if t and t:GetName() == tl_name then
                pcall(function() proj:SetCurrentTimeline(t) end)
                current_tl = t
                break
            end
        end
    end
    if not current_tl then return nil, "Timeline not found" end

    -- Ensure we are on edit page for reliable track controls
    pcall(function() res_app:OpenPage("edit") end)

    -- Track isolation if specific tracks were selected
    local muted_tracks = {}
    if track_indices and #track_indices > 0 then
        local a_count = current_tl:GetTrackCount("audio") or 0
        if #track_indices < a_count then
            local selected_set = {}
            for _, idx in ipairs(track_indices) do selected_set[idx] = true end
            for i = 1, a_count do
                if not selected_set[i] then
                    local is_enabled = true
                    pcall(function()
                        if current_tl.GetTrackEnable then is_enabled = current_tl:GetTrackEnable("audio", i)
                        elseif current_tl.GetIsTrackEnabled then is_enabled = current_tl:GetIsTrackEnabled("audio", i)
                        end
                    end)
                    if is_enabled then
                        pcall(function()
                            if current_tl.SetTrackEnable then current_tl:SetTrackEnable("audio", i, false)
                            elseif current_tl.SetTrackEnabled then current_tl:SetTrackEnabled("audio", i, false)
                            end
                        end)
                        table.insert(muted_tracks, i)
                    end
                end
            end
        end
    end

    -- Configure Render Settings for WAV Audio (Decision 6A: never delete other user render jobs)
    pcall(function() res_app:OpenPage("deliver") end)
    pcall(function() proj:LoadRenderPreset("Audio Only") end)
    pcall(function() proj:SetCurrentRenderMode(1) end)
    pcall(function()
        local cur_fc = proj:GetCurrentRenderFormatAndCodec()
        local cf = (type(cur_fc) == "table") and tostring(cur_fc.format or cur_fc.Format or ""):lower() or ""
        if cf ~= "wav" and cf ~= "wave" then
            local fmts = proj:GetRenderFormats() or {}
            for k, v in pairs(fmts) do
                if tostring(v):lower() == "wav" or tostring(k):lower() == "wave" then
                    local codecs = proj:GetRenderCodecs(v) or proj:GetRenderCodecs(k) or {}
                    local chosen_c = nil
                    for _, cid in pairs(codecs) do
                        if tostring(cid):lower():find("pcm") then chosen_c = cid; break end
                    end
                    if not chosen_c then
                        for _, cid in pairs(codecs) do chosen_c = cid; break end
                    end
                    if chosen_c then
                        proj:SetCurrentRenderFormatAndCodec(v, chosen_c)
                    end
                    break
                end
            end
        end
    end)

    local core_settings = {
        TargetDir = export_path,
        CustomName = unique_id,
        ExportAudio = true,
        ExportVideo = false,
    }

    local tl_start_frame = tonumber(current_tl:GetStartFrame()) or 0
    if end_frame_override and tonumber(end_frame_override) and tonumber(end_frame_override) > 0 then
        core_settings.SelectAllFrames = false
        core_settings.MarkIn = tl_start_frame
        core_settings.MarkOut = tl_start_frame + tonumber(end_frame_override)
    else
        core_settings.SelectAllFrames = true
    end

    local ok_rs, res_rs = pcall(function() return proj:SetRenderSettings(core_settings) end)
    if not ok_rs or res_rs == false then
        pcall(function() proj:SetRenderSettings({ TargetDir = export_path, CustomName = unique_id }) end)
        pcall(function() proj:SetRenderSettings({ ExportVideo = false, ExportAudio = true }) end)
        if core_settings.SelectAllFrames == false then
            pcall(function()
                proj:SetRenderSettings({ SelectAllFrames = 0, MarkIn = core_settings.MarkIn, MarkOut = core_settings.MarkOut })
            end)
        else
            pcall(function() proj:SetRenderSettings({ SelectAllFrames = 1 }) end)
        end
    end
    pcall(function()
        proj:SetRenderSettings({ AudioCodec = "wav", AudioBitDepth = 16, AudioSampleRate = 48000 })
    end)

    local job_id = proj:AddRenderJob()
    if not job_id or job_id == "" then
        restore_audio_render_state(proj, current_tl, nil, muted_tracks)
        return nil, "Failed to add render job"
    end

    local started = false
    local ok_s, res_s = pcall(function() return proj:StartRendering(job_id) end)
    if ok_s and (res_s == true or res_s == 1 or res_s == nil) then
        started = true
    else
        local ok_s2, res_s2 = pcall(function() return proj:StartRendering() end)
        if ok_s2 and (res_s2 == true or res_s2 == 1 or res_s2 == nil) then
            started = true
        end
    end
    if not started then
        restore_audio_render_state(proj, current_tl, job_id, muted_tracks)
        return nil, "Failed to start audio render"
    end

    return {
        job_id = job_id,
        export_path = export_path,
        unique_id = unique_id,
        timeline = current_tl,
        muted_tracks = muted_tracks,
    }, nil
end

handlers.StartAudioRender = function(req)
    if not res_app then return { error = "Resolve API object not available" } end
    local pm = res_app:GetProjectManager()
    local proj = pm and pm:GetCurrentProject()
    if not proj then return { error = "No project open" } end

    local info, err = queue_and_start_audio_render(proj, req or {})
    if not info then
        return { error = err or "Failed to start audio render" }
    end

    _active_audio_jobs[tostring(info.job_id)] = {
        tl = info.timeline,
        muted_tracks = info.muted_tracks,
        export_path = info.export_path,
        unique_id = info.unique_id,
    }

    return {
        ok = true,
        job_id = info.job_id,
        export_path = info.export_path,
        unique_id = info.unique_id,
    }
end

handlers.PollAudioRender = function(req)
    if not res_app then return { error = "Resolve API object not available" } end
    local pm = res_app:GetProjectManager()
    local proj = pm and pm:GetCurrentProject()
    if not proj then return { error = "No project open" } end

    local job_id = req and req.job_id
    local ctx = job_id and _active_audio_jobs[tostring(job_id)] or nil
    local export_path = (ctx and ctx.export_path) or (req and req.export_path) or ""
    local unique_id = (ctx and ctx.unique_id) or (req and req.unique_id) or "badwords_render"
    local current_tl = (ctx and ctx.tl) or proj:GetCurrentTimeline()
    local muted_tracks = (ctx and ctx.muted_tracks) or {}

    local status = nil
    if job_id and job_id ~= "" then
        pcall(function() status = proj:GetRenderJobStatus(job_id) end)
    end
    local in_prog = false
    pcall(function() in_prog = (proj:IsRenderingInProgress() == true or proj:IsRenderingInProgress() == 1) end)

    local s_job = ""
    local pct = 0
    if type(status) == "table" then
        s_job = tostring(status.JobStatus or status.Status or "")
        pct = tonumber(status.CompletionPercentage or 0) or 0
    end

    if s_job == "Complete" or s_job == "Completed" then
        restore_audio_render_state(proj, current_tl, job_id, muted_tracks)
        if job_id then _active_audio_jobs[tostring(job_id)] = nil end
        local fpath, verify_dir = find_rendered_audio_file(export_path, unique_id)
        return {
            ok = true,
            state = "complete",
            progress = 100,
            file_path = fpath,
            verify_in_dir = verify_dir,
        }
    elseif s_job == "Cancelled" or s_job == "Failed" then
        restore_audio_render_state(proj, current_tl, job_id, muted_tracks)
        if job_id then _active_audio_jobs[tostring(job_id)] = nil end
        return { ok = false, state = "failed", error = "Render job " .. s_job }
    elseif not status and not in_prog then
        restore_audio_render_state(proj, current_tl, job_id, muted_tracks)
        if job_id then _active_audio_jobs[tostring(job_id)] = nil end
        local fpath, verify_dir = find_rendered_audio_file(export_path, unique_id)
        if not verify_dir then
            return { ok = true, state = "complete", progress = 100, file_path = fpath, verify_in_dir = false }
        end
        return { ok = false, state = "failed", error = "Audio render job disappeared before completing" }
    end

    return {
        ok = true,
        state = in_prog and "rendering" or (s_job ~= "" and s_job:lower() or "ready"),
        job_status = s_job,
        in_progress = in_prog,
        progress = pct,
    }
end

handlers.CancelAudioRender = function(req)
    if not res_app then return { ok = true } end
    local pm = res_app:GetProjectManager()
    local proj = pm and pm:GetCurrentProject()
    local job_id = req and req.job_id
    local ctx = job_id and _active_audio_jobs[tostring(job_id)] or nil
    local current_tl = (ctx and ctx.tl) or (proj and proj:GetCurrentTimeline())
    local muted_tracks = (ctx and ctx.muted_tracks) or {}
    if proj then
        pcall(function() proj:StopRendering() end)
    end
    restore_audio_render_state(proj, current_tl, job_id, muted_tracks)
    if job_id then _active_audio_jobs[tostring(job_id)] = nil end
    return { ok = true }
end

handlers.RenderAudio = function(req)
    if not res_app then return { error = "Resolve API object not available" } end
    local pm = res_app:GetProjectManager()
    local proj = pm and pm:GetCurrentProject()
    if not proj then return { error = "No project open" } end

    local info, err = queue_and_start_audio_render(proj, req or {})
    if not info then
        return { error = err or "Failed to start audio render" }
    end

    local job_id = info.job_id
    local render_error = nil
    while true do
        bmd.wait(0.25)
        local status = proj:GetRenderJobStatus(job_id)
        if status then
            local s_job = status.JobStatus or status.Status or ""
            if s_job == "Complete" or s_job == "Completed" then
                break
            elseif s_job == "Cancelled" or s_job == "Failed" then
                render_error = "Render job " .. s_job
                break
            end
        else
            break
        end
    end

    restore_audio_render_state(proj, info.timeline, job_id, info.muted_tracks)

    if render_error then
        return { error = render_error }
    end

    local fpath, verify_dir = find_rendered_audio_file(info.export_path, info.unique_id)
    if verify_dir then
        return { ok = true, file_path = fpath, verify_in_dir = true }
    end
    return { ok = true, file_path = fpath }
end

handlers.CheckComplexVideo = function(req)
    if not res_app then return { ok = false, error = "Resolve API object not available" } end
    local pm = res_app:GetProjectManager()
    local proj = pm and pm:GetCurrentProject()
    if not proj then return { ok = false, error = "No project open" } end

    local tl = find_timeline_by_name(proj, req and req.timeline_name)
    if not tl then return { ok = false, error = "Timeline not found" } end

    local v_count = tl:GetTrackCount("video") or 0
    if v_count > 1 then
        for i = 2, v_count do
            local items = tl:GetItemListInTrack("video", i) or {}
            if #items > 0 then
                return { ok = true, is_complex = true, reason = "Multiple active video tracks" }
            end
        end
    end

    local items_v1 = tl:GetItemListInTrack("video", 1) or {}
    if #items_v1 > 0 then
        local prev_end = nil
        for i, it in ipairs(items_v1) do
            local s_f = it:GetStart()
            local dur_f = it:GetDuration()
            local left_off = it:GetLeftOffset() or 0
            if left_off > 0 then
                return { ok = true, is_complex = true, reason = "Trimmed in-point" }
            end
            if prev_end ~= nil and s_f ~= prev_end then
                return { ok = true, is_complex = true, reason = "Gaps or cuts between video items" }
            end
            prev_end = s_f + dur_f
            local mpi = it:GetMediaPoolItem()
            if not mpi then
                return { ok = true, is_complex = true, reason = "Fusion title or generator" }
            end
        end
    end

    return { ok = true, is_complex = false }
end

local function is_audio_format_or_codec(fmt_val, codec_val)
    local f = tostring(fmt_val or ""):lower()
    local c = tostring(codec_val or ""):lower()
    local audio_tokens = { "wav", "mp3", "aac", "flac", "aiff", "m4a", "ogg", "lpcm", "pcm" }
    if f:find("audio") or c:find("audio") then
        return true
    end
    for _, tok in ipairs(audio_tokens) do
        if f == tok or c == tok then
            return true
        end
    end
    return false
end

local function load_video_render_preset(proj)
    local ok_p, presets_raw = pcall(function() return proj:GetRenderPresetList() end)
    if not ok_p or type(presets_raw) ~= "table" then
        return nil
    end

    local names = {}
    for _, item in ipairs(presets_raw) do
        local pname = nil
        if type(item) == "string" then
            pname = item
        elseif type(item) == "table" then
            pname = item.Name or item.name or item.PresetName
        end
        if type(pname) == "string" and pname ~= "" then
            table.insert(names, pname)
        end
    end
    if #names == 0 then
        for _, item in pairs(presets_raw) do
            local pname = nil
            if type(item) == "string" then
                pname = item
            elseif type(item) == "table" then
                pname = item.Name or item.name or item.PresetName
            end
            if type(pname) == "string" and pname ~= "" then
                table.insert(names, pname)
            end
        end
    end

    local function is_non_video_preset(name)
        local low = tostring(name):lower()
        return low:find("audio") or low:find("xml") or low:find("aaf")
            or low:find("wav") or low:find("mp3") or low:find("aac") or low:find("flac")
    end

    local chosen = nil
    local preferred = { "custom export", "h.264 master", "h.265 master", "prores" }
    for _, target in ipairs(preferred) do
        for _, pname in ipairs(names) do
            if pname:lower() == target then
                chosen = pname
                break
            end
        end
        if chosen then break end
    end

    if not chosen then
        for _, pname in ipairs(names) do
            if not is_non_video_preset(pname) and pname:lower():find("prores") then
                chosen = pname
                break
            end
        end
    end

    if not chosen then
        for _, pname in ipairs(names) do
            if not is_non_video_preset(pname) then
                chosen = pname
                break
            end
        end
    end

    if chosen then
        pcall(function() return proj:LoadRenderPreset(chosen) end)
    end
    return chosen
end

local function collect_video_proxy_candidates(proj, preferred_codec_choice)
    -- Clear any previous "Audio Only" preset left over from RenderAudio, switch to Single Clip mode,
    -- and explicitly enable video-only output BEFORE querying/setting format and codec.
    load_video_render_preset(proj)
    pcall(function() proj:SetCurrentRenderMode(1) end)
    local ok_rs_call, ok_rs_res = pcall(function()
        return proj:SetRenderSettings({ ExportVideo = true, ExportAudio = false })
    end)
    if not ok_rs_call or ok_rs_res == false then
        print("[BadWords Bridge] Warning: initial SetRenderSettings(ExportVideo=true) returned false")
    end

    local fmts = {}
    pcall(function() fmts = proj:GetRenderFormats() or {} end)

    -- Build ordered candidate formats: MP4 (Win/Mac/Studio) first, then QuickTime/MOV (Linux Free!), AVI, MKV
    local ordered_fmt_candidates = {}
    local seen_fmt = {}
    local function push_fmt(name, ext)
        local key = tostring(name or "") .. "|" .. tostring(ext or "")
        if not seen_fmt[key] then
            seen_fmt[key] = true
            table.insert(ordered_fmt_candidates, { name = name, ext = ext })
        end
    end

    local preferred_exts = { "mp4", "mov", "avi", "mkv" }
    for _, want_ext in ipairs(preferred_exts) do
        for k, v in pairs(fmts) do
            local ks = tostring(k):lower()
            local vs = tostring(v):lower()
            if vs == want_ext or ks == want_ext or (want_ext == "mov" and ks:find("quicktime")) then
                push_fmt(k, v)
            end
        end
    end
    for k, v in pairs(fmts) do
        local ks = tostring(k):lower()
        local vs = tostring(v):lower()
        if not ks:find("audio") and vs ~= "wav" and vs ~= "mp3" and vs ~= "aac" and vs ~= "flac" and vs ~= "aiff" and vs ~= "m4a" and vs ~= "ogg" and vs ~= "dpx" and vs ~= "exr" and vs ~= "tif" and vs ~= "tiff" and vs ~= "png" and vs ~= "jpg" and vs ~= "jpeg" then
            push_fmt(k, v)
        end
    end

    -- Collect codecs per format once
    local fmt_entries = {}
    for _, fe in ipairs(ordered_fmt_candidates) do
        local codecs = nil
        local ok_c, c_tbl = pcall(function() return proj:GetRenderCodecs(fe.ext) end)
        if ok_c and type(c_tbl) == "table" and next(c_tbl) ~= nil then
            codecs = c_tbl
        else
            ok_c, c_tbl = pcall(function() return proj:GetRenderCodecs(fe.name) end)
            if ok_c and type(c_tbl) == "table" and next(c_tbl) ~= nil then
                codecs = c_tbl
            end
        end
        if codecs then
            table.insert(fmt_entries, { fe = fe, codecs = codecs })
        end
    end

    -- Preferred codecs evaluated ACROSS ALL formats in priority order so Linux Free picks
    -- reliable intra-frame codecs (DNxHR LB / MJPEG / ProRes / CineForm) instead of deadlocking
    -- on QuickTime MPEG4 Video or exotic MP4 APV codecs.
    local preferred_codec_patterns = {
        "h264", "h%.264", "avc",
        "dnxhr_lb", "dnxhr lb",
        "mjpeg", "photojpeg", "jpeg",
        "prores422proxy", "prores.*proxy", "prores422lt",
        "cineform", "cfhd",
        "dnxhr_sq", "dnxhr sq", "dnxhr", "dnxhd",
        "gv_hq", "grass",
        "vp9", "av1", "h265", "hevc",
        "mpeg4", "mp4v"
    }

    local function is_excluded_proxy_codec(desc, cid)
        local dl = tostring(desc):lower()
        local cl = tostring(cid):lower()
        return dl:find("uncompressed") or cl:find("uncompressed")
            or dl:find("apvyuv") or cl:find("apvyuv")
            or cl:match("^apv") or dl:find("apv ")
    end

    local candidates = {}
    local seen_cand = {}
    local function push_cand(fe, desc, cid)
        for _, f_arg in ipairs({ fe.ext, fe.name }) do
            if f_arg and f_arg ~= "" then
                for _, c_arg in ipairs({ cid, desc }) do
                    if c_arg and c_arg ~= "" then
                        local k = tostring(f_arg) .. "::" .. tostring(c_arg)
                        if not seen_cand[k] then
                            seen_cand[k] = true
                            table.insert(candidates, { fmt_arg = f_arg, codec_id = c_arg, ext = fe.ext, desc = desc })
                        end
                    end
                end
            end
        end
    end

    -- Pass 0: If user requested a specific proxy codec preference, prioritize matching codecs first
    local pref_codec = tostring(preferred_codec_choice or "auto"):lower()
    if pref_codec ~= "" and pref_codec ~= "auto" then
        local user_pats = {}
        if pref_codec == "h264" then
            user_pats = { "h264", "h%.264", "avc" }
        elseif pref_codec == "h265" then
            user_pats = { "h265", "hevc" }
        elseif pref_codec == "dnxhr_lb" then
            user_pats = { "dnxhr_lb", "dnxhr lb", "dnxhrlb", "dnxhr" }
        elseif pref_codec == "prores_proxy" then
            user_pats = { "prores422proxy", "proxy", "prores422lt", "prores" }
        elseif pref_codec == "mjpeg" then
            user_pats = { "mjpeg", "photojpeg", "jpeg" }
        elseif pref_codec == "cineform" then
            user_pats = { "cineform", "cfhd" }
        else
            user_pats = { pref_codec }
        end
        for _, pat in ipairs(user_pats) do
            for _, entry in ipairs(fmt_entries) do
                for desc, cid in pairs(entry.codecs) do
                    if not is_excluded_proxy_codec(desc, cid) then
                        local d_low = tostring(desc):lower()
                        local c_low = tostring(cid):lower()
                        if c_low:find(pat) or d_low:find(pat) then
                            push_cand(entry.fe, desc, cid)
                        end
                    end
                end
            end
        end
    end

    -- Pass 1: Preferred lightweight codecs across all formats (format preference breaks ties within pattern)
    for _, pat in ipairs(preferred_codec_patterns) do
        for _, entry in ipairs(fmt_entries) do
            for desc, cid in pairs(entry.codecs) do
                if not is_excluded_proxy_codec(desc, cid) then
                    local d_low = tostring(desc):lower()
                    local c_low = tostring(cid):lower()
                    if c_low:find(pat) or d_low:find(pat) then
                        push_cand(entry.fe, desc, cid)
                    end
                end
            end
        end
    end

    -- Pass 2: Any non-uncompressed / non-APV codec across all formats
    for _, entry in ipairs(fmt_entries) do
        for desc, cid in pairs(entry.codecs) do
            if not is_excluded_proxy_codec(desc, cid) then
                push_cand(entry.fe, desc, cid)
            end
        end
    end

    -- Pass 3: Last-resort fallback
    for _, entry in ipairs(fmt_entries) do
        for desc, cid in pairs(entry.codecs) do
            push_cand(entry.fe, desc, cid)
        end
    end

    return candidates
end

local function find_rendered_proxy_file(export_path, unique_id)
    local sep_c = "/"
    local exts = { ".mp4", ".mov", ".avi", ".mkv", ".mxf" }
    for _, ext in ipairs(exts) do
        local cand = export_path .. sep_c .. unique_id .. ext
        if bmd.fileexists(cand) then
            return cand
        end
    end
    return nil
end

local function queue_and_start_video_proxy_render(proj, req)
    local export_path = (req.export_path or ""):gsub("\\", "/")
    local unique_id = req.unique_id or "BW_timeline_preview"
    local tl_name = req.timeline_name
    local proxy_w = tonumber(req.proxy_width) or 1280
    local proxy_h = tonumber(req.proxy_height) or 720
    if proxy_w < 320 or proxy_h < 180 then
        proxy_w, proxy_h = 1280, 720
    end
    local proxy_codec_pref = tostring(req.proxy_codec or "auto")

    local current_tl = resolve_and_activate_timeline(proj, tl_name)
    if not current_tl then return nil, "Timeline not found" end

    pcall(function() res_app:OpenPage("deliver") end)

    local candidates = collect_video_proxy_candidates(proj, proxy_codec_pref)
    if #candidates == 0 then
        pcall(function() res_app:OpenPage("edit") end)
        return nil, "No compatible video render format/codec found"
    end

    local skip_pairs = {}
    local skip_descs = {}
    if type(req.skip_pairs) == "table" then
        for _, sp in ipairs(req.skip_pairs) do
            skip_pairs[tostring(sp)] = true
        end
    end
    if type(req.skip_descs) == "table" then
        for _, sd in ipairs(req.skip_descs) do
            skip_descs[tostring(sd)] = true
        end
    end

    local last_err = "Failed to start video render"
    local max_attempts = 12
    local attempts = 0
    local succeeded_desc = {}
    for _, cand in ipairs(candidates) do
        local pair_key = tostring(cand.fmt_arg or "") .. "::" .. tostring(cand.codec_id or "")
        local desc_key = tostring(cand.desc or "")
        local ext_desc_key = tostring(cand.ext or cand.fmt_arg or "") .. "::" .. desc_key
        if not skip_pairs[pair_key] and not skip_descs[desc_key] and not succeeded_desc[ext_desc_key] then
            pcall(function() proj:SetCurrentRenderMode(1) end)
            pcall(function() proj:SetRenderSettings({ ExportVideo = true, ExportAudio = false }) end)
            local ok_call, ok_set = pcall(function()
                return proj:SetCurrentRenderFormatAndCodec(cand.fmt_arg, cand.codec_id)
            end)
            local format_valid = (ok_call and (ok_set == true or ok_set == 1))
            if format_valid then
                local fc_ok, cur_fc = pcall(function() return proj:GetCurrentRenderFormatAndCodec() end)
                if fc_ok and type(cur_fc) == "table" then
                    local cur_f = cur_fc.format or cur_fc.Format or ""
                    local cur_c = cur_fc.codec or cur_fc.Codec or ""
                    if is_audio_format_or_codec(cur_f, cur_c) then
                        print("[BadWords Bridge] Rejecting audio render format/codec: " .. tostring(cur_f) .. "/" .. tostring(cur_c))
                        format_valid = false
                    end
                end
            end
            if format_valid then
                attempts = attempts + 1
                succeeded_desc[ext_desc_key] = true
                for _, use_scaled in ipairs({ true, false }) do
                    local r_settings = {
                        TargetDir = export_path,
                        CustomName = unique_id,
                        ExportAudio = false, -- Video-only from Resolve; ResolveTimelineProxyWorker muxes the exact selected-tracks WAV via FFmpeg
                        ExportVideo = true,
                        SelectAllFrames = true,
                    }
                    local ok_rs_call, ok_rs_res = pcall(function() return proj:SetRenderSettings(r_settings) end)
                    if not ok_rs_call or ok_rs_res == false then
                        -- Apply critical keys individually so an unsupported optional key never aborts a valid video codec
                        ok_rs_call, ok_rs_res = pcall(function()
                            return proj:SetRenderSettings({ TargetDir = export_path, CustomName = unique_id })
                        end)
                        pcall(function() proj:SetRenderSettings({ SelectAllFrames = 1 }) end)
                        pcall(function() proj:SetRenderSettings({ ExportVideo = true }) end)
                        pcall(function() proj:SetRenderSettings({ ExportAudio = false }) end)
                    end
                    local scale_ok = true
                    if use_scaled and ok_rs_call and ok_rs_res ~= false then
                        local ok_sc_call, ok_sc_res = pcall(function()
                            return proj:SetRenderSettings({ FormatWidth = proxy_w, FormatHeight = proxy_h })
                        end)
                        if not ok_sc_call or ok_sc_res == false then
                            scale_ok = false
                        end
                    end
                    if not ok_rs_call or ok_rs_res == false then
                        last_err = "SetRenderSettings rejected video proxy settings (format=" .. tostring(cand.fmt_arg) .. ", codec=" .. tostring(cand.codec_id) .. ")"
                    elseif not scale_ok then
                        last_err = "SetRenderSettings rejected " .. tostring(proxy_w) .. "x" .. tostring(proxy_h) .. " scaling (format=" .. tostring(cand.fmt_arg) .. ", codec=" .. tostring(cand.codec_id) .. ")"
                    else
                        local fc2_ok, cur_fc2 = pcall(function() return proj:GetCurrentRenderFormatAndCodec() end)
                        local still_audio = false
                        if fc2_ok and type(cur_fc2) == "table" then
                            still_audio = is_audio_format_or_codec(cur_fc2.format or cur_fc2.Format or "", cur_fc2.codec or cur_fc2.Codec or "")
                        end
                        if still_audio then
                            last_err = "Resolve reverted render format to audio before AddRenderJob"
                        else
                            local job_id = proj:AddRenderJob()
                            if job_id and job_id ~= "" then
                                local started = false
                                local ok_s, res_s = pcall(function() return proj:StartRendering(job_id) end)
                                if ok_s and (res_s == true or res_s == 1) then
                                    started = true
                                else
                                    local ok_s2, res_s2 = pcall(function() return proj:StartRendering() end)
                                    if ok_s2 and (res_s2 == true or res_s2 == 1) then
                                        started = true
                                    end
                                end
                                if started then
                                    print("[BadWords Bridge] Video proxy started: format=" .. tostring(cand.fmt_arg) .. " codec=" .. tostring(cand.codec_id) .. " desc=" .. desc_key .. " scaled=" .. tostring(use_scaled))
                                    return {
                                        job_id = job_id,
                                        export_path = export_path,
                                        unique_id = unique_id,
                                        format = tostring(cand.fmt_arg or ""),
                                        codec = tostring(cand.codec_id or ""),
                                        desc = desc_key,
                                        ext = tostring(cand.ext or ""),
                                    }, nil
                                end
                                pcall(function() proj:DeleteRenderJob(job_id) end)
                                last_err = "Resolve refused to start video render (format=" .. tostring(cand.fmt_arg) .. ", codec=" .. tostring(cand.codec_id) .. ")"
                            else
                                last_err = "Failed to add video render job (format=" .. tostring(cand.fmt_arg) .. ", codec=" .. tostring(cand.codec_id) .. ")"
                            end
                        end
                    end
                end
                if attempts >= max_attempts then
                    break
                end
            end
        end
    end

    pcall(function() res_app:OpenPage("edit") end)
    return nil, last_err
end

handlers.StartVideoProxyRender = function(req)
    if not res_app then return { error = "Resolve API object not available" } end
    local pm = res_app:GetProjectManager()
    local proj = pm and pm:GetCurrentProject()
    if not proj then return { error = "No project open" } end

    local info, err = queue_and_start_video_proxy_render(proj, req or {})
    if not info then
        return { error = err or "Failed to start video proxy render" }
    end
    info.ok = true
    return info
end

handlers.PollVideoProxyRender = function(req)
    if not res_app then return { error = "Resolve API object not available" } end
    local pm = res_app:GetProjectManager()
    local proj = pm and pm:GetCurrentProject()
    if not proj then return { error = "No project open" } end

    local job_id = req and req.job_id
    local export_path = ((req and req.export_path) or ""):gsub("\\", "/")
    local unique_id = (req and req.unique_id) or "BW_timeline_preview"

    local status = nil
    if job_id and job_id ~= "" then
        pcall(function() status = proj:GetRenderJobStatus(job_id) end)
    end
    local in_prog = false
    pcall(function() in_prog = (proj:IsRenderingInProgress() == true or proj:IsRenderingInProgress() == 1) end)

    local s_job = ""
    local pct = 0
    if type(status) == "table" then
        s_job = tostring(status.JobStatus or status.Status or "")
        pct = tonumber(status.CompletionPercentage or 0) or 0
    end

    if s_job == "Complete" or s_job == "Completed" then
        pcall(function() if job_id then proj:DeleteRenderJob(job_id) end end)
        pcall(function() proj:SetRenderSettings({ SelectAllFrames = true }) end)
        pcall(function() res_app:OpenPage("edit") end)
        local fpath = find_rendered_proxy_file(export_path, unique_id)
        if fpath then
            return { ok = true, state = "complete", progress = 100, file_path = fpath }
        end
        return { ok = false, state = "failed", error = "Rendered proxy file not found after completion" }
    elseif s_job == "Cancelled" or s_job == "Failed" then
        pcall(function() if job_id then proj:DeleteRenderJob(job_id) end end)
        pcall(function() proj:SetRenderSettings({ SelectAllFrames = true }) end)
        pcall(function() res_app:OpenPage("edit") end)
        return { ok = false, state = "failed", error = "Render job " .. s_job }
    elseif not status and not in_prog then
        local fpath = find_rendered_proxy_file(export_path, unique_id)
        pcall(function() res_app:OpenPage("edit") end)
        if fpath then
            return { ok = true, state = "complete", progress = 100, file_path = fpath }
        end
        return { ok = false, state = "failed", error = "Render job disappeared before completing" }
    end

    return {
        ok = true,
        state = in_prog and "rendering" or (s_job ~= "" and s_job:lower() or "ready"),
        job_status = s_job,
        in_progress = in_prog,
        progress = pct,
    }
end

handlers.CancelVideoProxyRender = function(req)
    if not res_app then return { ok = true } end
    local pm = res_app:GetProjectManager()
    local proj = pm and pm:GetCurrentProject()
    if proj then
        pcall(function() proj:StopRendering() end)
        local job_id = req and req.job_id
        if job_id and job_id ~= "" then
            pcall(function() proj:DeleteRenderJob(job_id) end)
        end
        pcall(function() proj:SetRenderSettings({ SelectAllFrames = true }) end)
    end
    pcall(function() res_app:OpenPage("edit") end)
    return { ok = true }
end

handlers.RenderVideoProxy = function(req)
    if not res_app then return { error = "Resolve API object not available" } end
    local pm = res_app:GetProjectManager()
    local proj = pm and pm:GetCurrentProject()
    if not proj then return { error = "No project open" } end

    local info, err = queue_and_start_video_proxy_render(proj, req or {})
    if not info then
        return { error = err or "Failed to start video proxy render" }
    end

    local job_id = info.job_id
    local render_error = nil
    local ready_idle_ticks = 0
    local last_pct = -1
    local stall_ticks = 0
    local max_ticks = 2400 -- 600s hard cap
    local ticks = 0

    while ticks < max_ticks do
        bmd.wait(0.25)
        ticks = ticks + 1
        local status = proj:GetRenderJobStatus(job_id)
        local in_prog = false
        pcall(function() in_prog = (proj:IsRenderingInProgress() == true or proj:IsRenderingInProgress() == 1) end)

        if status then
            local s_job = status.JobStatus or status.Status or ""
            local pct = tonumber(status.CompletionPercentage or 0) or 0
            if pct > last_pct then
                last_pct = pct
                stall_ticks = 0
            else
                stall_ticks = stall_ticks + 1
            end
            if s_job == "Complete" or s_job == "Completed" then
                break
            elseif s_job == "Cancelled" or s_job == "Failed" then
                render_error = "Render job " .. s_job
                break
            elseif (s_job == "Ready" or s_job == "") and not in_prog then
                ready_idle_ticks = ready_idle_ticks + 1
                if ready_idle_ticks >= 32 then -- 8 seconds stuck in Ready -> abort cleanly, never hang!
                    render_error = "Render job stayed Ready without starting (format=" .. info.format .. ", codec=" .. info.codec .. ")"
                    break
                end
            else
                ready_idle_ticks = 0
                if in_prog and last_pct < 100 and stall_ticks >= 120 then -- 30s at identical percentage -> stalled
                    pcall(function() proj:StopRendering() end)
                    render_error = "Render job stalled at " .. tostring(last_pct) .. "% (format=" .. info.format .. ", codec=" .. info.codec .. ")"
                    break
                end
            end
        else
            break
        end
    end

    pcall(function() proj:DeleteRenderJob(job_id) end)
    pcall(function() proj:SetRenderSettings({ SelectAllFrames = true }) end)
    pcall(function() res_app:OpenPage("edit") end)

    if render_error then
        return { error = render_error }
    end

    local fpath = find_rendered_proxy_file(info.export_path, info.unique_id)
    if fpath then
        return { ok = true, file_path = fpath }
    end

    return { error = "Rendered proxy file not found" }
end

handlers.ExportTimelineDrt = function(req)
    if not res_app then return { error = "Resolve API object not available" } end
    local pm = res_app:GetProjectManager()
    local proj = pm and pm:GetCurrentProject()
    if not proj then return { error = "No project open" } end

    local tl = find_timeline_by_name(proj, req and req.timeline_name)
    if not tl then return { error = "Timeline not found" } end
    local out_path = req and req.output_path
    if not out_path or out_path == "" then return { error = "output_path missing" } end

    out_path = out_path:gsub("\\", "/")
    local export_type = res_app.EXPORT_DRT or 1
    local export_subtype = res_app.EXPORT_NONE or 0
    local ok = tl:Export(out_path, export_type, export_subtype)
    local start_f = 0
    pcall(function() start_f = tl:GetStartFrame() or 0 end)
    return { ok = (ok == true or ok == 1), start_frame = start_f }
end

handlers.ExportTimelineXml = function(req)
    if not res_app then return { error = "Resolve API object not available" } end
    local pm = res_app:GetProjectManager()
    local proj = pm and pm:GetCurrentProject()
    if not proj then return { error = "No project open" } end

    local tl = find_timeline_by_name(proj, req and req.timeline_name)
    if not tl then return { error = "Timeline not found" } end
    local out_path = req and req.output_path
    if not out_path or out_path == "" then return { error = "output_path missing" } end

    out_path = out_path:gsub("\\", "/")
    -- Export FCP XML (constant is 3 in DaVinci Resolve)
    local export_type = res_app.EXPORT_FCP_7_XML or 3
    local export_subtype = res_app.EXPORT_NONE or 0
    local ok = tl:Export(out_path, export_type, export_subtype)
    return { ok = (ok == true or ok == 1) }
end

handlers.CreateNestedTimeline = function(req)
    local app = res_app or rawget(_G, "resolve") or (bmd and bmd.scriptapp and bmd.scriptapp("Resolve"))
    if not app then return { error = "Resolve API object not available" } end
    local pm = app:GetProjectManager()
    local proj = pm and pm:GetCurrentProject()
    if not proj then return { error = "No project open" } end
    local mp = proj:GetMediaPool()
    if not mp then return { error = "MediaPool not available" } end

    local src_name = req and req.source_timeline_name
    local new_name = req and req.new_timeline_name
    if not src_name or src_name == "" then return { error = "source_timeline_name missing" } end
    if not new_name or new_name == "" then return { error = "new_timeline_name missing" } end

    -- 1. Ensure source timeline exists
    local src_tl = resolve_and_activate_timeline(proj, src_name)
    if not src_tl then return { error = "Source timeline '" .. src_name .. "' not found" } end

    -- 2. Find the MediaPoolItem representing this timeline in Media Pool
    local function find_tl_item_recursive(folder, name)
        local clips = folder:GetClipList() or {}
        for _, c in ipairs(clips) do
            local p = c:GetClipProperty() or {}
            if p["Type"] == "Timeline" and c:GetName() == name then
                return c
            end
        end
        local sub_folders = folder:GetSubFolderList() or {}
        for _, sf in ipairs(sub_folders) do
            local found = find_tl_item_recursive(sf, name)
            if found then return found end
        end
        return nil
    end

    local root = mp:GetRootFolder()
    local src_item = find_tl_item_recursive(root, src_name)
    if not src_item then
        -- Fallback: check if any clip with this name exists in root or subfolders
        local function find_any_clip(folder, name)
            local clips = folder:GetClipList() or {}
            for _, c in ipairs(clips) do
                if c:GetName() == name then return c end
            end
            local sub_folders = folder:GetSubFolderList() or {}
            for _, sf in ipairs(sub_folders) do
                local found = find_any_clip(sf, name)
                if found then return found end
            end
            return nil
        end
        src_item = find_any_clip(root, src_name)
    end

    if not src_item then
        return { error = "MediaPoolItem for timeline '" .. src_name .. "' not found in Media Pool" }
    end

    -- 3. Create empty timeline and append source timeline as single nested clip
    local new_tl = mp:CreateEmptyTimeline(new_name)
    if not new_tl then
        return { error = "CreateEmptyTimeline failed for '" .. new_name .. "'" }
    end

    proj:SetCurrentTimeline(new_tl)
    local appended = mp:AppendToTimeline({ src_item })

    local v_count = new_tl:GetTrackCount("video") or 0
    local a_count = new_tl:GetTrackCount("audio") or 0

    return {
        ok = true,
        timeline_name = new_name,
        video_tracks = v_count,
        audio_tracks = a_count
    }
end

handlers.AssembleNestedTimeline = function(req)
    local app = res_app or rawget(_G, "resolve") or (bmd and bmd.scriptapp and bmd.scriptapp("Resolve"))
    if not app then return { error = "Resolve API object not available" } end
    local pm = app:GetProjectManager()
    local proj = pm and pm:GetCurrentProject()
    if not proj then return { error = "No project open" } end
    local mp = proj:GetMediaPool()
    if not mp then return { error = "MediaPool not available" } end

    local src_name = req and req.source_timeline_name
    local new_name = req and req.new_timeline_name
    local ops = req and req.ops or {}
    if not src_name or src_name == "" then return { error = "source_timeline_name missing" } end
    if not new_name or new_name == "" then return { error = "new_timeline_name missing" } end
    if #ops == 0 then return { error = "ops array is empty" } end

    local function find_tl_item_recursive(folder, name)
        local clips = folder:GetClipList() or {}
        for _, c in ipairs(clips) do
            local p = c:GetClipProperty() or {}
            if p["Type"] == "Timeline" and c:GetName() == name then
                return c
            end
        end
        local sub_folders = folder:GetSubFolderList() or {}
        for _, sf in ipairs(sub_folders) do
            local found = find_tl_item_recursive(sf, name)
            if found then return found end
        end
        return nil
    end

    local root = mp:GetRootFolder()
    local src_item = find_tl_item_recursive(root, src_name)
    if not src_item then
        for _, c in ipairs(root:GetClipList() or {}) do
            if c:GetName() == src_name then src_item = c; break end
        end
    end

    if not src_item then
        return { error = "MediaPoolItem for timeline '" .. tostring(src_name) .. "' not found in Media Pool" }
    end

    local new_tl = mp:CreateEmptyTimeline(new_name)
    if not new_tl then
        return { error = "CreateEmptyTimeline failed for '" .. tostring(new_name) .. "'" }
    end

    proj:SetCurrentTimeline(new_tl)

    local clip_infos = {}
    for _, op in ipairs(ops) do
        local sf = math.floor(op.s or op.startFrame or 0)
        local ef = math.floor(op.e or op.endFrame or 0)
        if ef > sf then
            table.insert(clip_infos, {
                mediaPoolItem = src_item,
                startFrame = sf,
                endFrame = ef
            })
        end
    end

    if #clip_infos == 0 then
        return { error = "No valid clip segments to append" }
    end

    local appended = mp:AppendToTimeline(clip_infos)
    return {
        ok = true,
        timeline_name = new_name,
        appended_count = #clip_infos
    }
end

local function get_timeline_uid(tl)
    if not tl then return "" end
    local ok, uid = pcall(function() return tl:GetUniqueId() end)
    if ok and uid and tostring(uid) ~= "" then return tostring(uid) end
    return ""
end

local function is_same_timeline(a, b)
    if not a or not b then return false end
    if a == b then return true end
    local ua = get_timeline_uid(a)
    local ub = get_timeline_uid(b)
    if ua ~= "" and ub ~= "" then return ua == ub end
    return false
end

local function delete_uncolored_duplicate_timelines(proj, mp, keep_tl, target_name)
    if not proj or not mp or not target_name or target_name == "" then return end
    pcall(function()
        local total_tls = proj:GetTimelineCount() or 0
        local matching = {}
        for i = 1, total_tls do
            local t = proj:GetTimelineByIndex(i)
            if t and t:GetName() == target_name then
                table.insert(matching, t)
            end
        end
        if #matching <= 1 then return end
        local remaining = #matching
        -- Iterate oldest-first (1..#matching) so even if GetUniqueId() were ever unavailable,
        -- stale duplicates are removed first and the newest imported timeline survives.
        for i = 1, #matching do
            if remaining <= 1 then break end
            local t = matching[i]
            if not is_same_timeline(t, keep_tl) then
                local has_colors = false
                for _, tt in ipairs({"video", "audio"}) do
                    local tc = t:GetTrackCount(tt) or 0
                    for tr = 1, tc do
                        local items = t:GetItemListInTrack(tt, tr) or {}
                        for _, it in ipairs(items) do
                            local c = it:GetClipColor()
                            if c and c ~= "" and c ~= "None" and c ~= "null" then
                                has_colors = true
                                break
                            end
                        end
                        if has_colors then break end
                    end
                    if has_colors then break end
                end
                if not has_colors then
                    pcall(function() mp:DeleteTimelines({ t }) end)
                    remaining = remaining - 1
                end
            end
        end
    end)
end

local function do_import_timeline_file(file_path, timeline_name)
    if not res_app then return { error = "Resolve API object not available" } end
    local pm = res_app:GetProjectManager()
    local proj = pm and pm:GetCurrentProject()
    if not proj then return { error = "No project open" } end

    local mp = proj:GetMediaPool()
    if not mp then return { error = "MediaPool not available" } end

    if not file_path or file_path == "" then return { error = "file_path missing" } end
    file_path = file_path:gsub("\\", "/")

    -- Reset to root folder before import
    pcall(function()
        local rf = mp:GetRootFolder()
        if rf then mp:SetCurrentFolder(rf) end
    end)

    -- Clean up any uncolored stale duplicate with the same target name before import
    if timeline_name and timeline_name ~= "" then
        pcall(function()
            local total_tls = proj:GetTimelineCount() or 0
            for i = total_tls, 1, -1 do
                local t = proj:GetTimelineByIndex(i)
                if t and t:GetName() == timeline_name then
                    local has_colors = false
                    for _, tt in ipairs({"video", "audio"}) do
                        local tc = t:GetTrackCount(tt) or 0
                        for tr = 1, tc do
                            local items = t:GetItemListInTrack(tt, tr) or {}
                            for _, it in ipairs(items) do
                                local c = it:GetClipColor()
                                if c and c ~= "" and c ~= "None" and c ~= "null" then
                                    has_colors = true
                                    break
                                end
                            end
                            if has_colors then break end
                        end
                        if has_colors then break end
                    end
                    if not has_colors then
                        pcall(function() mp:DeleteTimelines({ t }) end)
                    end
                end
            end
        end)
    end

    local is_drt = string.lower(file_path):match("%.drt$") ~= nil
    local initial_count = proj:GetTimelineCount() or 0
    local imported = nil

    if is_drt then
        -- DRT does NOT support importOptions in Resolve API; pass only file_path ONCE
        local ok, res = pcall(function() return mp:ImportTimelineFromFile(file_path) end)
        if ok and res then imported = res end
    else
        local import_options = nil
        if timeline_name and timeline_name ~= "" then
            -- importSourceClips = true ensures DaVinci imports & links source clips so clips are never offline/red
            import_options = {
                timelineName = timeline_name,
                importSourceClips = true
            }
        end
        if import_options then
            local ok, res = pcall(function() return mp:ImportTimelineFromFile(file_path, import_options) end)
            if ok and res then imported = res end
        end
        if not imported and timeline_name and timeline_name ~= "" then
            -- Fallback 1: link against existing Media Pool clips (importSourceClips = false)
            local ok, res = pcall(function()
                return mp:ImportTimelineFromFile(file_path, { timelineName = timeline_name, importSourceClips = false })
            end)
            if ok and res then imported = res end
        end
        if not imported and timeline_name and timeline_name ~= "" then
            -- Fallback 2: timelineName only (let Resolve apply its own default source clip linking)
            local ok, res = pcall(function()
                return mp:ImportTimelineFromFile(file_path, { timelineName = timeline_name })
            end)
            if ok and res then imported = res end
        end
        local current_count = proj:GetTimelineCount() or 0
        if not imported and current_count == initial_count then
            local ok, res = pcall(function() return mp:ImportTimelineFromFile(file_path) end)
            if ok and res then imported = res end
        end
    end

    if not imported then
        local count = proj:GetTimelineCount() or 0
        if count > initial_count then
            imported = proj:GetTimelineByIndex(count)
        end
    end

    local imported_name = ""
    if imported then
        pcall(function() imported_name = imported:GetName() or "" end)
        if timeline_name and timeline_name ~= "" and imported_name ~= timeline_name then
            pcall(function()
                imported:SetName(timeline_name)
                imported_name = imported:GetName() or timeline_name
            end)
        end

        -- Set imported timeline as current active timeline
        pcall(function() proj:SetCurrentTimeline(imported) end)

        -- Clean up any uncolored duplicate timeline with the exact same name (never deleting imported)
        delete_uncolored_duplicate_timelines(proj, mp, imported, imported_name)

        -- Move imported timeline into BadWords folder
        pcall(function()
            local root = mp:GetRootFolder()
            if not root then return end
            local sub_folders = root:GetSubFolderList() or {}
            local bw_folder = nil
            for _, f in ipairs(sub_folders) do
                if f:GetName() == "BadWords" then
                    bw_folder = f
                    break
                end
            end
            if not bw_folder then
                bw_folder = mp:AddSubFolder(root, "BadWords")
            end
            if bw_folder then
                local clips = root:GetClipList() or {}
                for _, c in ipairs(clips) do
                    if c:GetName() == imported_name then
                        mp:MoveClips({c}, bw_folder)
                        break
                    end
                end
            end
        end)
    end

    return { ok = (imported ~= nil), timeline_name = imported_name }
end

handlers.ImportTimelineDrt = function(req)
    local p = req and (req.drt_path or req.file_path or req.xml_path)
    local name = req and req.timeline_name
    return do_import_timeline_file(p, name)
end

handlers.ImportTimelineXml = function(req)
    local p = req and (req.xml_path or req.file_path or req.drt_path)
    local name = req and req.timeline_name
    return do_import_timeline_file(p, name)
end

handlers.ImportTimeline = function(req)
    local p = req and (req.file_path or req.drt_path or req.xml_path)
    local name = req and req.timeline_name
    return do_import_timeline_file(p, name)
end

handlers.SetCurrentTimeline = function(req)
    if not res_app then return { error = "Resolve API object not available" } end
    local pm = res_app:GetProjectManager()
    local proj = pm and pm:GetCurrentProject()
    if not proj then return { error = "No project open" } end

    local tl_name = req and req.timeline_name
    if not tl_name or tl_name == "" then
        return { error = "Timeline name required" }
    end

    local cur = proj:GetCurrentTimeline()
    if cur and cur:GetName() == tl_name then
        local sf = tonumber(cur:GetStartFrame()) or 0
        local fps = tonumber(cur:GetSetting("timelineFrameRate")) or 24.0
        return { ok = true, timeline_name = tl_name, start_frame = sf, fps = fps }
    end

    local count = proj:GetTimelineCount() or 0
    for i = 1, count do
        local tl = proj:GetTimelineByIndex(i)
        if tl and tl:GetName() == tl_name then
            local ok = pcall(function() proj:SetCurrentTimeline(tl) end)
            if ok then
                local sf = tonumber(tl:GetStartFrame()) or 0
                local fps = tonumber(tl:GetSetting("timelineFrameRate")) or 24.0
                return { ok = true, timeline_name = tl_name, start_frame = sf, fps = fps }
            else
                return { error = "SetCurrentTimeline failed" }
            end
        end
    end
    return { error = "Timeline not found: " .. tostring(tl_name) }
end

handlers.JumpToSeconds = function(req)
    if not res_app then return { error = "Resolve API object not available" } end
    pcall(function() res_app:OpenPage("edit") end)
    local secs = tonumber(req and req.seconds) or 0

    local pm = res_app:GetProjectManager()
    local proj = pm and pm:GetCurrentProject()
    if not proj then return { error = "No project open" } end

    local tl = nil
    local curr_tl = proj:GetCurrentTimeline()
    if req and req.timeline_name and req.timeline_name ~= "" then
        if curr_tl and curr_tl:GetName() == req.timeline_name then
            tl = curr_tl
        else
            local count = proj:GetTimelineCount() or 0
            for i = 1, count do
                local t = proj:GetTimelineByIndex(i)
                if t and t:GetName() == req.timeline_name then
                    tl = t
                    pcall(function() proj:SetCurrentTimeline(tl) end)
                    break
                end
            end
        end
    end
    if not tl then tl = curr_tl end
    if not tl then return { error = "No timeline active" } end

    local fps = tonumber(req and req.fps)
    if not fps or fps <= 0 then
        fps = tonumber(tl:GetSetting("timelineFrameRate")) or tonumber(proj:GetSetting("timelineFrameRate")) or 24.0
    end
    -- INVARIANT (Point 17): Snap fractional NTSC rates to exact rationals before secs * fps.
    if math.abs(fps - 24000.0 / 1001.0) <= 0.015 then
        fps = 24000.0 / 1001.0
    elseif math.abs(fps - 30000.0 / 1001.0) <= 0.015 then
        fps = 30000.0 / 1001.0
    elseif math.abs(fps - 48000.0 / 1001.0) <= 0.015 then
        fps = 48000.0 / 1001.0
    elseif math.abs(fps - 60000.0 / 1001.0) <= 0.015 then
        fps = 60000.0 / 1001.0
    elseif math.abs(fps - 120000.0 / 1001.0) <= 0.020 then
        fps = 120000.0 / 1001.0
    end
    local start_f = tonumber(tl:GetStartFrame()) or 0
    local target_f = start_f + floor(secs * fps + 0.5)

    -- Convert frames to timecode hh:mm:ss:ff
    local fps_int = floor(fps + 0.5)
    if fps_int <= 0 then fps_int = 24 end

    local f = floor(target_f % fps_int)
    local total_sec = floor(target_f / fps_int)
    local s = total_sec % 60
    local total_m = floor(total_sec / 60)
    local m = total_m % 60
    local h = floor(total_m / 60)
    local tc = string.format("%02d:%02d:%02d:%02d", h, m, s, f)

    local set_ok = pcall(function() tl:SetCurrentTimecode(tc) end)
    return { ok = set_ok, timecode = tc, target_frame = target_f }
end

handlers.ReapplyClipColors = function(req)
    if not res_app then return { error = "Resolve API object not available" } end
    local pm = res_app:GetProjectManager()
    local proj = pm and pm:GetCurrentProject()
    if not proj then return { error = "No project open" } end

    local tl = nil
    if req and req.timeline_name and req.timeline_name ~= "" then
        local count = proj:GetTimelineCount() or 0
        for i = 1, count do
            local t = proj:GetTimelineByIndex(i)
            if t and t:GetName() == req.timeline_name then
                tl = t
                break
            end
        end
    end
    if not tl then tl = proj:GetCurrentTimeline() end
    if not tl then return { error = "No timeline active" } end

    -- Activate timeline so SetClipColor succeeds
    pcall(function() proj:SetCurrentTimeline(tl) end)

    local schedule = req and req.color_schedule or {}
    local sched = {}
    local has_any_color = false
    for _, item in ipairs(schedule) do
        local sf = tonumber(item.start_frame)
        local col = item.color
        if sf and col and col ~= "" and col ~= "null" then
            col = tostring(col)
            col = col:sub(1, 1):upper() .. col:sub(2):lower()
            sched[sf] = col
            has_any_color = true
        end
    end

    if not has_any_color then
        return { ok = true, applied = 0 }
    end

    local tl_start = tl:GetStartFrame() or 0
    local all_starts = {}
    local min_clip_start = nil

    -- Find all clip start frames and earliest clip start frame
    for _, track_type in ipairs({"video", "audio"}) do
        local count = tl:GetTrackCount(track_type) or 0
        for tr = 1, count do
            local items = tl:GetItemListInTrack(track_type, tr)
            if items then
                for _, clip in ipairs(items) do
                    local s = tonumber(clip:GetStart())
                    if s then
                        all_starts[#all_starts + 1] = s
                        if not min_clip_start or s < min_clip_start then
                            min_clip_start = s
                        end
                    end
                end
            end
        end
    end

    local candidate_offsets = { tl_start }
    if min_clip_start and min_clip_start ~= tl_start then
        candidate_offsets[#candidate_offsets + 1] = min_clip_start
    end
    if tl_start ~= 0 and min_clip_start ~= 0 then
        candidate_offsets[#candidate_offsets + 1] = 0
    end

    -- INVARIANT (Point 17): Select ONE winning base_off by maximizing exact
    -- (delta == 0) hits (preferring tl_start on tie), and narrow fuzzy tolerance
    -- to {0, -1, 1} so 2-frame normal clips adjacent to colored clips stay unpainted.
    local best_off = candidate_offsets[1]
    local best_hits = -1
    for _, off in ipairs(candidate_offsets) do
        local hits = 0
        for _, s in ipairs(all_starts) do
            if sched[s - off] then
                hits = hits + 1
            end
        end
        if hits > best_hits then
            best_hits = hits
            best_off = off
        end
    end

    local function get_color_for_start(item_start)
        local rel = item_start - best_off
        for _, delta in ipairs({0, -1, 1}) do
            local c = sched[rel + delta]
            if c then return c end
        end
        return nil
    end

    local applied_count = 0
    for _, track_type in ipairs({"video", "audio"}) do
        local count = tl:GetTrackCount(track_type) or 0
        for tr = 1, count do
            local items = tl:GetItemListInTrack(track_type, tr)
            if items then
                for _, clip in ipairs(items) do
                    local s = tonumber(clip:GetStart())
                    if s then
                        local col = get_color_for_start(s)
                        if col then
                            local ok = pcall(function() clip:SetClipColor(col) end)
                            if ok then applied_count = applied_count + 1 end
                        end
                    end
                end
            end
        end
    end

    -- Clean up any uncolored duplicate timeline with the same name (never deleting active tl)
    if req and req.timeline_name and req.timeline_name ~= "" then
        local mp = proj:GetMediaPool()
        delete_uncolored_duplicate_timelines(proj, mp, tl, req.timeline_name)
    end

    return { ok = true, applied = applied_count }
end

handlers.OpenPage = function(req)
    if not res_app then return { error = "Resolve API object not available" } end
    local p = (req and req.page_name) or "edit"
    local ok = pcall(function() res_app:OpenPage(p) end)
    return { ok = ok }
end

handlers.DeleteTimelineByName = function(req)
    if not res_app then return { error = "Resolve API object not available" } end
    local pm = res_app:GetProjectManager()
    local proj = pm and pm:GetCurrentProject()
    if not proj then return { error = "No project open" } end
    local mp = proj:GetMediaPool()
    if not mp then return { error = "MediaPool not available" } end
    local name = req and req.timeline_name
    if not name or name == "" then return { error = "timeline_name missing" } end
    local count = proj:GetTimelineCount() or 0
    for i = count, 1, -1 do
        local t = proj:GetTimelineByIndex(i)
        if t and t:GetName() == name then
            local ok = pcall(function() mp:DeleteTimelines({ t }) end)
            return { ok = ok }
        end
    end
    return { error = "Timeline not found" }
end

handlers.DeleteClipsByColor = function(req)
    if not res_app then return { error = "Resolve API object not available" } end
    local pm = res_app:GetProjectManager()
    local proj = pm and pm:GetCurrentProject()
    if not proj then return { error = "No project open" } end
    local color_name = req and req.color_name
    if not color_name or color_name == "" then return { error = "color_name missing" } end
    local new_timeline = (req and req.new_timeline == true)
    local target_tl = proj:GetCurrentTimeline()
    if not target_tl then return { error = "No active timeline" } end

    local function collect_by_color(tl)
        local found = {}
        for _, tt in ipairs({"video", "audio"}) do
            local tc = tl:GetTrackCount(tt) or 0
            for i = 1, tc do
                local track_color = ""
                pcall(function() track_color = tl:GetTrackColor(tt, i) or "" end)
                if not track_color or track_color == "" then
                    track_color = (tt == "video") and "Blue" or "Green"
                end
                local items = tl:GetItemListInTrack(tt, i) or {}
                for _, item in ipairs(items) do
                    local c = item:GetClipColor()
                    local actual_color = (c and c ~= "") and c or track_color
                    if actual_color and string.lower(actual_color) == string.lower(color_name) then
                        table.insert(found, item)
                    end
                end
            end
        end
        return found
    end

    -- Nothing to cut: report it, and don't leave an identical "- Cut X" duplicate behind
    if #collect_by_color(target_tl) == 0 then
        return { ok = true, deleted = 0, timeline_name = target_tl:GetName() }
    end

    if new_timeline then
        local base_name = target_tl:GetName() or "Timeline"
        local new_name = base_name .. " - Cut " .. color_name
        local dup_tl = nil
        pcall(function() dup_tl = target_tl:DuplicateTimeline(new_name) end)
        if not dup_tl then
            pcall(function()
                dup_tl = target_tl:DuplicateTimeline()
                if dup_tl then dup_tl:SetName(new_name) end
            end)
        end
        if dup_tl then
            target_tl = dup_tl
            pcall(function() proj:SetCurrentTimeline(target_tl) end)
        end
    end

    -- A duplicated timeline has its own items, so collect again
    local clips_to_delete = collect_by_color(target_tl)
    if #clips_to_delete == 0 then
        return { ok = true, deleted = 0, timeline_name = target_tl:GetName() }
    end

    -- pcall's first value only says "did not throw"; DeleteClips' own result is the second
    local ok, res = pcall(function() return target_tl:DeleteClips(clips_to_delete, true) end)
    if not (ok and res) then
        ok, res = pcall(function() return target_tl:DeleteClips(clips_to_delete, false) end)
    end
    if not (ok and res) then
        return { ok = false, deleted = 0, timeline_name = target_tl:GetName(),
                 error = "DaVinci Resolve refused to delete the clips" }
    end
    return { ok = true, deleted = #clips_to_delete, timeline_name = target_tl:GetName() }
end

handlers.GetTimelineStructure = function(req)
    if not res_app then return { error = "Resolve API object not available" } end
    local pm = res_app:GetProjectManager()
    local proj = pm and pm:GetCurrentProject()
    if not proj then return { error = "No project open" } end
    local tl = find_timeline_by_name(proj, req and req.timeline_name)
    if not tl then return { error = "Timeline not found" } end

    local fps = tonumber(tl:GetSetting("timelineFrameRate")) or 24.0
    local tl_start_frame = tonumber(tl:GetStartFrame()) or 0
    local tracks = {}
    for _, tt in ipairs({"video", "audio"}) do
        local tc = tl:GetTrackCount(tt) or 0
        for idx = 1, tc do
            local items = tl:GetItemListInTrack(tt, idx) or {}
            local track_clips = {}
            for _, item in ipairs(items) do
                local s = (tonumber(item:GetStart()) or 0) - tl_start_frame
                local d = tonumber(item:GetDuration()) or 0
                local lo = 0
                pcall(function() lo = tonumber(item:GetLeftOffset()) or 0 end)
                local cname = ""
                pcall(function() cname = item:GetName() or "" end)
                if not cname or cname == "" then
                    pcall(function()
                        local mpi = item:GetMediaPoolItem()
                        if mpi then
                            cname = mpi:GetName() or ""
                            if not cname or cname == "" then
                                local cp = mpi:GetClipProperty("Clip Name")
                                if cp and cp ~= "" then cname = cp end
                            end
                            if not cname or cname == "" then
                                local fp = mpi:GetClipProperty("File Name")
                                if fp and fp ~= "" then cname = fp end
                            end
                        end
                    end)
                end
                table.insert(track_clips, { start = s, duration = d, left_offset = lo, name = cname })
            end
            if #track_clips > 0 then
                table.insert(tracks, { type = tt, index = idx, clips = track_clips })
            end
        end
    end
    return { ok = true, fps = fps, start_frame = tl_start_frame, tracks = tracks }
end

handlers.Exit = function()
    return { ok = true, message = "Bridge shutting down" }, { quit = true }
end

-- ---------------------------------------------------------------------------
-- 6. Main Server Loop
-- ---------------------------------------------------------------------------
print("=======================================================")
print("[BadWords] Starting BadWords Bridge...")
print("[BadWords] Mailbox directory: " .. tostring(mailbox_dir))
print("[BadWords] Platform: " .. tostring(platform))
print("[BadWords] Bridge ready. Waiting for BadWords desktop app...")
print("=======================================================")

-- Ensure single active Bridge instance using Stop / Probe / Owner handshake (auto-subs pattern)
local bridge_instance_id = "inst_1"
pcall(function()
    local t = (os and os.time and os.time()) or 0
    local c = (os and os.clock and os.clock()) or 0
    if math and math.randomseed then
        math.randomseed(t + math.floor(c * 1000000))
        if math.random then math.random(); math.random() end
    end
    local r = (math and math.random and math.random(100000, 999999)) or 123456
    bridge_instance_id = tostring(math.floor(c * 1000)) .. "_" .. tostring(r)
end)

local my_stop_token = "stop_" .. bridge_instance_id
local my_probe_token = "probe_" .. bridge_instance_id
local startup_superseded = false

if fu then
    -- 1. Signal any older running Bridge loop to exit and probe whether one is active
    pcall(function()
        fu:SetPrefs("Global.BadWordsBridge.Stop", my_stop_token)
        fu:SetPrefs("Global.BadWordsBridge.Probe", my_probe_token)
        fu:SetPrefs("Global.BadWordsBridge.ProbeAck", "")
    end)

    -- 2. Settle window (~0.60s max) so an existing loop (polling every ~0.50s) can observe Stop / respond to ProbeAck
    local probe_seen = false
    for _ = 1, 12 do
        bmd.wait(0.05)
        local ok_p, ack_val = pcall(function() return fu:GetPrefs("Global.BadWordsBridge.ProbeAck") end)
        if ok_p and ack_val == my_probe_token then
            probe_seen = true
        end
        local ok_st, cur_st = pcall(function() return fu:GetPrefs("Global.BadWordsBridge.Stop") end)
        if ok_st and type(cur_st) == "string" and cur_st ~= "" and cur_st ~= my_stop_token then
            startup_superseded = true
            break
        end
        if probe_seen then
            break
        end
    end
    if probe_seen and not startup_superseded then
        bmd.wait(0.25)
    end

    -- 3. Claim Owner and publish startup metadata once
    if not startup_superseded then
        for _ = 1, 3 do
            local ok_s, saved_s = pcall(function()
                fu:SetPrefs("Global.BadWordsBridge.Owner", bridge_instance_id)
                fu:SetPrefs("Global.BadWordsBridge.Instance", bridge_instance_id)
                fu:SetPrefs("Global.BadWordsBridge.Status", "Online")
                fu:SetPrefs("Global.BadWordsBridge.MailboxDir", mailbox_dir)
                if type(fu.SavePrefs) == "function" then
                    return fu:SavePrefs()
                end
                if type(fu.SetData) == "function" then
                    fu:SetData("BadWordsBridge.Flush", tostring((os and os.time and os.time()) or 0))
                end
                return nil
            end)
            -- fu:SavePrefs() returns nil (not true) on success in DaVinci Resolve
            if ok_s and saved_s ~= false then break end
            bmd.wait(0.03)
        end
    end
end

-- Signal bridge status to trigger QFileSystemWatcher on BadWords app (never reads or writes legacy instance files)
local function _write_bridge_status_file(status_val)
    if not mailbox_dir or mailbox_dir == "" or mailbox_dir:find("^__") then
        return
    end
    local payload = '{"status":"' .. tostring(status_val) .. '","instance":"' .. tostring(bridge_instance_id) .. '"}'
    pcall(function()
        if bmd and bmd.createdir and not bmd.direxists(mailbox_dir) then
            bmd.createdir(mailbox_dir)
        end
        local status_path = mailbox_dir .. sep .. "bridge_status.json"
        if io and io.open then
            local f = io.open(status_path, "w")
            if f then
                f:write(payload)
                f:close()
            end
        elseif fu and type(fu.OpenFile) == "function" then
            _openfile_write_line(status_path, payload)
        end
    end)
end
if not startup_superseded then
    _write_bridge_status_file("online")
end

-- Snapshot Stop right as we enter the server loop
local stop_snapshot = my_stop_token
if fu then
    local ok_ss, ss_val = pcall(function() return fu:GetPrefs("Global.BadWordsBridge.Stop") end)
    if ok_ss and type(ss_val) == "string" and ss_val ~= "" then
        stop_snapshot = ss_val
    end
end
local last_probe_acked = ""

local function _is_instance_superseded()
    if not fu then return false, true end
    local ok_st, cur_stop = pcall(function() return fu:GetPrefs("Global.BadWordsBridge.Stop") end)
    if not ok_st then
        return false, true
    end
    local ok_ow, cur_owner = pcall(function() return fu:GetPrefs("Global.BadWordsBridge.Owner") end)
    local ok_pr, cur_probe = pcall(function() return fu:GetPrefs("Global.BadWordsBridge.Probe") end)
    if ok_pr and type(cur_probe) == "string" and cur_probe ~= "" and cur_probe ~= my_probe_token and cur_probe ~= last_probe_acked then
        last_probe_acked = cur_probe
        pcall(function() fu:SetPrefs("Global.BadWordsBridge.ProbeAck", cur_probe) end)
    end
    if type(cur_stop) == "string" and cur_stop ~= "" and cur_stop ~= stop_snapshot then
        return true, false
    end
    if ok_ow and type(cur_owner) == "string" and cur_owner ~= "" and cur_owner ~= bridge_instance_id then
        return true, false
    end
    return false, false
end

local quitServer = startup_superseded
local last_request_id = ""
local instance_check_ticks = 0
local dead_fu_checks = 0

while not quitServer do
    bmd.wait(0.025)
    instance_check_ticks = instance_check_ticks + 1
    if instance_check_ticks >= 20 then
        instance_check_ticks = 0
        local superseded, fu_dead = _is_instance_superseded()
        if superseded then
            print("[BadWords] Superseded by newer Bridge instance, exiting cleanly.")
            quitServer = true
        elseif fu_dead then
            dead_fu_checks = dead_fu_checks + 1
            if dead_fu_checks >= 4 then
                print("[BadWords] Fusion/Resolve disconnected, exiting orphaned Bridge cleanly.")
                quitServer = true
            end
        else
            dead_fu_checks = 0
        end
    end

    local active_req_file = nil
    if not quitServer then
        for _, d in ipairs(all_mailbox_dirs) do
            local cand = d .. sep .. "request.lua"
            if bmd.fileexists(cand) then
                active_req_file = cand
                break
            end
        end
        if not active_req_file and fallback_request_file and bmd.fileexists(fallback_request_file) then
            active_req_file = fallback_request_file
        end
    end

    if active_req_file then
        -- Always check if a newer Bridge instance took over or Fusion died BEFORE touching request.lua
        local superseded_now, fu_dead_now = _is_instance_superseded()
        if superseded_now then
            print("[BadWords] Superseded by newer Bridge instance before request read, exiting cleanly.")
            quitServer = true
            break
        end
        if fu_dead_now then
            dead_fu_checks = dead_fu_checks + 1
            if dead_fu_checks >= 4 then
                print("[BadWords] Fusion/Resolve unreachable on request, exiting orphaned Bridge cleanly.")
                quitServer = true
                break
            end
            bmd.wait(0.05)
        else
            dead_fu_checks = 0
        end

        local ok, req, was_consumed = false, nil, false
        for attempt = 1, 3 do
            local chunk = read_request_lua(active_req_file)
            if chunk then
                local call_ok, call_res = pcall(chunk)
                if call_ok and type(call_res) == "table" then
                    if call_res.consumed == true then
                        was_consumed = true
                        break
                    end
                    if type(call_res.id) == "string" then
                        ok = true
                        req = call_res
                        break
                    end
                end
            end
            if attempt < 3 then
                bmd.wait(0.02)
            end
        end

        if was_consumed then
            bmd.wait(0.1)
        elseif ok and type(req) == "table" and type(req.id) == "string" then
            local req_dir = _dir_of_file(active_req_file)
            if req.id == last_request_id then
                -- Request has already been processed; clean up stale file and wait for next request
                pcall(function() os.remove(active_req_file) end)
                if bmd and bmd.fileexists and bmd.fileexists(active_req_file) then
                    _openfile_write_line(active_req_file, "return { id = " .. string.format("%q", tostring(req.id)) .. ", consumed = true }")
                end
                bmd.wait(0.025)
            else
                -- Acknowledge BEFORE removing request.lua; never delete request.lua if Ack failed!
                local prev_last_id = last_request_id
                last_request_id = req.id
                local ack_ok = bridge_ack(req.id, req_dir)
                if not ack_ok then
                    last_request_id = prev_last_id
                    bmd.wait(0.05)
                else
                    bmd.wait(0.03)
                    pcall(function() os.remove(active_req_file) end)
                    if bmd and bmd.fileexists and bmd.fileexists(active_req_file) then
                        _openfile_write_line(active_req_file, "return { id = " .. string.format("%q", tostring(req.id)) .. ", consumed = true }")
                    end

                local data = json.decode(req.body)
                local result = nil
                local control = nil

                if data and data.func then
                    local handler = handlers[data.func]
                    if handler then
                        local h_ok, h_res, h_ctrl = pcall(handler, data)
                        if h_ok then
                            result = h_res or { ok = true }
                            control = h_ctrl
                        else
                            result = { error = tostring(h_res) }
                            print("[BadWords Bridge] Handler error: " .. tostring(h_res))
                        end
                    else
                        result = { error = "Unknown function: " .. tostring(data.func) }
                    end
                else
                    result = { error = "Invalid request JSON" }
                end

                bridge_respond(req.id, result, req_dir)

                if control and control.quit then
                    quitServer = true
                end
                end
            end
        end
    end
end

print("[BadWords] Bridge exited cleanly.")
