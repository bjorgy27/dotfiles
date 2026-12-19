#!/usr/bin/env python3
"""Fast path for simple kitchen light commands (Beck, 2026-11-20): q_voice.py calls handle() before a turn goes to
the gateway. A strict matcher over the whole utterance; anything unclear returns None and goes to the model as before.

Allowed lights ONLY: light.kitchen_light_counter, light.kitchen_light_internal ("kitchen" = both). Gage's bedroom
lights and fan are never touched: a command naming them is refused here, and the allowlist is checked again before
every Home Assistant call. Same token/url files as tools/ha.sh (~/.config/q-ha/{token,url}).
Q_FAST_LIGHTS=0 turns the fast path off. "it/them" follow-ups use the last light command within 10 minutes,
kept in $XDG_RUNTIME_DIR/q-voice/fastlights.json.
"""
import json
import os
import re
import time
import urllib.request

COUNTER, INTERNAL = "light.kitchen_light_counter", "light.kitchen_light_internal"
ALLOW = (COUNTER, INTERNAL)
TARGETS = {"kitchen": ALLOW, "counter": (COUNTER,), "internal": (INTERNAL,)}
NAMES = {"kitchen": ("Kitchen lights", True), "counter": ("Counter light", False), "internal": ("Kitchen ceiling light", False)}
CONTEXT_S = 600
HA_DIR = os.path.expanduser("~/.config/q-ha")
STATEF = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "q-voice", "fastlights.json")

# words that name somewhere or something we must not touch, or another room: never a fast-path match
FORBID = re.compile(r"\b(gage|gages|gage's|gauge|gauges|bedroom|bed room|closet|fan|fans)\b")
OTHER = re.compile(r"\b(living|bathroom|bath|garage|porch|outside|hall|hallway|office|desk|room|dining|"
                   r"bedside|front|back|yard|patio|basement|upstairs|downstairs|tv|monitor|rgb|led|leds|strip)\b")

_PRE = r"(?:(?:hey |ok |okay )?q )?(?:(?:please|can you|could you|would you|will you) )?"
_POST = r"(?: (?:please|now|thanks|thank you|for me|q))*"
_TGT = (r"(?:(?P<t>kitchen counter|kitchen ceiling|kitchen inside|kitchen internal|kitchen|counter|inside|internal|"
        r"ceiling|overhead|all(?: of)?(?: the)? kitchen|all(?: of)?(?: the)?) )?")
_LIGHT = r"(?:light|lights|lamp|lamps)"
_ON = r"(?P<a>on|off)"
_VERB = r"(?:turn|switch|flip|put|shut|set)"
_DET = r"(?:the |my |our )?"
_IT = r"(?P<it>it|them|that|those|these|this|em|'em)"

PATTERNS = [re.compile("^" + _PRE + p + _POST + "$") for p in (
    _VERB + " " + _ON + " " + _DET + _TGT + _LIGHT,                 # turn on the kitchen lights
    _VERB + " " + _DET + _TGT + _LIGHT + " " + _ON,                 # turn the counter light off
    _DET + _TGT + _LIGHT + " " + _ON,                               # kitchen lights on
    r"(?P<a>toggle) " + _DET + _TGT + _LIGHT,                       # toggle the counter light
    _DET + _TGT + _LIGHT + r" (?P<a>out)",                          # lights out
    r"(?P<a>kill) " + _DET + _TGT + _LIGHT,                         # kill the lights
)]
IT_PATTERNS = [re.compile("^" + _PRE + p + _POST + "$") for p in (
    _VERB + " " + _IT + " " + _ON + r"(?: again)?",                 # turn it off
    _VERB + " " + _ON + " " + _IT + r"(?: again)?",                 # switch off them
    r"(?P<a>toggle) " + _IT,
    r"(?:and |now )?" + _ON + r" again",                            # on again
)]


def norm(text):
    s = text.lower().replace("’", "'")
    s = re.sub(r"[^a-z0-9' ]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s.strip("'").replace(" 'em", " em")


def _target(t):
    if not t:
        return "kitchen"
    if any(w in t for w in ("counter",)):
        return "counter"
    if any(w in t for w in ("inside", "internal", "ceiling", "overhead")):
        return "internal"
    return "kitchen"


def _action(a):
    return {"on": "on", "off": "off", "out": "off", "kill": "off", "toggle": "toggle"}[a]


def load_ctx(now=None):
    try:
        with open(STATEF) as f:
            d = json.load(f)
        if (now or time.time()) - d.get("ts", 0) <= CONTEXT_S and d.get("target") in TARGETS:
            return d["target"]
    except (OSError, ValueError):
        pass
    return None


def save_ctx(target):
    try:
        os.makedirs(os.path.dirname(STATEF), exist_ok=True)
        tmp = STATEF + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"target": target, "ts": time.time()}, f)
        os.replace(tmp, STATEF)
    except OSError:
        pass


def match(text, ctx=None):
    """-> None (not ours: send to the gateway), ("refuse", None) or (action, target).
    ctx: the target of the last light command within CONTEXT_S, for 'turn it off'."""
    s = norm(text)
    if not s or len(s) > 80:
        return None
    lightish = re.search(r"\b" + _LIGHT + r"\b", s)
    if FORBID.search(s):
        # a light command that names Gage's room, the closet or the fan: refuse, never touch it
        if lightish or re.search(r"\b(turn|switch|toggle|flip|shut)\b", s):
            return ("refuse", None)
        return None
    if OTHER.search(s):
        return None
    for p in PATTERNS:
        m = p.match(s)
        if m:
            return (_action(m.group("a")), _target(m.group("t")))
    if ctx in TARGETS:
        for p in IT_PATTERNS:
            m = p.match(s)
            if m:
                return (_action(m.group("a")), ctx)
    return None


def _ha(method, path, body=None, timeout=3.0):
    url = open(os.path.join(HA_DIR, "url")).read().strip().rstrip("/")
    tok = open(os.path.join(HA_DIR, "token")).read().strip()
    r = urllib.request.Request(url + path, data=json.dumps(body).encode() if body is not None else None, method=method,
                               headers={"Authorization": "Bearer " + tok, "Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        return json.load(resp)


def call(action, target):
    """One service call for every entity of `target`. -> {entity: new state} (may be empty for an unchanged light)."""
    ents = [e for e in TARGETS[target] if e in ALLOW]
    if not ents or any(e not in ALLOW for e in ents):
        raise PermissionError("not on the allowed list")
    svc = {"on": "turn_on", "off": "turn_off", "toggle": "toggle"}[action]
    out = _ha("POST", f"/api/services/light/{svc}", {"entity_id": ents})
    return {s.get("entity_id"): s.get("state") for s in out if isinstance(s, dict) and s.get("entity_id") in ents}


def state(entity):
    if entity not in ALLOW:
        raise PermissionError("not on the allowed list")
    return _ha("GET", f"/api/states/{entity}")["state"]


def reply_for(action, target, states):
    name, plural = NAMES[target]
    if action == "toggle":
        vals = set(states.values())
        if len(vals) == 1:
            action = vals.pop()
        else:
            return f"{name} toggled."
    return f"{name} {action}."


def handle(text):
    """-> None (not a light command) or (reply, mood). Calls Home Assistant on a match."""
    if os.environ.get("Q_FAST_LIGHTS", "1") in ("0", "false", "off"):
        return None
    m = match(text, load_ctx())
    if m is None:
        return None
    action, target = m
    if action == "refuse":
        return ("I'm only allowed to touch the kitchen lights, not Gage's.", "shrug")
    try:
        states = call(action, target)
    except Exception:  # noqa: network, auth, HA down
        return ("Couldn't reach Home Assistant.", "shrug")
    save_ctx(target)
    return (reply_for(action, target, states), "point")
