-- Per-device Hyprland settings. install.sh copies this to perdevice.lua
-- (gitignored) if it doesn't exist; edit that copy. hyprland.lua loads it
-- before the workspace plugin. Same pattern as gagehauptman/dotfiles.

-- Monitor layout, one rule per output (see `hyprctl monitors`). On a desktop,
-- name screens by description ("desc:<make model>", a prefix of the
-- description), not by connector: DP numbers can swap between boots and
-- replugs. Listing the rules in DEVICE.monitors also lets hyprland.lua's
-- monitor keeper re-apply them after a wake or replug.
-- Without any, hyprland.lua's catch-all gives every screen its preferred mode.
-- DEVICE.monitors = {
--     { output = "eDP-1", mode = "preferred", position = "0x0", scale = "1" },
-- }
-- for _, rule in ipairs(DEVICE.monitors) do hl.monitor(rule) end

-- Where the cursor starts. The keeper follows DEVICE.cursor_monitor (a
-- connector or "desc:" name) once the screens exist.
-- DEVICE.cursor_monitor = "eDP-1"
-- hl.config({ cursor = { default_monitor = DEVICE.connector(DEVICE.cursor_monitor) or "eDP-1" } })

-- Workspace ownership, highest priority first: the first monitor listed gets
-- workspaces 1-10, the second 11-20, and so on. Connector or "desc:" names.
-- DEVICE.monitor_priority = { "eDP-1" }
