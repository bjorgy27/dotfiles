#!/usr/bin/env python3
"""Plan usage for the Q panel's corner readout (Beck, 2026-12-02): Claude's or ChatGPT's, whichever Q runs on
(~/.config/q-voice/models.json, written by q-switch). ChatGPT usage comes from this machine's own Codex CLI sign-in.

Source: the same endpoint Claude Code's /usage reads (api.anthropic.com/api/oauth/usage), authenticated with
Claude Code's own OAuth token from ~/.claude/.credentials.json. The token is read here, sent only to Anthropic,
and never printed or logged. Claude Code keeps the token fresh; this script never refreshes it.

Prints one JSON line: {"ok":true,"h5":{"pct":42,"reset":"<iso>"},"week":{...},"opus":{...}|null,"at":<epoch>}
or {"ok":false,"err":"<short reason>","at":...}. Results are cached for CACHE_S seconds in ~/.cache/q-usage.json
so any number of callers costs at most one request a minute.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

CRED = os.path.expanduser("~/.claude/.credentials.json")
CACHE = os.path.expanduser("~/.cache/q-usage.json")
CACHE_S = 60
URL = "https://api.anthropic.com/api/oauth/usage"


def window(d):
    if not isinstance(d, dict) or d.get("utilization") is None:
        return None
    return {"pct": round(float(d["utilization"])), "reset": d.get("resets_at") or ""}


def fetch():
    with open(CRED) as f:
        tok = json.load(f)["claudeAiOauth"]["accessToken"]
    req = urllib.request.Request(URL, headers={
        "Authorization": "Bearer " + tok,
        "anthropic-beta": "oauth-2025-04-20",
        "Content-Type": "application/json",
        "User-Agent": "claude-cli",
    })
    with urllib.request.urlopen(req, timeout=10) as r:
        d = json.load(r)
    # model-scoped weekly limits (e.g. Fable) come only in the `limits` list
    scoped = []
    for lim in d.get("limits") or []:
        if lim.get("kind") != "weekly_scoped" or lim.get("percent") is None:
            continue
        model = ((lim.get("scope") or {}).get("model") or {}).get("display_name") or "model"
        scoped.append({"name": model, "pct": round(float(lim["percent"])), "reset": lim.get("resets_at") or ""})
    return {"ok": True, "h5": window(d.get("five_hour")), "week": window(d.get("seven_day")),
            "scoped": scoped, "at": int(time.time())}


def provider():
    try:
        with open(os.path.expanduser("~/.config/q-voice/models.json")) as f:
            return json.load(f).get("provider")
    except Exception:
        return "claude"


def fetch_openai():
    """Ask `codex app-server` for the ChatGPT plan's limits; windows up to a day count as h5, longer ones as week."""
    import select
    import subprocess
    p = subprocess.Popen([os.path.expanduser("~/.local/bin/codex"), "app-server"], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    res, buf, end = None, b"", time.time() + 15
    try:
        def send(o):
            p.stdin.write(json.dumps(o).encode() + b"\n")
            p.stdin.flush()
        send({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "q-usage", "version": "1"}}})
        while res is None and time.time() < end:
            if not select.select([p.stdout], [], [], 0.5)[0]:
                continue
            chunk = os.read(p.stdout.fileno(), 65536)
            if not chunk:
                break
            buf += chunk
            *lines, buf = buf.split(b"\n")
            for ln in lines:
                m = json.loads(ln or b"{}")
                if m.get("id") == 1:
                    send({"method": "initialized"})
                    send({"id": 2, "method": "account/rateLimits/read"})
                elif m.get("id") == 2:
                    res = m
    finally:
        p.kill()
        p.wait()
    if not res or "result" not in res:
        raise RuntimeError("codex usage unavailable")
    out = {"ok": True, "h5": None, "week": None, "scoped": [], "at": int(time.time())}
    lim = res["result"]["rateLimits"]
    for w in (lim.get("primary"), lim.get("secondary")):
        if w:
            when = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(w["resetsAt"])) if w.get("resetsAt") else ""
            out["h5" if (w.get("windowDurationMins") or 0) <= 1440 else "week"] = {"pct": round(float(w["usedPercent"])), "reset": when}
    return out


def main():
    force = "--fresh" in sys.argv
    try:
        with open(CACHE) as f:
            c = json.load(f)
        if not force and time.time() - c.get("at", 0) < CACHE_S:
            print(json.dumps(c))
            return
    except Exception:
        c = None
    try:
        out = fetch_openai() if provider() == "openai" else fetch()
    except urllib.error.HTTPError as e:
        out = {"ok": False, "err": "http %d" % e.code, "at": int(time.time())}
    except Exception as e:
        out = {"ok": False, "err": type(e).__name__, "at": int(time.time())}
    if not out["ok"] and c and c.get("ok") and time.time() - c.get("at", 0) < 900:
        c["stale"] = True          # keep showing the last good reading (dimmed) for up to 15 min
        print(json.dumps(c))
        return
    try:
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        tmp = CACHE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(out, f)
        os.replace(tmp, CACHE)
    except Exception:
        pass
    print(json.dumps(out))


if __name__ == "__main__":
    main()
