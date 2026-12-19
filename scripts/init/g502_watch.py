#!/usr/bin/env python3
"""Keep the Logitech G502 X PLUS in HID++ host mode, forever.

Host mode is volatile (replug, reboot, sleep/resume can drop it back to the
onboard ROM profile, where G3 sends nothing). This watcher, run as the
systemd --user unit g502-host-mode.service, reapplies host mode:
  - about 1 s after udev reports a hidraw/usb add or change (replug, resume),
  - and on a cheap poll every 5 s (one 20 byte HID++ query), which also
    covers anything that switched the mode without a udev event.
Logs only when it changes something. Usage: g502_watch.py [--onboard]
(--onboard switches the mouse to onboard mode once, for testing.)
"""
import importlib.util, os, select, subprocess, sys, time

HERE = os.path.dirname(os.path.realpath(__file__))
spec = importlib.util.spec_from_file_location("g502", os.path.join(HERE, "g502_host_mode.py"))
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)

POLL = 5

def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)

def get_set(want=None):
    """Return current mode (1 onboard, 2 host), optionally setting it first."""
    dev = g.find_dev()
    if not dev:
        return None
    try:
        fd = os.open(dev, os.O_RDWR)
    except OSError as e:
        return "open-error:%s" % e.errno
    try:
        r = g.req(fd, 0, 0, b"\x81\x00")
        if not r or not r[4]:
            return None
        ob = r[4]
        if want is not None:
            g.req(fd, ob, 1, bytes([want]))
        m = g.req(fd, ob, 2)
        return m[4] if m else None
    except OSError:
        return None
    finally:
        os.close(fd)

def ensure(reason):
    mode = get_set()
    if mode == 1:
        for _ in range(3):
            mode = get_set(2)
            if mode == 2:
                break
            time.sleep(0.5)
        log("%s: onboard -> %s" % (reason, "host" if mode == 2 else "FAILED (%s)" % mode))
    return mode

def main():
    if "--onboard" in sys.argv:
        print("set onboard, mode now:", get_set(1)); return 0
    log("watcher start, mode:", {1: "onboard", 2: "host"}.get(get_set(), "absent"))
    ensure("start")
    mon = subprocess.Popen(
        ["udevadm", "monitor", "--udev", "--subsystem-match=hidraw", "--subsystem-match=usb"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
    last_poll = 0
    while True:
        ready = select.select([mon.stdout], [], [], POLL)[0]
        if ready:
            line = mon.stdout.readline()
            if not line:
                log("udevadm monitor ended; exiting for restart"); return 1
            if " add " in line or " change " in line or " bind " in line:
                # drain the burst, then give the device a moment to settle
                time.sleep(1.0)
                while select.select([mon.stdout], [], [], 0)[0]:
                    if not mon.stdout.readline():
                        break
                ensure("udev event")
                last_poll = time.time()
                continue
        if time.time() - last_poll >= POLL:
            ensure("poll")
            last_poll = time.time()

if __name__ == "__main__":
    sys.exit(main())
