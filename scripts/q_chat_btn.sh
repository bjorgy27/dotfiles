#!/bin/sh
# G502 back thumb button (mouse:275) -> toggle the Q chat panel (same as Super A).
# The button fires twice per press, so ignore a second trigger within 400 ms.
stamp="${XDG_RUNTIME_DIR:-/tmp}/q_chat_btn.last"
now=$(date +%s%3N)
last=$(cat "$stamp" 2>/dev/null || echo 0)
[ $((now - last)) -lt 400 ] && exit 0
echo "$now" > "$stamp"
export HYPRLAND_INSTANCE_SIGNATURE=${HYPRLAND_INSTANCE_SIGNATURE:-$(ls -t "$XDG_RUNTIME_DIR/hypr" | head -n1)}
exec hyprctl dispatch 'hl.dsp.global("quickshell:toggleQChat")'
