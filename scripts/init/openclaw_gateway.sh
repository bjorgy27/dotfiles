#!/usr/bin/env bash
# Runs the OpenClaw gateway in the FOREGROUND of a kitty terminal on workspace 9.
# Started at login from the hyprland.start block in ~/dotfiles/hypr/hyprland.lua.
# This replaces the systemd user service (openclaw-gateway.service, now disabled):
# same command, port and memory limit as that service file.
# If the gateway exits, the window stays open so the reason can be read.

export OPENCLAW_GATEWAY_PORT=18789
export PATH="$HOME/.local/bin:/usr/bin:/usr/local/bin:/bin:$HOME/.npm-global/bin:$HOME/bin:$HOME/.nix-profile/bin:$PATH"
cd "$HOME" || exit 1

printf '\e]2;OpenClaw Gateway\a'
/usr/bin/node --max-old-space-size=15856 \
    "$HOME/.local/lib/node_modules/openclaw/dist/index.js" gateway --port 18789
status=$?

echo
echo "OpenClaw gateway exited with status $status at $(date '+%Y-%m-%d %H:%M:%S')."
echo "Run ~/.config/scripts/init/openclaw_gateway.sh here to start it again."
exec bash -i
