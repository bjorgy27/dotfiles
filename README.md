# Dotfiles

Personal Hyprland setup on Arch Linux: [quickshell](https://quickshell.outfoxxed.me/)
widget bar, Catppuccin theming, kitty, neovim, Zed, and the poll scripts that feed the
widgets. Forked from [gagehauptman/dotfiles](https://github.com/gagehauptman/dotfiles)
and kept in the same root layout, so upstream changes still cherry-pick cleanly.

Runs on two machines (a desktop and a laptop) off the same branch; everything
machine-specific is isolated in gitignored files (see [Per-machine settings](#per-machine-settings)).

## Overview

```
dotfiles/
├── autostart/      # .desktop entries linked into ~/.config/autostart
├── claude/         # Claude Code settings.json
├── home/           # ~ dotfiles (.zshrc, .bashrc, .bash_profile, .gitconfig)
├── hypr/           # Hyprland (Lua config), hyprlock, hypridle
├── kitty/          # Kitty terminal
├── nvim/           # Neovim (lazy.nvim)
├── packages/       # pacman + AUR package lists
├── quickshell/     # Bar and widgets (QML)
├── scripts/        # Capture/record, wallpaper, voice, and widget poll scripts
├── wallpapers/     # Wallpaper collection
├── xfce4/          # xfconf settings (ristretto, xsettings)
└── zed/            # Zed editor
```

`install.sh` symlinks each config folder into `~/.config` and each `home/` file into `~`.

### quickshell

The bar and its widgets, all QML: workspaces, volume, music, network manager, network and
system stats, Bluetooth, weather, an interactive radar/globe with aircraft overlay, Canvas
assignments, Bambu print progress, wallpaper selector with live preview, screen capture,
app selector, power menu, a chat panel and a voice bar. `templates/` holds the shared
widget scaffolding, `themes/` the four Catppuccin variants, `presets.json` the dashboard
layouts.

### scripts

- `polls/` - the background pollers each widget reads from (weather, radar frames,
  aircraft, CPU/temps/system, battery, network, Bluetooth, Canvas, Tessie, Bambu, updates)
- `wallpaper/` - selector and shuffler, plus the spinning-globe wallpaper generator
- `init/` - session startup (quickshell, wallpaper, dark mode), the G502 host-mode
  scripts and the OpenClaw gateway launcher
- `lock/`, `listeners/` - lock screen message and audio listener
- `hyprland_capture_*.sh`, `hyprland_record_*.sh` - screenshots and screen recording
- `q_voice.*`, `q-whisper.service.example` - local speech-to-text voice assistant plumbing
- `q_agents.py`, `q_agent_steps.py`, `q_pickup.py`, `q_inbox.py` - background agent
  status, progress blips, finished-agent pickup and unsolicited replies for the Q panel
- `q_gate.py`, `q_speech.py`, `q_fastlights.py`, `q_usage.py` - reply length/style gate,
  numerals-to-speech for TTS, the kitchen-light fast path, and the plan usage readout
- `dotlocal.sh` - syncs the untracked per-machine files between machines

## Dependencies

### Core

| Package | Description |
|---------|-------------|
| [hyprland](https://hyprland.org/) | Tiling Wayland compositor |
| [quickshell-git](https://quickshell.outfoxxed.me/) (AUR) | Qt6/QML shell toolkit |
| [hyprlock](https://github.com/hyprwm/hyprlock) | Lock screen |
| [hypridle](https://github.com/hyprwm/hypridle) | Idle daemon (lock and screen blanking) |
| [kitty](https://sw.kovidgoyal.net/kitty/) | GPU-accelerated terminal |
| [awww](https://github.com/LGFae/awww) | Wallpaper daemon |
| [sddm](https://github.com/sddm/sddm) | Display manager |

### Utilities

| Package | Description |
|---------|-------------|
| [grim](https://sr.ht/~emersion/grim/) / [slurp](https://github.com/emersion/slurp) | Screenshots and region selection |
| [wl-clipboard](https://github.com/bugaevc/wl-clipboard) | Clipboard utilities |
| [playerctl](https://github.com/altdesktop/playerctl) | Media player control |
| [brightnessctl](https://github.com/Hummer12007/brightnessctl) | Brightness control |
| [pipewire](https://pipewire.org/) + wireplumber | Audio |
| [networkmanager](https://networkmanager.dev/) / [bluez](http://www.bluez.org/) | Network and Bluetooth |
| jq, socat | Poll script plumbing |
| [tailscale](https://tailscale.com/) | Tailnet, used to reach the other machine |
| [neovim](https://neovim.io/) / [zed](https://zed.dev/) | Editors |
| texlive-basic, texlive-latexrecommended | LaTeX for coursework |

Full lists live in `packages/pacman.txt` (`pacman -Qqe`) and `packages/aur.txt`
(`pacman -Qqem`); `install.sh` installs straight from them.

## Installation

```bash
git clone https://github.com/bjorgy27/dotfiles.git ~/dotfiles
cd ~/dotfiles
./install.sh
```

`install.sh` installs both package lists (bootstrapping `yay` if missing), symlinks the
config folders and home dotfiles (backing up anything real it finds first), seeds the
gitignored machine-local files from their examples, clones Oh My Zsh and the
split-monitor-workspaces plugin, enables sddm/tailscaled/pipewire, and copies the Claude
Code settings into place.

It then prints the manual steps it deliberately won't do: API keys, `sudo tailscale up`,
the Claude Code login, monitor layout, and the radar home location. `SECRETS.md` has the
details.

### Hyprland plugins

**[split-monitor-workspaces](https://github.com/zjeffer/split-monitor-workspaces)** gives
each monitor its own workspace namespace (1-10 per monitor instead of shared global
workspaces). It's a Lua package that `hyprland.lua` requires from `hypr/plugins/`, so it
is cloned there rather than loaded through `hyprpm`; `install.sh` does this and pulls it
on later runs. Requires Hyprland >= 0.55.0 with the Lua config.

> On a Hyprland release build, check out the matching `release/0.XX.x` branch in the
> plugin repo after major Hyprland updates. Stay on `main` if you run `hyprland-git`.

## Everyday use

### Keybinds

`SUPER` is the main modifier. The full list is in `hypr/hyprland.lua`.

| Keys | Action |
|------|--------|
| `SUPER + RETURN` | Terminal (kitty) |
| `SUPER + R` | App selector |
| `SUPER + B` / `SUPER + D` | Firefox / Discord |
| `SUPER + X` | Close window (`SUPER + SHIFT + X` to kill) |
| `SUPER + V` | Toggle floating |
| `SUPER + F` / `SUPER + SHIFT + F` | Fullscreen / maximize |
| `SUPER + arrows` | Move focus |
| `SUPER + ,` / `SUPER + .` | Focus previous / next monitor (add `SHIFT` to move the window) |
| `SUPER + 1..0` | Switch workspace on this monitor |
| `SUPER + SHIFT + 1..0` / `ALT + 1..0` | Send window to workspace silently / and follow it |
| `SUPER + Q` | Toggle the bar |
| `SUPER + N` | Dashboard (`SHIFT`: next preset, `CTRL`: fullscreen) |
| `SUPER + TAB` / `SUPER + SHIFT + TAB` | Next / previous dashboard tab |
| `SUPER + C` / `SUPER + SHIFT + C` | Control center / notifications |
| `SUPER + W` / `SUPER + SHIFT + W` | Wallpaper selector / shuffle |
| `SUPER + A` | Q chat panel (also the G502 back thumb button) |
| `SUPER + T` | Start or stop a Q voice turn (also the G502 G3 button) |
| `SUPER + SHIFT + T` | Cancel the Q turn |
| `SUPER + L` | Lock |
| `SUPER + Z` | Power menu |
| `F12` / `SUPER + F12` | Screenshot: full / region |
| `SHIFT + F12` / `SUPER + SHIFT + F12` | Start or stop screen recording |
| `SUPER + SHIFT + Q` | Reload Hyprland |
| `SUPER + SHIFT + E` | Exit Hyprland |

### Q voice assistant

First-time setup on a machine (creates the venv, fetches the VAD model, writes
`~/.config/q-voice/env` from `scripts/q_voice.env.example`):

```bash
~/.config/scripts/q_voice.sh setup            # add "whisper" to also fetch the local STT model
$EDITOR ~/.config/q-voice/env                 # set Q_GATEWAY_URL and Q_GATEWAY_TOKEN
~/.config/scripts/q_voice.sh status           # checks config, venv, VAD model, whisper server, TTS
```

Day to day:

```bash
~/.config/scripts/q_voice.sh toggle           # start listening / end the turn (SUPER + T)
~/.config/scripts/q_voice.sh cancel           # stop the current turn (SUPER + SHIFT + T)
~/.config/scripts/q_voice.sh ask "question"   # typed turn from a terminal
~/.config/scripts/q_voice.sh say "text"       # speak text through the TTS chain
~/.config/scripts/q_voice.sh enroll           # list voice profiles
~/.config/scripts/q_voice.sh enroll NAME --last 3   # add the last 3 clips to NAME's profile
```

The engine has a few more subcommands that the wrapper does not forward. Run them with
the venv Python:

```bash
Q=~/.local/share/q-voice/venv/bin/python
$Q ~/.config/scripts/q_voice.py model                 # show this machine's panel model
$Q ~/.config/scripts/q_voice.py model NAME            # switch it (choices: ~/.config/q-voice/models.json)
$Q ~/.config/scripts/q_voice.py ws list               # panel workspaces: list | new NAME | rename ID NAME | switch ID | delete ID
$Q ~/.config/scripts/q_voice.py speaker-status        # voice profile per device, recent accept/refuse decisions
$Q ~/.config/scripts/q_voice.py hub-pair 12345678     # pair with the Q Hub (needs Q_HUB_URL in the env file)
python3 ~/.config/scripts/q_usage.py                  # plan usage as one JSON line (cached 60 s)
```

Settings worth knowing (all in `~/.config/q-voice/env` unless noted):

- `Q_HUB_URL` - set it to relay turns through the Q Hub; unset talks to the gateway directly
- `Q_FAST_LIGHTS=0` - turn off the kitchen-light fast path
- `Q_GATE_LIMIT` / `Q_GATE_CEILING` - reply length limit and hard cap in characters
  (defaults 250 and 1200); gate decisions are logged to `~/.local/state/q-voice/gate.jsonl`
- `agentBlips` in `quickshell/local.js` - seconds between agent-progress updates in the
  chat panel, `0` turns them off

### OpenClaw gateway (desktop)

The gateway runs in a visible kitty window on workspace 9, started at login by
`hyprland.lua`, not as a systemd service. If it exits the window stays open with the exit
status. To start it again by hand:

```bash
~/.config/scripts/init/openclaw_gateway.sh
```

### Logitech G502 X PLUS

The G3 and back thumb binds need the mouse in HID++ host mode, which a reboot or replug
resets. `hyprland.lua` sets it at login; the watcher keeps it set.

```bash
python3 ~/.config/scripts/init/g502_host_mode.py          # switch to host mode now
python3 ~/.config/scripts/init/g502_host_mode.py status   # show the current mode
python3 ~/.config/scripts/init/g502_watch.py --onboard    # back to the onboard profile once (testing)
```

To run the watcher as a user service, save this as
`~/.config/systemd/user/g502-host-mode.service` and enable it:

```ini
[Unit]
Description=Keep Logitech G502 X PLUS in HID++ host mode (G3 = mouse:277)
After=default.target

[Service]
Type=simple
ExecStart=/usr/bin/python3 -I -u %h/.config/scripts/init/g502_watch.py
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now g502-host-mode.service
```

### Keeping the two machines in step

Tracked files go through GitHub on the `beck` branch:

```bash
cd ~/dotfiles
git status -sb                      # what changed here
git add -A && git commit -m "..."   # check `git status` first for stray files
git push origin beck

# on the other machine
cd ~/dotfiles
git pull --rebase origin beck       # commit or stash local changes first
```

`~/.config` holds symlinks into this repo, so a pull takes effect right away: quickshell
reloads changed QML by itself, and `SUPER + SHIFT + Q` reloads Hyprland.

Untracked per-machine files (listed in `scripts/dotlocal.manifest`) go through
`dotlocal.sh` instead:

```bash
~/.config/scripts/dotlocal.sh status          # compare the store with the live files
~/.config/scripts/dotlocal.sh capture         # live -> store, after editing a live file
~/.config/scripts/dotlocal.sh -n sync HOST    # dry run: pull then push, newer copy wins
~/.config/scripts/dotlocal.sh sync HOST
~/.config/scripts/dotlocal.sh apply           # store -> live on this machine
```

### Tests

```bash
cd ~/dotfiles/scripts
python3 -m unittest test_q_speech test_q_agent_steps
```

## Per-machine settings

Both machines run the same branch, so anything that differs is gitignored and seeded from
an example file:

| File | Holds |
|------|-------|
| `hypr/perdevice.lua` | Monitors (by connector or `desc:` name), cursor monitor, workspace priority (see `perdevice.example.lua`) |
| `quickshell/local.js` | Radar home location, voice headset, theme flavor, lion portrait, agent blips (see `local.example.js`) |
| `quickshell/presets.local.json` | Dashboard layout for this machine |

`perdevice.lua` matters most on multi-monitor setups: without `DEVICE.monitor_priority`
the plugin hands out workspace ranges in the order monitors *connect*, so whichever screen
wakes first after being powered off takes over workspaces 1-10. `hyprland.lua` also
remembers what each monitor was showing and restores it when the monitor returns, since
powering a monitor off drops its link and reads to the compositor as an unplug.

## Deliberately not tracked

- `~/.config/canvas.key`, `~/.config/tessie.key`, `~/.config/bambu.conf` - API tokens and
  the printer's LAN credentials (see `SECRETS.md`)
- `~/.claude/.credentials.json`, session history, caches - machine-local, re-auth instead
- `hypr/plugins/` - re-cloned by `install.sh` instead of vendoring nested git history
- Machine-local config and generated wallpaper/build artifacts (see `.gitignore`)

## Upstream

`upstream` points at [gagehauptman/dotfiles](https://github.com/gagehauptman/dotfiles),
where this started. The `beck` branch carries the changes from here; pull upstream work
in selectively rather than merging wholesale, since the quickshell side has diverged.
