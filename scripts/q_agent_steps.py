#!/usr/bin/env python3
"""q_agent_steps.py - what each running background agent is doing right now, for the panel's grey blips.

q_agents.py feeds this the running rows of agents.json; a worker thread looks each one up at most every
REFRESH seconds and q_agents.py copies the result into the row as "step" (one short line) and "stepAt"
(epoch ms of the newest source). QChatWidget.qml paints them in its silent progress blip.

Sources, read-only, no model call:
  1. the agent's own progress commentary: `openclaw gateway call chat.history` -> inFlightRun.text,
     its last paragraph (the "short update" lines agents write between tool calls)
  2. the last line of the agent's status file, when its task names one (`/tmp/<name>.status`, the
     convention Q briefs long agents with); the newer of 1 and 2 wins
  3. failing both, what kind of tool it is in (from inFlightRun.events): "running a command", ...
     never the tool's title or arguments, which carry raw command lines

Everything shown passes clean(): one line, paths cut to their basename, anything that looks like a
token, key or assignment redacted, lines that mention secrets dropped, capped at MAX_CHARS.

  q_agent_steps.py KEY [KEY...]    print what it would show for these session keys (manual check)
"""

import json
import os
import re
import stat
import subprocess
import sys
import threading
import time

REFRESH = 10            # seconds between lookups of one agent
TIMEOUT = 12            # one openclaw call
MAX_AGENTS = 6          # look up at most this many running agents per round
MAX_CHARS = 90
HISTORY_BYTES = 60000

TOOL_VERBS = [
    (re.compile(r"exec|bash|shell|process|terminal"), "running a command"),
    (re.compile(r"\bread\b|^read$|view_image|file_fetch|ls$|dir_list|memory_get"), "reading files"),
    (re.compile(r"write|edit|patch|file_write"), "editing files"),
    (re.compile(r"web_fetch|web_search|browser|websearch|webfetch"), "on the web"),
    (re.compile(r"grep|glob|search"), "searching"),
    (re.compile(r"sessions_spawn|subagents|agents_wait|sessions_yield"), "managing sub-agents"),
    (re.compile(r"sessions_history|sessions_list"), "checking sessions"),
]

_SECRET_WORD = re.compile(r"(?i)(passw|secret|token|api[_-]?key|bearer|credential|private key|authorization|cookie)")
_ASSIGN = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*=\S+")
_LONGTOK = re.compile(r"[A-Za-z0-9_\-+/=.]{24,}")
_PATH = re.compile(r"(?:~|\.{1,2})?/(?:[^\s/`'\"]+/)+([^\s/`'\"]*)")
_CODE = re.compile(r"`[^`]*`")
_STAMP = re.compile(r"^\s*(?:\[?\d{1,2}:\d{2}(?::\d{2})?\]?|\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?)\s*[-:|]?\s*")
_STATUS_REF = re.compile(r"/tmp/([A-Za-z0-9][A-Za-z0-9._-]{0,60})\.status\b")


def clean(text):
    """One safe display line, or "" when nothing safe is left."""
    if not isinstance(text, str):
        return ""
    line = " ".join(text.split())
    if not line or _SECRET_WORD.search(line):
        return ""
    line = _STAMP.sub("", line)
    line = _CODE.sub(lambda m: m.group(0) if len(m.group(0)) <= 30 and "/" not in m.group(0) and "=" not in m.group(0) else "…", line)
    line = _PATH.sub(lambda m: m.group(1) or "…", line)
    line = _ASSIGN.sub(lambda m: m.group(0).split("=", 1)[0] + "=…", line)
    line = _LONGTOK.sub(lambda m: m.group(0) if re.fullmatch(r"[A-Za-z][a-z]+(?:[-_.][A-Za-z][a-z]+)*", m.group(0)) else "…", line)
    line = line.strip(" -–—:;,")
    if len(line) > MAX_CHARS:
        cut = line[:MAX_CHARS - 1]
        sp = cut.rfind(" ")
        line = (cut[:sp] if sp > MAX_CHARS // 2 else cut).rstrip(" ,;:") + "…"
    return line


def last_paragraph(text):
    """The agent's latest progress note: the last non-empty paragraph, its last line."""
    if not isinstance(text, str):
        return ""
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    if not paras:
        return ""
    lines = [l for l in paras[-1].splitlines() if l.strip()]
    return lines[-1] if lines else ""


def tool_verb(events):
    """What kind of tool the agent is in right now, from the newest tool item event; "" when none."""
    if not isinstance(events, list):
        return ""
    for e in reversed(events):
        if not isinstance(e, dict) or e.get("stream") != "item":
            continue
        d = e.get("data")
        if not isinstance(d, dict) or d.get("kind") != "tool":
            continue
        if d.get("phase") not in ("start", "update", "running"):
            return ""                       # newest tool already ended: between steps
        name = str(d.get("name") or "").lower()
        for rx, verb in TOOL_VERBS:
            if rx.search(name):
                return verb
        return "using a tool"
    return ""


def status_name(task_text):
    """The status file a task asks its agent to keep: the /tmp/<name>.status it names most (first on a tie)."""
    if not isinstance(task_text, str):
        return ""
    counts, order = {}, []
    for m in _STATUS_REF.finditer(task_text):
        n = m.group(1)
        if n not in counts:
            order.append(n)
        counts[n] = counts.get(n, 0) + 1
    if not order:
        return ""
    return max(order, key=lambda n: (counts[n], -order.index(n)))


def read_status_line(name, not_before_ms, tmpdir="/tmp"):
    """(last line, mtime ms) of /tmp/<name>.status, only if it is our own regular file written since the run began."""
    path = os.path.join(tmpdir, name + ".status")
    try:
        st = os.lstat(path)
    except OSError:
        return "", 0
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
        return "", 0
    mtime = int(st.st_mtime * 1000)
    if not_before_ms and mtime < not_before_ms - 60000:
        return "", 0
    try:
        with open(path, "rb") as fh:
            fh.seek(max(0, st.st_size - 4096))
            tail = fh.read(4096).decode("utf-8", "replace")
    except OSError:
        return "", 0
    lines = [l for l in tail.splitlines() if l.strip()]
    return (lines[-1] if lines else ""), mtime


def history(key, openclaw, limit, max_bytes=HISTORY_BYTES):
    params = {"sessionKey": key, "limit": limit, "maxBytes": max_bytes}
    proc = subprocess.run([openclaw, "gateway", "call", "chat.history", "--json", "--params", json.dumps(params)],
                          capture_output=True, text=True, timeout=TIMEOUT)
    if proc.returncode != 0:
        raise RuntimeError("chat.history exit %d" % proc.returncode)
    data = json.loads(proc.stdout)
    if not isinstance(data, dict):
        raise ValueError("chat.history: not an object")
    return data


def first_user_text(data):
    for m in data.get("messages") or []:
        if isinstance(m, dict) and m.get("role") == "user":
            c = m.get("content")
            if isinstance(c, str):
                return c
            if isinstance(c, list):
                return "\n".join(b.get("text", "") for b in c if isinstance(b, dict) and isinstance(b.get("text"), str))
    return ""


class Agent:
    def __init__(self, key, started):
        self.key = key
        self.started = started or 0
        self.status_file = None      # None = not looked up yet, "" = task names none
        self.note, self.note_at = "", 0
        self.step, self.step_at = "", 0
        self.checked = 0.0


def pick(agent, inflight, status_line, status_at, now_ms):
    """Update agent.step from one lookup; the newer of the commentary note and the status line wins."""
    note = clean(last_paragraph((inflight or {}).get("text")))
    if note and note != agent.note:
        agent.note, agent.note_at = note, now_ms
    status_line = clean(status_line)
    cands = [(agent.note_at, agent.note), (status_at if status_line else 0, status_line)]
    at, text = max(cands, key=lambda c: c[0])
    if not text:
        verb = tool_verb((inflight or {}).get("events"))
        text, at = (verb, now_ms) if verb else ("", 0)
    agent.step, agent.step_at = text, at


class Steps(threading.Thread):
    """Background lookups; observe() and get() never block on openclaw."""

    def __init__(self, openclaw, tmpdir="/tmp"):
        super().__init__(daemon=True)
        self.openclaw = openclaw
        self.tmpdir = tmpdir
        self.lock = threading.Lock()
        self.agents = {}
        self.wake = threading.Event()
        self.err = None

    def observe(self, running):
        """running: [(sessionKey, startedAtMs)] for the agents running now."""
        with self.lock:
            keep = {}
            for key, started in running[:MAX_AGENTS]:
                a = self.agents.get(key)
                if a is None or (started and a.started and started != a.started):
                    a = Agent(key, started)
                    self.wake.set()
                keep[key] = a
            self.agents = keep

    def get(self, key):
        with self.lock:
            a = self.agents.get(key)
            return (a.step, a.step_at) if a else ("", 0)

    def lookup(self, a):
        if a.status_file is None:
            try:
                a.status_file = status_name(first_user_text(history(a.key, self.openclaw, 1000)))
            except Exception:                                      # noqa: BLE001
                a.status_file = None
        data = history(a.key, self.openclaw, 2, 30000)
        line, at = read_status_line(a.status_file, a.started, self.tmpdir) if a.status_file else ("", 0)
        pick(a, data.get("inFlightRun"), line, at, int(time.time() * 1000))

    def run(self):
        while True:
            with self.lock:
                due = [a for a in self.agents.values() if time.monotonic() - a.checked >= REFRESH]
            for a in due:
                a.checked = time.monotonic()
                try:
                    self.lookup(a)
                    self.err = None
                except Exception as exc:                           # noqa: BLE001
                    if str(exc) != self.err:
                        print("%s q_agent_steps: %s: %s" % (time.strftime("%H:%M:%S"), type(exc).__name__, exc),
                              file=sys.stderr, flush=True)
                    self.err = str(exc)
            self.wake.wait(2)
            self.wake.clear()


if __name__ == "__main__":
    import shutil
    oc = shutil.which("openclaw") or os.path.expanduser("~/.local/bin/openclaw")
    for k in sys.argv[1:]:
        ag = Agent(k, 0)
        s = Steps(oc)
        s.lookup(ag)
        print("%s | file=%s | %s" % (k[-12:], ag.status_file or "-", ag.step or "-"))
