#!/usr/bin/env python3
"""Put the Logitech G502 X PLUS into HID++ host mode (onboard profiles off).

In host mode every button reports its native HID button, which the Hyprland
binds rely on (G3/sniper = mouse:277, back thumb = mouse:275). The mode is
volatile: a reboot or replug drops the mouse back to its onboard profile, where
the flash is empty and the factory ROM profile turns that button into G-shift,
so no event reaches Hyprland. Run at login from hyprland.lua.
Usage: g502_host_mode.py [status]
"""
import glob, os, select, sys, time

def find_dev():
    for h in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        try:
            name = open(h + "/device/uevent").read()
            desc = open(h + "/device/report_descriptor", "rb").read()
        except OSError:
            continue
        if "G502 X PLUS" in name and desc[:3] == b"\x06\x00\xff":
            return "/dev/" + os.path.basename(h)
    return None

def req(fd, idx, fn, params=b""):
    msg = bytes([0x11, 0xFF, idx, (fn << 4) | 0x0A]) + params
    os.write(fd, msg + bytes(20 - len(msg)))
    end = time.time() + 1.5
    while time.time() < end:
        if not select.select([fd], [], [], 0.3)[0]:
            continue
        d = os.read(fd, 64)
        if len(d) >= 5 and d[1] == 0xFF and d[2] == idx and (d[3] & 0x0F) == 0x0A:
            return d
        if len(d) >= 5 and d[2] == 0xFF and d[3] == idx:
            return None
    return None

def main():
    for _ in range(10):  # the mouse can be slow to appear right after login
        dev = find_dev()
        if dev:
            break
        time.sleep(1)
    else:
        print("G502 X PLUS HID++ interface not found"); return 1
    fd = os.open(dev, os.O_RDWR)
    r = req(fd, 0, 0, b"\x81\x00")  # root getFeature(0x8100 onboard profiles)
    if not r or not r[4]:
        print("onboard profiles feature not found"); return 1
    ob = r[4]
    mode = req(fd, ob, 2)
    mode = mode[4] if mode else None
    if len(sys.argv) > 1 and sys.argv[1] == "status":
        print({1: "onboard", 2: "host"}.get(mode, mode)); return 0
    if mode != 2:
        req(fd, ob, 1, b"\x02")
        mode = req(fd, ob, 2)
        mode = mode[4] if mode else None
    print("host" if mode == 2 else "failed (mode %s)" % mode)
    return 0 if mode == 2 else 1

if __name__ == "__main__":
    sys.exit(main())
