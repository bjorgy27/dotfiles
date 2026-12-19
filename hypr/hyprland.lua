local mainMod = "SUPER"

-- Per-device knobs (monitors, cursor, workspace ownership) live in the
-- gitignored ~/.config/hypr/perdevice.lua; see perdevice.example.lua.
DEVICE = { mainMod = mainMod, monitor_priority = {} }

-- Catch-all: any screen perdevice.lua doesn't name gets its preferred mode.
hl.monitor({ output = "", mode = "preferred", position = "auto", scale = "auto" })

hl.config({
    general = {
        gaps_in     = 5,
        gaps_out    = 12,
        border_size = 2,
        col = {
            active_border   = { colors = { "0xFFcba6f7", "0xFF89b4fa" }, angle = 45 },
            inactive_border = "0xFF45475a",
        },
    },

    decoration = {
        rounding = 15,
        blur = {
            enabled = false,
            size    = 1,
            passes  = 1,
        },
    },

    xwayland = {
        force_zero_scaling = true,
    },

    debug = {
        damage_tracking = 0,
    },

    render = {
        cm_enabled = false,
    },

})

hl.config({
    input = {
        kb_layout  = "us",
        kb_variant = "altgr-intl",
        kb_model   = "",
        kb_options = "",
        kb_rules   = "",

        follow_mouse = 1,

        touchpad = {
            disable_while_typing = false,
            clickfinger_behavior = true,
            natural_scroll       = true,
        },
    },
})

hl.config({ animations = { enabled = true } })

hl.curve("UWU1", { type = "bezier", points = { {0.22, 1}, {0.36, 1} } })

hl.animation({ leaf = "windows",    enabled = true, speed = 5, bezier = "UWU1",    style = "slide" })
hl.animation({ leaf = "fade",       enabled = true, speed = 3, bezier = "default" })
hl.animation({ leaf = "workspaces", enabled = true, speed = 4, bezier = "UWU1",    style = "slidevert" })

-- Never idle (lock / dpms off) while any window is fullscreen, e.g. video
hl.window_rule({
    name  = "idle-inhibit-fullscreen",
    match = { class = ".*" },

    idle_inhibit = "fullscreen",
})

hl.on("hyprland.start", function()
    hl.exec_cmd("hyprpm reload -n")
    hl.exec_cmd("hypridle")
    hl.exec_cmd("QT_QPA_PLATFORMTHEME=qt6ct quickshell")
    hl.exec_cmd("~/.config/scripts/init/wallpaper.sh")
    hl.exec_cmd("~/.config/scripts/init/dark_mode.sh")
    hl.exec_cmd("nm-applet")
    -- G502 X PLUS to HID++ host mode so G3 sends mouse:277 (a reboot resets it to the onboard profile)
    hl.exec_cmd("python3 -I ~/.config/scripts/init/g502_host_mode.py")
    hl.exec_cmd("dbus-update-activation-environment --systemd WAYLAND_DISPLAY XDG_CURRENT_DESKTOP")
    -- OpenClaw gateway always runs in a visible terminal on workspace 9, never as a background service
    hl.exec_cmd("[workspace 9 silent] kitty --title 'OpenClaw Gateway' ~/.config/scripts/init/openclaw_gateway.sh")
    -- One-shot session restore saved 2026-11-22 by Q; no-op once state/session-20261122/restored exists, safe to delete
    hl.exec_cmd("/home/bonzi/.openclaw/workspace/tools/restore-session.sh")
end)

hl.env("GTK_THEME",                "Material-DeepOcean-Borderless")
hl.env("MOZ_ENABLE_WAYLAND",       "1")
hl.env("LIBVA_DRIVER_NAME",        "radeonsi")
hl.env("XDG_SESSION_TYPE",         "wayland")
hl.env("__GLX_VENDOR_LIBRARY_NAME","radeonsi")
hl.env("WLR_NO_HARDWARE_CURSORS",  "1")
hl.env("GDK_BACKEND",              "wayland,x11")
hl.env("QT_QPA_PLATFORM",          "wayland;xcb")

hl.bind(mainMod .. " + RETURN",       hl.dsp.exec_cmd("kitty"))
hl.bind(mainMod .. " + X",            hl.dsp.window.close())
hl.bind(mainMod .. " + SHIFT + X",    hl.dsp.exec_cmd("hyprctl kill"))
hl.bind(mainMod .. " + V",            hl.dsp.window.float({ action = "toggle" }))
hl.bind(mainMod .. " + Z",            hl.dsp.global("quickshell:togglePowerMenu"))
hl.bind(mainMod .. " + B",            hl.dsp.exec_cmd("firefox"))
hl.bind(mainMod .. " + D",            hl.dsp.exec_cmd("discord"))
hl.bind(mainMod .. " + F",            hl.dsp.window.fullscreen({ mode = "fullscreen" }))
hl.bind(mainMod .. " + SHIFT + F",    hl.dsp.window.fullscreen({ mode = "maximized" }))
hl.bind(mainMod .. " + Q",            hl.dsp.exec_cmd("~/.config/scripts/bar_toggle.sh"))
hl.bind(mainMod .. " + SHIFT + Q",    hl.dsp.exec_cmd("hyprctl reload"))
hl.bind(mainMod .. " + SHIFT + E",    hl.dsp.exit())
hl.bind(mainMod .. " + L",            hl.dsp.exec_cmd("~/.config/scripts/lock/lock.sh"))  -- Quickshell lock, hyprlock fallback

hl.bind(mainMod .. " + PERIOD",       hl.dsp.focus({ monitor = "+1" }))
hl.bind(mainMod .. " + COMMA",        hl.dsp.focus({ monitor = "-1" }))
hl.bind(mainMod .. " + SHIFT + PERIOD", hl.dsp.window.move({ monitor = "+1" }))
hl.bind(mainMod .. " + SHIFT + COMMA",  hl.dsp.window.move({ monitor = "-1" }))

hl.bind(mainMod .. " + code:60",      hl.dsp.exec_cmd("playerctl --player spotifyd,%any next"))
hl.bind(mainMod .. " + code:59",      hl.dsp.exec_cmd("playerctl --player spotifyd,%any previous"))
hl.bind(mainMod .. " + space",        hl.dsp.exec_cmd("playerctl --player spotifyd,%any play-pause"))

-- Keyboard media and volume keys (standard XF86Audio* keysyms, so they work
-- on any keyboard; locked = also on the lock screen). Cider shows up on MPRIS
-- as chromium.instanceN. wpctl -l 1 caps the volume at 100%.
hl.bind("XF86AudioPlay",        hl.dsp.exec_cmd("playerctl --player spotifyd,%any play-pause"), { locked = true })
hl.bind("XF86AudioPause",       hl.dsp.exec_cmd("playerctl --player spotifyd,%any play-pause"), { locked = true })
hl.bind("XF86AudioStop",        hl.dsp.exec_cmd("playerctl --player spotifyd,%any stop"),       { locked = true })
-- Next-track routes through q_voice_key.sh: with the headset connected (double press on the
-- Sonos Ace content key) it starts a voice turn instead of skipping a track. On the lock
-- screen the script only skips the track, never a voice turn.
hl.bind("XF86AudioNext",        hl.dsp.exec_cmd("~/.config/scripts/q_voice_key.sh"),            { locked = true })
hl.bind("XF86AudioPrev",        hl.dsp.exec_cmd("playerctl --player spotifyd,%any previous"),   { locked = true })
hl.bind("XF86AudioRaiseVolume", hl.dsp.exec_cmd("wpctl set-volume -l 1 @DEFAULT_AUDIO_SINK@ 2%+"), { locked = true, repeating = true })
hl.bind("XF86AudioLowerVolume", hl.dsp.exec_cmd("wpctl set-volume @DEFAULT_AUDIO_SINK@ 2%-"),      { locked = true, repeating = true })
hl.bind("XF86AudioMute",        hl.dsp.exec_cmd("wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle"),     { locked = true })

hl.bind("F12",                        hl.dsp.exec_cmd("~/.config/scripts/hyprland_capture_full.sh"))
hl.bind(mainMod .. " + F12",          hl.dsp.exec_cmd("~/.config/scripts/hyprland_capture_partial.sh"))
hl.bind("SHIFT + F12",                hl.dsp.exec_cmd("bash -c 'pgrep -x wf-recorder && bash /storage/git/dotfiles/scripts/hyprland_record_stop.sh || bash /storage/git/dotfiles/scripts/hyprland_record_full.sh'"))
hl.bind(mainMod .. " + SHIFT + F12",  hl.dsp.exec_cmd("bash -c 'pgrep -x wf-recorder && bash /storage/git/dotfiles/scripts/hyprland_record_stop.sh || bash /storage/git/dotfiles/scripts/hyprland_record_region.sh'"))

hl.bind(mainMod .. " + left",         hl.dsp.focus({ direction = "left"  }))
hl.bind(mainMod .. " + right",        hl.dsp.focus({ direction = "right" }))
hl.bind(mainMod .. " + up",           hl.dsp.focus({ direction = "up"    }))
hl.bind(mainMod .. " + down",         hl.dsp.focus({ direction = "down"  }))

-- Push-to-talk: hold F4 to unmute mic, release to mute
hl.bind("F4",                         hl.dsp.exec_cmd("pactl set-source-mute @DEFAULT_SOURCE@ 0"))
hl.bind("F4",                         hl.dsp.exec_cmd("pactl set-source-mute @DEFAULT_SOURCE@ 1"), { release = true })
hl.bind(mainMod .. " + M",            hl.dsp.exec_cmd("pactl set-source-mute @DEFAULT_SOURCE@ 0"))

hl.bind("F1",                         hl.dsp.exec_cmd("pactl set-sink-mute   @DEFAULT_SINK@ toggle"))
hl.bind("F2",                         hl.dsp.exec_cmd("pactl set-sink-volume @DEFAULT_SINK@ -5%"))
hl.bind("F3",                         hl.dsp.exec_cmd("pactl set-sink-volume @DEFAULT_SINK@ +5%"))
hl.bind(mainMod .. " + F4",           hl.dsp.exec_cmd("pactl set-source-mute @DEFAULT_SOURCE@ toggle"))

hl.bind("F5",                         hl.dsp.exec_cmd("brightnessctl set 5%-"))
hl.bind("F6",                         hl.dsp.exec_cmd("brightnessctl set 5%+"))
hl.bind("F7",                         hl.dsp.exec_cmd("brightnessctl --device='platform::kbd_backlight' set 1-"))
hl.bind("F8",                         hl.dsp.exec_cmd("brightnessctl --device='platform::kbd_backlight' set 1+"))

hl.bind(mainMod .. " + N",            hl.dsp.global("quickshell:toggleDashboard"))
hl.bind(mainMod .. " + SHIFT + N",    hl.dsp.global("quickshell:dashboardNextPreset"))
hl.bind(mainMod .. " + CTRL + N",     hl.dsp.global("quickshell:toggleDashboardFullscreen"))
hl.bind(mainMod .. " + TAB",          hl.dsp.global("quickshell:dashboardNextTab"))
hl.bind(mainMod .. " + SHIFT + TAB",  hl.dsp.global("quickshell:dashboardPrevTab"))
-- Control center (notifications + quick settings) in the pocket under the clock
hl.bind(mainMod .. " + C",            hl.dsp.global("quickshell:toggleControlCenter"))
hl.bind(mainMod .. " + SHIFT + C",    hl.dsp.global("quickshell:toggleNotifications"))

-- Voice chat with Q (scripts/q_voice.sh; needs ~/.config/q-voice/env, see q_voice.env.example)
hl.bind(mainMod .. " + T",            hl.dsp.exec_cmd("~/.config/scripts/q_voice.sh toggle"))
hl.bind("mouse:277",            hl.dsp.exec_cmd("~/.config/scripts/q_voice.sh toggle"))  -- G502 G3 button = Super T
hl.bind(mainMod .. " + SHIFT + T",    hl.dsp.exec_cmd("~/.config/scripts/q_voice.sh cancel"))
hl.bind(mainMod .. " + A",            hl.dsp.global("quickshell:toggleQChat"))
hl.bind("mouse:275",            hl.dsp.exec_cmd("~/.config/scripts/q_chat_btn.sh"))  -- G502 back thumb button = Super A (Q chat panel)
hl.bind(mainMod .. " + W",            hl.dsp.global("quickshell:toggleWallpaperSelector"))
hl.bind(mainMod .. " + SHIFT + W",    hl.dsp.exec_cmd("~/.config/scripts/wallpaper/wallpaper_shuffle.sh"))
hl.bind(mainMod .. " + R",            hl.dsp.global("quickshell:toggleAppSelector"))

hl.bind(mainMod .. " + mouse:272",    hl.dsp.window.drag(),   { mouse = true })
hl.bind(mainMod .. " + mouse:273",    hl.dsp.window.resize(), { mouse = true })

-- Personal layer shared by Beck's machines: ~/.config/hypr/personal.lua
-- (gitignored; see personal.example.lua, scripts/dotlocal.sh). Loaded before
-- perdevice.lua so a machine can still override it.
local personal = os.getenv("HOME") .. "/.config/hypr/personal.lua"
if io.open(personal, "r") then dofile(personal) end

--- Live connector name ("DP-1") of a monitor identifier, or nil when no such
--- screen is connected. "desc:<prefix>" matches the start of a screen's EDID
--- description; anything else is taken as a connector name. perdevice.lua and
--- the monitor keeper below use it, because connector names are not stable.
function DEVICE.connector(identifier)
    local description = identifier:match("^desc:%s*(.-)%s*$")
    for _, monitor in ipairs(hl.get_monitors()) do
        if description then
            if description ~= "" and (monitor.description or ""):sub(1, #description) == description then
                return monitor.name
            end
        elseif monitor.name == identifier then
            return monitor.name
        end
    end
end

-- Loaded before split-monitor-workspaces so DEVICE.monitor_priority is known.
local perdevice = os.getenv("HOME") .. "/.config/hypr/perdevice.lua"
if io.open(perdevice, "r") then dofile(perdevice) end

package.path = package.path .. ";./?.lua;./?/init.lua"
local smw = require("plugins.split-monitor-workspaces")

WORKSPACE_COUNT = 10 -- per monitor; also used by the power-off restore below


-- Monitor keeper ------------------------------------------------------------
-- Connector names (DP-1, DP-2, ...) are not stable: they swap between boots,
-- power cuts and replugs, and a panel that drops its link on DPMS off comes
-- back as a fresh hotplug. perdevice.lua names screens by description; this
-- keeps the live session matching it. After every monitor add, remove, layout
-- change and reload it re-applies a mode or position that slipped, rebuilds
-- split-monitor-workspaces' priorities from the live connectors (an absent
-- screen keeps its range reserved, so the other one never slides down into
-- 1-10), remaps when a screen holds the wrong range, moves workspaces back to
-- the screen that owns them, and points cursor.default_monitor at the right
-- connector. When everything already matches it does nothing.
local SMW_PREFIX   = "plugins.split-monitor-workspaces.lua."
local smw_globals  = require(SMW_PREFIX .. "globals")
local smw_helpers  = require(SMW_PREFIX .. "helpers")
local smw_monitors = require(SMW_PREFIX .. "monitors")

local function keeper_log(msg) print("[monitor-keeper] " .. msg) end

--- The priority table split-monitor-workspaces should have right now.
local function wanted_priorities()
    local pinned = DEVICE.monitor_priority or {}
    local want = {}
    for index, identifier in ipairs(pinned) do
        local name = DEVICE.connector(identifier)
        if name and not want[name] then
            want[name] = { value = index - 1, from_config = true }
        else
            -- placeholder: holds this range while the screen is away
            want["absent:" .. index] = { value = index - 1, from_config = true }
        end
    end
    local next_value = #pinned
    for _, p in pairs(smw_globals.monitor_priorities) do
        if p.value >= next_value then next_value = p.value + 1 end
    end
    for _, monitor in ipairs(hl.get_monitors()) do
        if not want[monitor.name] and not monitor.is_mirror then
            local old = smw_globals.monitor_priorities[monitor.name]
            if old and not old.from_config and old.value >= #pinned then
                want[monitor.name] = old
            else
                want[monitor.name] = { value = next_value, from_config = false }
                next_value = next_value + 1
            end
        end
    end
    return want
end

--- Make the plugin's priorities match the live connectors. True if changed.
local function sync_priorities()
    if #(DEVICE.monitor_priority or {}) == 0 then return false end
    local want, have = wanted_priorities(), smw_globals.monitor_priorities
    local same = true
    for name, p in pairs(want) do
        if not have[name] or have[name].value ~= p.value then same = false end
    end
    for name in pairs(have) do
        if not want[name] then same = false end
    end
    if same then return false end
    for name in pairs(have) do have[name] = nil end -- same table, the plugin holds it
    for name, p in pairs(want) do have[name] = { value = p.value, from_config = p.from_config } end
    return true
end

--- Why the workspace layout is wrong, or nil when every screen holds its own
--- range and every existing workspace of that range sits on it.
local function mapping_problem()
    for _, monitor in ipairs(hl.get_monitors()) do
        if not monitor.is_mirror then
            local list = smw_globals.monitor_workspace_map[monitor.id]
            if not list or #list == 0 then return monitor.name .. " has no range" end
            local first = tostring(smw_helpers.calc_base_index(monitor.name) + 1)
            if list[1] ~= first then
                return monitor.name .. " holds " .. list[1] .. "-" .. list[#list] .. ", should start at " .. first
            end
            for _, ws_name in ipairs(list) do
                local ws = hl.get_workspace(ws_name)
                if ws and ws.monitor and ws.monitor.name ~= monitor.name then
                    return "workspace " .. ws_name .. " is on " .. ws.monitor.name .. ", belongs to " .. monitor.name
                end
            end
        end
    end
end

local mode_attempts = {} -- connector -> re-applies since it last matched

--- Re-apply perdevice.lua's rule for any screen whose mode, position or
--- scale slipped. Two tries per screen, so a mode it can't do never loops.
local function keep_modes()
    for _, rule in ipairs(DEVICE.monitors or {}) do
        local name    = DEVICE.connector(rule.output)
        local monitor = name and hl.get_monitor(name)
        if monitor then
            local w, h, r = tostring(rule.mode or ""):match("^(%d+)x(%d+)@([%d.]+)$")
            local x, y    = tostring(rule.position or ""):match("^(-?%d+)x(-?%d+)$")
            local scale   = tonumber(rule.scale)
            local wrong   =
                (w and (monitor.width ~= tonumber(w) or monitor.height ~= tonumber(h)
                        or math.abs(monitor.refresh_rate - tonumber(r)) > 0.5))
                or (x and (monitor.x ~= tonumber(x) or monitor.y ~= tonumber(y)))
                or (scale and math.abs(monitor.scale - scale) > 0.01)
            if not wrong then
                mode_attempts[name] = nil
            elseif (mode_attempts[name] or 0) < 2 then
                mode_attempts[name] = (mode_attempts[name] or 0) + 1
                keeper_log(string.format("%s (%s) is %dx%d@%.2f at %d,%d; re-applying %s at %s",
                    name, rule.output, monitor.width, monitor.height, monitor.refresh_rate,
                    monitor.x, monitor.y, tostring(rule.mode), tostring(rule.position)))
                hl.monitor(rule)
            end
        end
    end
end

local function keep()
    if #hl.get_monitors() == 0 then return end
    keep_modes()
    if #(DEVICE.monitor_priority or {}) > 0 then
        -- New priorities alone don't force a remap: a screen leaving only swaps
        -- its connector for a placeholder, and the ranges stay where they are.
        if sync_priorities() then keeper_log("priorities follow the live connectors") end
        local problem = mapping_problem()
        if problem then
            keeper_log("remapping workspaces: " .. problem)
            smw_monitors.remap_all_monitors()
            problem = mapping_problem()
            if problem then keeper_log("still wrong after remap: " .. problem) end
        end
    end
    local cursor = DEVICE.cursor_monitor and DEVICE.connector(DEVICE.cursor_monitor)
    if cursor and hl.get_config("cursor.default_monitor") ~= cursor then
        keeper_log("cursor.default_monitor -> " .. cursor)
        hl.config({ cursor = { default_monitor = cursor } })
    end
end

-- By hand: hyprctl repl 'DEVICE.keep_monitors()'
function DEVICE.keep_monitors() keep() end

local keep_gen = 0
--- Run keep() once things settle: a wake or replug is a burst of events.
local function keep_soon(delay)
    keep_gen = keep_gen + 1
    local mine = keep_gen
    hl.timer(function()
        if mine ~= keep_gen then return end
        local ok, err = pcall(keep)
        if not ok then keeper_log("error: " .. tostring(err)) end
    end, { timeout = delay or 1500, type = "oneshot" })
end

--- Registered before smw.setup so these run before the plugin's own handlers:
--- the plugin then maps a returning screen with priorities that already
--- match the live connectors.
local function presync()
    local ok, err = pcall(sync_priorities)
    if not ok then keeper_log("error: " .. tostring(err)) end
end
hl.on("monitor.added", function(monitor)
    mode_attempts[monitor.name] = nil
    presync()
    keep_soon()
end)
hl.on("config.reloaded", function()
    presync()
    keep_soon()
end)
hl.on("monitor.removed",        function() keep_soon() end)
hl.on("monitor.layout_changed", function() keep_soon() end)
hl.on("hyprland.start",         function() keep_soon(2000) end)

smw.setup({
    workspace_count = WORKSPACE_COUNT,
    keep_focused = true,
    enable_persistent_workspaces = true,
    monitor_priority = DEVICE.monitor_priority,
})

for i = 1, smw.get_amount_of_workspaces() do
    local ws = tostring(i)
    local key = ws == "10" and "0" or ws -- workspace 10 on SUPER + 0
    -- Switch to / silently move the active window to the Nth workspace on the focused monitor
    hl.bind(mainMod .. " + " .. key,            smw.workspace(ws))
    hl.bind(mainMod .. " + SHIFT + " .. key,    smw.move_to_workspace_silent(ws))
    -- Move the active window to the Nth workspace and follow it there
    hl.bind("ALT + " .. key,                    smw.move_to_workspace(ws))
end


-- Surviving the monitors being switched off ---------------------------------
-- These panels drop the DP/HDMI link when they power down (DPMS off does it
-- too), so Hyprland sees a real hotplug disconnect: it parks the workspaces on
-- whatever output is left -- a 1080p headless fallback once both are gone --
-- and hands the ranges back out on reconnect. monitor_priority above keeps the
-- ranges themselves pinned; this puts each monitor back on the workspace it
-- was showing, so a night with the screens off leaves the session as it was.
-- Keyed by the screen's full description (make, model, serial), not its
-- connector: a screen can come back under a different DP number.
local saved_workspace = {}   -- screen -> workspace it was showing
local saved_focus            -- screen that had focus
local settled         = {}   -- last poll's reading, to spot a stable one
local absent          = {}   -- screens currently disconnected
local pause_gen, restore_gen = 0, 0
local paused = false

local function screen_key(monitor)
    local ok, description = pcall(function() return monitor.description end)
    if ok and description and description ~= "" then return description end
    return monitor.name
end

--- Position of a monitor in DEVICE.monitor_priority, by port name or by the
--- "desc:" prefix of its description. nil when the monitor isn't pinned.
local function priority_index(monitor)
    for index, identifier in ipairs(DEVICE.monitor_priority) do
        local description = identifier:match("^desc:%s*(.-)%s*$")
        if description then
            if monitor.description:sub(1, #description) == description then return index end
        elseif identifier == monitor.name then
            return index
        end
    end
end

--- Whether a workspace belongs to this monitor's own range. Anything else is a
--- workspace mid-flight between monitors, not somewhere the user put it.
local function owns_workspace(monitor, ws_name)
    local index  = priority_index(monitor)
    local number = tonumber(ws_name)
    if not index or not number then return true end -- unpinned monitor, take its word
    local first = (index - 1) * WORKSPACE_COUNT + 1
    return number >= first and number < first + WORKSPACE_COUNT
end

--- Poll rather than follow workspace.active: a disconnect drags workspaces
--- across monitors *before* monitor.removed fires, and that burst of events
--- would otherwise overwrite the state we are trying to preserve. A reading
--- only counts once it has survived two consecutive ticks, which the burst
--- never does.
hl.timer(function()
    if paused then return end
    for _, monitor in ipairs(hl.get_monitors()) do
        local ws   = hl.get_active_workspace(monitor)
        local name = ws and ws.name
        local key  = screen_key(monitor)
        -- A screen back from a disconnect shows the plugin's start workspace
        -- until restore() runs; don't let that overwrite what it was showing.
        if name and not absent[key] and owns_workspace(monitor, name) then
            if settled[key] == name then saved_workspace[key] = name end
            settled[key] = name
        end
    end
    local active = hl.get_active_monitor()
    if active then
        local key = screen_key(active)
        if settled["\0focus"] == key then saved_focus = key end
        settled["\0focus"] = key
    end
end, { timeout = 1000, type = "repeat" })

--- Stop polling for a moment: right after a disconnect every reading describes
--- the collapsed layout, not the one worth remembering.
local function pause_polling()
    paused    = true
    pause_gen = pause_gen + 1
    local mine = pause_gen
    hl.timer(function()
        if mine == pause_gen then
            paused  = false
            settled = {} -- force a fresh pair of stable readings
        end
    end, { timeout = 4000, type = "oneshot" })
end

--- Put the monitors that just came back on the workspace they left off on.
--- Only monitors that were actually absent are touched, so turning one screen
--- off for the afternoon doesn't rewind the one you kept working on.
local function restore()
    ---@type string|nil
    local focus_ws
    for _, monitor in ipairs(hl.get_monitors()) do
        local key = screen_key(monitor)
        if absent[key] then
            local want = saved_workspace[key]
            local ws   = want and hl.get_workspace(want)
            -- Skip anything split-monitor-workspaces has since reassigned
            -- elsewhere, rather than fighting it over the workspace.
            if ws and ws.monitor and ws.monitor.name == monitor.name then
                if key == saved_focus then
                    focus_ws = want -- the focused monitor goes last, see below
                else
                    monitor:set_workspace({ workspace = want })
                end
            end
            absent[key] = nil
        end
    end
    -- set_workspace leaves focus alone, so the focused monitor is restored
    -- last with focus() and the session ends up on the screen it started on.
    if focus_ws then hl.dispatch(hl.dsp.focus({ workspace = focus_ws })) end
end

hl.on("monitor.removed", function(monitor)
    absent[screen_key(monitor)] = true
    pause_polling()
end)

hl.on("monitor.added", function(monitor)
    if not absent[screen_key(monitor)] then return end
    -- Wait for the dust to settle: the second monitor usually wakes a beat
    -- after the first and split-monitor-workspaces remaps on every add, so
    -- only the last timer scheduled gets to do the restore.
    restore_gen = restore_gen + 1
    local mine = restore_gen
    hl.timer(function()
        if mine == restore_gen then restore() end
    end, { timeout = 2500, type = "oneshot" })
end)
