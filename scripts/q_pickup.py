"""q_pickup.py - agent pickup for the quickshell Q chat panel, driven by q_agents.py.

The panel session spawns its agents with expectsCompletionMessage false, so the
gateway never runs its own completion turn in the panel's lane. On the
claude-cli backend that turn has its tools stripped and nothing bounds it; it
has degenerated into fake tool calls and blank lines up to max_tokens and held
the panel's lane for 14 minutes. Instead, when one of those agents ends, this
starts an ordinary panel turn with full tools:

  q_agents.py poll (openclaw tasks list, already running every 2s)
       --> Pickup.tick(): panel agents that ended, not yet reported
       --> q_voice.py turn --json --pickup --text '[agent "x" finished (done); read
           its result from ... sessions_history <key>; then speak straight to Beck ...]' (prompt())
       --> the reply shows, is read aloud and lands in chat.jsonl like any typed turn

One pickup turn at a time, only while the panel is idle (the same state.json
test the panel uses before it sends, plus the turn pid files) and the desktop
is unlocked; lockdown.sh keeps no state file but always locks the desktop, so
reports wait out a lockdown and arrive after unlock. Agents spawned the default
way are left to the gateway's announce and q_inbox.py, so nothing is reported
twice. Delivered task ids live in ~/.local/state/q-voice/pickup.json: a restart
never repeats a report, and a pickup turn that died with the service runs again.

  Q_PICKUP=0                 off
  Q_PICKUP_SESSION=<key>     watch another requester session (default: the panel's)

The laptop panel holds its own conversation (laptop-voice, Q Hub session "laptop")
and has no openclaw CLI, so this machine also watches that session and runs its
pickup turn on the laptop itself, as the laptop's own hub device, over SSH: the
report lands in the laptop conversation and on the laptop's panel, never here.
State is kept apart in pickup-remote.json. Off unless both are set (q-agents.service.d/pickup-laptop.conf):

  Q_PICKUP_REMOTE_KEY=<key>  the other panel's session (agent:main:openai-user:laptop-voice)
  Q_PICKUP_REMOTE_CMD=<cmd>  how to reach it (ssh -F <conf> -o BatchMode=yes laptop)
  Q_PICKUP_REMOTE_DIR=<dir>  its scripts directory, relative to its home (.config/scripts)

Every panel workspace on either machine (<base>-<id> sessions) gets its own watcher as soon as one of its
agents shows up in the feed, and its report runs in that workspace (Q_WS). Every ending is reported once:
done, failed, timed out, stopped (unless a newer agent with the same label replaced it, or the conversation
that spawned it stopped it itself: see own_stop), lost (died at spawn, or a silent death q_agents.py found: still "running" with no run left), and a run with no activity
for STALL_MS gets one "may be stuck" report of its own. When the agent left <label>.done (workspace state/
or /tmp/q-agents) the note points Q at that file; otherwise at its session history.
"""

import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time


def _conf(path=os.environ.get("Q_CONF") or os.path.join(
        os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "q-voice/env")):
    """q_voice.py's per-machine settings, environment first. Read into a dict, not
    os.environ, so the gateway token never rides along to openclaw or the mirror."""
    conf = {}
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                conf[k.strip()] = v.split(" #", 1)[0].strip().strip('"').strip("'")
    except OSError:
        pass
    conf.update(os.environ)
    return conf


CONF = _conf()
ENABLED = CONF.get("Q_PICKUP", "1") == "1"
# the panel's session, worked out the way q_voice.py does it
PANEL_KEY = (CONF.get("Q_PICKUP_SESSION") or "agent:%s:openai-user:%s" % (
    CONF.get("Q_AGENT", "main"),
    CONF.get("Q_USER") or "%s-voice" % (CONF.get("Q_DEVICE") or socket.gethostname()))).lower()
BASE_USER = (CONF.get("Q_USER") or "%s-voice" % (CONF.get("Q_DEVICE") or socket.gethostname())).lower()
WS_FILE = os.path.expanduser("~/.local/state/q-voice/workspaces.json")   # q_voice.py ws
WS_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
RUN = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/tmp", "q-voice")
STATEF = CONF.get("Q_PICKUP_STATE") or os.path.expanduser("~/.local/state/q-voice/pickup.json")
VOICE_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "q_voice.py")
VOICE_PYTHON = CONF.get("Q_PY") or os.path.expanduser("~/.local/share/q-voice/venv/bin/python")
# What runs on the other machine: its own q_pickup.py says whether its screen is locked (its q_voice.py checks
# for a turn in flight), then its q_voice.py runs the pickup turn there. sys.argv: scripts dir, the note, workspace.
REMOTE_PY = ("import os,sys;d=os.path.expanduser(os.path.join('~',sys.argv[1]));sys.path.insert(0,d);import q_pickup as p;"
             "p.screen_locked() and sys.exit(p.BUSY_EXIT);"
             "os.environ['Q_WS']=sys.argv[3] if len(sys.argv)>3 else 'main';"
             "y=p.VOICE_PYTHON if os.access(p.VOICE_PYTHON,os.X_OK) else sys.executable;"
             "os.execv(y,[y,os.path.join(d,'q_voice.py'),'turn','--json','--pickup','--text',sys.argv[2]])")
REMOTE_BUSY_RETRY = 20     # seconds before asking a busy or locked remote panel again
SSH_FAILED = 255           # ssh's own exit code: the other machine is asleep or away

# openclaw task status -> how the note words it. Every ending is reported (Beck, 2026-12-19: "fix once and for
# all agents reporting back"); a stopped agent that a newer one of the same label replaced stays quiet, and so
# does one the spawning conversation stopped itself (own_stop).
FIRE = {"succeeded": "done", "failed": "failed", "timed_out": "timed out", "cancelled": "stopped",
        "lost": "ended with no result", "stalled": "no activity for 2 hours, may be stuck"}
STALL_MS = 2 * 60 * 60 * 1000      # a running agent silent this long gets one "may be stuck" report
START_MS = int(time.time() * 1000)  # a new watcher treats only what ended before this process as history
# ...less this grace, so an agent of a never-watched workspace that ends while the service restarts is still news
# (a watched one has its state file, which covers the gap by itself)
HISTORY_GRACE_MS = 15 * 60 * 1000
# A stop the spawning conversation ordered itself (its own `subagents cancel` naming the run, or `sessions stop`
# naming the child) stays quiet: Q already told Beck in that turn (2026-12-19: "why am I getting two agent
# responses"). Every other stop (interrupted parent turn, gateway, timeout) still reports. The proof is read from
# the parent's chat.history, which only shows a claude-cli turn's tool calls once that turn has ended, so:
STOP_RECHECK = 5           # seconds between history reads for one undecided stop
STOP_SETTLE_MS = 20 * 1000     # parent idle but nothing newer than the stop in its history yet: wait this long
STOP_UNREADABLE_MS = 3 * 60 * 1000   # history unreadable this long after the stop: report it (never guess quiet)
STOP_WAIT_MS = 30 * 60 * 1000  # parent turn still running this long after the stop: decide on what is there
HISTORY_LIMIT = 200
HISTORY_TIMEOUT = 20
DONE_DIRS = (os.path.expanduser("~/.openclaw/workspace/state"), "/tmp/q-agents")
DONE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}")
NO_ANNOUNCE = ("not_applicable", "not_required")   # spawned with expectsCompletionMessage:false
MAX_AGE_MS = 12 * 60 * 60 * 1000   # ended longer ago than this when first noticed: skipped
BATCH = 4                  # agents per pickup turn
TRIES = 5
RETRY = 60                 # seconds before a failed pickup turn goes again
TIMEOUT = 900              # a pickup turn still running after this is stopped
KEEP = 500                 # task ids remembered
BUSY_EXIT = 75             # q_voice.py --pickup found a turn already running (EX_TEMPFAIL)
STALE_STATE = 600          # a non-idle state.json this old with no q_voice.py alive is a leftover


def log(msg):
    print("%s q_pickup: %s" % (time.strftime("%H:%M:%S"), msg), file=sys.stderr, flush=True)


def as_ms(value):
    return value if isinstance(value, (int, float)) and value > 0 else None


def is_voice(pid, mark=b"q_voice"):
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as f:
            return mark in f.read()
    except (OSError, ValueError, TypeError):
        return False


def voice_pid_alive(name):
    """True if $RUN/<name> names a live q_voice.py (a recycled pid doesn't count)."""
    try:
        with open(os.path.join(RUN, name)) as f:
            return is_voice(int(f.read().strip()))
    except (OSError, ValueError):
        return False


def panel_busy():
    """A turn in flight: what the panel checks before it sends (state.json not idle),
    plus the typed-turn and SUPER+T pid files. A pickup never talks over Beck."""
    if voice_pid_alive("typed.pid") or voice_pid_alive("turn.pid"):
        return True
    try:
        with open(os.path.join(RUN, "state.json")) as f:
            st = json.load(f)
    except (OSError, ValueError):
        return False
    return st.get("state") not in ("idle", "", None) and time.time() - (st.get("ts") or 0) < STALE_STATE


def screen_locked():
    """A live hyprlock here; orphans (PPID 1) hold no lock, as in lockwatch-stream.sh."""
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open("/proc/%s/comm" % pid) as f:
                if f.read().strip() != "hyprlock":
                    continue
            with open("/proc/%s/stat" % pid) as f:
                stat = f.read()
        except OSError:
            continue
        if stat[stat.rindex(")") + 2:].split()[1] != "1":
            return True
    return False


def _clean(s, n):
    """Model-written labels go inside a bracketed note: no quotes, brackets or newlines."""
    return " ".join(str(s).replace('"', "'").replace("[", "(").replace("]", ")").split())[:n]


def done_file(t):
    """The <label>.done file this run wrote (panel agents are briefed to write one last), or None."""
    label = t.get("label") or ""
    if not DONE_NAME.fullmatch(label):
        return None
    since = (as_ms(t.get("startedAt")) or as_ms(t.get("createdAt")) or 0) / 1000 - 60
    for d in DONE_DIRS:
        path = os.path.join(d, label + ".done")
        try:
            if os.path.getmtime(path) >= since:
                return path
        except OSError:
            pass
    return None


def where(t):
    """Where the result is: the done file when there is one, the session history always."""
    path = done_file(t)
    return ("its done file %s, else sessions_history %s" % (path, t["childSessionKey"]) if path
            else "sessions_history %s" % t["childSessionKey"])


# How every note ends (Beck, 2026-12-19: "make it so its talking to me and not the agent"): Q speaks the findings
# to Beck as his answer, never about the note or how it arrived. Plain ASCII, no quotes: it rides an SSH word.
SPEAK_TO_BECK = ("then speak straight to Beck, as your answer to what he asked for, and give him the findings "
                 "themselves in one to three sentences even if he may have heard them before")
NO_META = "say nothing about this note, the pickup, the hub or how the report arrived"


def _tell(st):
    """What Q tells Beck for one ending."""
    return ("what the agent found or did" if st == "succeeded" else
            "which agent looks stuck and what it was doing" if st == "stalled" else
            "what went wrong and what state things are in")


def prompt(batch):
    """The bracketed note a pickup turn sends in the panel session."""
    def one(t):
        status = FIRE[t["status"]]
        err = _clean(t.get("error") or "", 160) if status != "done" else ""
        return '"%s" %s (%s)' % (_clean(t.get("label") or t.get("agentId") or "agent", 80),
                                 "is still running" if t["status"] == "stalled" else "finished",
                                 status + (": " + err if err else ""))
    if len(batch) == 1:
        return ("[agent %s; read its result from %s; %s: %s; %s]"
                % (one(batch[0]), where(batch[0]), SPEAK_TO_BECK, _tell(batch[0]["status"]), NO_META))
    sts = {t["status"] if t["status"] in ("succeeded", "stalled") else "failed" for t in batch}
    tells = [("for one that finished", "succeeded"), ("for one that failed, timed out, stopped or was lost", "failed"),
             ("for one still running", "stalled")]
    tell = ", ".join("%s, %s" % (w, _tell(s)) for w, s in tells if s in sts)
    return ("[agents finished: %s; read each result; %s, for each agent: %s; %s]"
            % ("; ".join("%s, from %s" % (one(t), where(t)) for t in batch), SPEAK_TO_BECK, tell, NO_META))


def emit(ev):
    """Append one panel event, like q_voice.py emit(). Best effort."""
    try:
        os.makedirs(RUN, exist_ok=True)
        with open(os.path.join(RUN, "events.jsonl"), "a") as f:
            f.write(json.dumps(dict(ev, ts=int(time.time() * 1000))) + "\n")
    except OSError:
        pass


def read_history(key):
    """The requester session's recent transcript from the gateway (chat.history, read-only):
    {"messages": [...], "active": its turn still running}, or None when it can't be read."""
    oc = shutil.which("openclaw") or os.path.expanduser("~/.local/bin/openclaw")
    try:
        proc = subprocess.run([oc, "gateway", "call", "chat.history", "--json", "--params",
                               json.dumps({"sessionKey": key, "limit": HISTORY_LIMIT})],
                              capture_output=True, text=True, timeout=HISTORY_TIMEOUT, stdin=subprocess.DEVNULL)
        d = json.loads(proc.stdout) if proc.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        d = None
    if not isinstance(d, dict) or not isinstance(d.get("messages"), list):
        return None
    info = d.get("sessionInfo") if isinstance(d.get("sessionInfo"), dict) else {}
    return {"messages": d["messages"], "active": bool(info.get("hasActiveRun") or d.get("inFlightRun"))}


def _as_json(v):
    if isinstance(v, list):    # tool result content blocks -> their text
        v = "".join(b.get("text") or "" for b in v if isinstance(b, dict))
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return None
    return v if isinstance(v, dict) else None


def ordered_stop(messages, t):
    """True if these parent messages hold a stop of this run that the parent itself ordered and that worked:
    `subagents` action cancel naming its run id (or answering killed for its session), or `sessions` action
    stop naming its session after the run started."""
    child, run = t.get("childSessionKey") or "", t.get("runId") or ""
    since = (as_ms(t.get("startedAt")) or as_ms(t.get("createdAt")) or 0) - 5000
    calls, results = [], {}
    for m in messages:
        if not isinstance(m, dict):
            continue
        ts = as_ms(m.get("timestamp")) or 0
        if m.get("role") in ("toolResult", "tool"):         # native runtime: results are their own rows
            results[m.get("toolCallId") or m.get("tool_use_id")] = (m.get("content"), m.get("isError"))
        for b in m.get("content") if isinstance(m.get("content"), list) else ():
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_result":                # claude-cli: result next to its call
                results[b.get("tool_use_id")] = (b.get("content"), b.get("is_error"))
            elif b.get("type") in ("toolcall", "toolCall", "tool_use"):
                calls.append((ts, b))
    for ts, b in calls:
        name = str(b.get("name") or "").rsplit("__", 1)[-1]
        a = b.get("arguments") if b.get("arguments") is not None else b.get("input")
        a = _as_json(a) if not isinstance(a, dict) else a
        if not a or name not in ("subagents", "sessions"):
            continue
        content, is_err = results.get(b.get("id"), (None, None))
        res = _as_json(content) or {}
        if is_err or res.get("killed") is False or res.get("found") is False or res.get("status") == "error" \
                or res.get("ok") is False or res.get("error") and not res.get("killed"):
            continue                                   # the stop did not take: whatever ended the run, report it
        if name == "subagents" and a.get("action") == "cancel":
            if run and a.get("runId") == run:
                return True
            if child and res.get("sessionKey") == child and res.get("killed") is True and ts >= since:
                return True
        elif name == "sessions" and a.get("action") == "stop":
            if child and a.get("sessionKey") == child and ts >= since and (
                    not a.get("runId") or not run or a.get("runId") == run):
                return True
    return False


class Pickup:
    """tick() runs once per q_agents.py poll and never blocks, so there's no loop of its own.

    pickup.json: {"seen": [taskId, ...], "inflight": {"ids": [...], "pid": n} or null}.
    An id is seen once its turn exits 0 (or is given up on). A turn that outlived a
    restart is waited out and counted; one that died with the service runs again."""

    def __init__(self, key=None, statef=None, remote=None, ws="main"):
        # key: the requester session watched. remote: argv prefix (ssh ...) when that panel is another machine.
        # ws: the panel workspace that session belongs to; its pickup turn runs there (Q_WS), whatever is on screen
        self.key, self.statef, self.remote, self.ws = (key or PANEL_KEY).lower(), statef or STATEF, remote, ws
        self.seen, self.inflight, self.first = [], None, True
        try:
            with open(self.statef) as f:
                d = json.load(f)
            self.seen, self.inflight, self.first = list(d.get("seen") or []), d.get("inflight"), False
        except (OSError, ValueError):
            pass
        self.seen_set = set(self.seen)
        self.proc, self.batch, self.started = None, [], 0.0
        self.outlived = False      # the inflight turn from before a restart is still going
        self.tries, self.retry_at = {}, {}
        self.stops, self.stop_check = {}, {}   # stopped run -> own_stop's verdict / next history read
        self.quieted = False       # finished() marked an ordered stop read: tick() saves
        self.waiting = ""          # why ready reports are held; logged once per change

    def save(self):
        os.makedirs(os.path.dirname(self.statef), exist_ok=True)
        tmp = self.statef + ".tmp.%d" % os.getpid()
        with open(tmp, "w") as f:
            json.dump({"seen": self.seen[-KEEP:], "inflight": self.inflight}, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.statef)

    def mark(self, ids):
        for i in ids:
            if i not in self.seen_set:
                self.seen.append(i)
                self.seen_set.add(i)
            self.tries.pop(i, None)
            self.retry_at.pop(i, None)
            self.stops.pop(i, None)
            self.stop_check.pop(i, None)

    def own_stop(self, tid, t, now_ms):
        """Did this conversation stop the run itself? True (quiet: Q told Beck in that turn), False (report),
        None (not yet known: its turn is still running, or its history hasn't caught up). Never guesses quiet."""
        if tid in self.stops:
            return self.stops[tid]
        mono = time.monotonic()
        if self.stop_check.get(tid, 0) > mono:
            return None
        self.stop_check[tid] = mono + STOP_RECHECK
        since = now_ms - (as_ms(t.get("endedAt")) or now_ms)
        h = read_history(self.key)
        if h is None:
            if since < STOP_UNREADABLE_MS:
                return None
            log("can't read %s history, reporting the stop of %s" % (self.key, _clean(t.get("label") or tid, 40)))
            verdict = False
        elif ordered_stop(h["messages"], t):
            verdict = True
        elif since < STOP_WAIT_MS and h["active"]:
            return None                # a claude-cli turn's tool calls only show once it has ended
        elif since < STOP_SETTLE_MS and max([as_ms(m.get("timestamp")) or 0 for m in h["messages"]
                                             if isinstance(m, dict)] or [0]) < (as_ms(t.get("endedAt")) or 0):
            return None                # nothing newer than the stop in its history yet
        else:
            verdict = False
        self.stops[tid] = verdict
        return verdict

    def finished(self, tasks, now_ms=None):
        """The panel's no-announce agent runs that ended (or went silent) and weren't reported, oldest first."""
        now_ms = now_ms or int(time.time() * 1000)
        mine = [t for t in tasks if (t.get("requesterSessionKey") or "").lower() == self.key
                and t.get("childSessionKey") and t.get("deliveryStatus") in NO_ANNOUNCE]
        newest = {}                # label -> latest spawn time in this conversation
        for t in mine:
            lab = t.get("label") or ""
            newest[lab] = max(newest.get(lab, 0), as_ms(t.get("createdAt")) or 0)
        out = []
        for t in mine:
            tid, st = t.get("taskId") or t.get("runId"), t.get("status")
            if not tid:
                continue
            if st in FIRE:
                if (st == "cancelled" and t.get("label")
                        and newest.get(t["label"], 0) > (as_ms(t.get("createdAt")) or 0)):
                    continue       # stopped and replaced by a fresh spawn of the same name: that one reports
                if tid in self.seen_set:
                    continue
                old = self.first and (as_ms(t.get("endedAt")) or 0) < START_MS - HISTORY_GRACE_MS
                if st == "cancelled" and not old:     # (history a new watcher marks read needs no verdict)
                    own = self.own_stop(tid, t, now_ms)
                    if own is None:
                        continue   # asked again next poll
                    if own:
                        self.mark([tid])
                        self.quieted = True
                        log("%s was stopped by %s itself, not reported" % (_clean(t.get("label") or tid, 40), self.key))
                        continue
                out.append((tid, t))
            elif st == "running":
                quiet = as_ms(t.get("lastEventAt")) or as_ms(t.get("startedAt")) or as_ms(t.get("createdAt"))
                sid = tid + "#stall"
                if quiet and now_ms - quiet > STALL_MS and sid not in self.seen_set:
                    out.append((sid, dict(t, status="stalled", endedAt=quiet)))
        out.sort(key=lambda p: as_ms(p[1].get("endedAt")) or 0)
        return out

    def tick(self, tasks, now_ms):
        if self.proc is not None:
            rc = self.proc.poll()
            if rc is None:
                if time.monotonic() - self.started > TIMEOUT:
                    log("pickup turn still running after %ds, stopping it" % TIMEOUT)
                    self.proc.terminate()       # q_voice.py winds down as on Esc; reaped next poll
                    self.started = time.monotonic()
                return
            self.reap(rc)
        elif self.inflight:
            if is_voice(self.inflight.get("pid"), b"--pickup"):
                self.outlived = True
                return
            if self.outlived:
                self.mark(self.inflight.get("ids") or [])
            self.inflight, self.outlived = None, False
            self.save()

        fresh = self.finished(tasks, now_ms)
        if self.quieted:
            self.quieted = False
            self.save()
        if self.first:
            # a new watcher: what ended before this process started is history, not news. What ended since
            # (a workspace seen for the first time when its first agent finishes) is still reported.
            old = [tid for tid, t in fresh if (as_ms(t.get("endedAt")) or 0) < START_MS - HISTORY_GRACE_MS]
            self.mark(old)
            self.first = False
            self.save()
            log("watching %s, %d finished agent(s) marked read" % (self.key, len(old)))
            fresh = [(tid, t) for tid, t in fresh if tid not in self.seen_set]
            if not fresh:
                return
        stale = [tid for tid, t in fresh if now_ms - (as_ms(t.get("endedAt")) or now_ms) > MAX_AGE_MS]
        if stale:
            self.mark(stale)
            self.save()
            log("%d agent(s) ended too long ago, not reported" % len(stale))
        mono = time.monotonic()
        ready = [(tid, t) for tid, t in fresh if tid not in self.seen_set and self.retry_at.get(tid, 0) <= mono]
        if not ready:
            return
        # this desk's state says nothing about the other machine's panel: that side checks its own (exit 75)
        why = "" if self.remote else ("a turn is in flight" if panel_busy() else "the screen is locked" if screen_locked() else "")
        if why:
            if why != self.waiting:
                log("%d agent report(s) waiting: %s" % (len(ready), why))
                self.waiting = why
            return
        self.waiting = ""
        self.launch(ready[:BATCH])

    def launch(self, ready):
        python = VOICE_PYTHON if os.access(VOICE_PYTHON, os.X_OK) else sys.executable
        cmd = [python, VOICE_PY, "turn", "--json", "--pickup", "--text", prompt([t for _, t in ready])]
        if self.remote:
            # one shell word list for the far side; every piece quoted, the note included
            cmd = self.remote + [" ".join(shlex.quote(w) for w in (
                "python3", "-c", REMOTE_PY, CONF.get("Q_PICKUP_REMOTE_DIR") or ".config/scripts", cmd[-1]))]
        if self.remote:
            cmd[-1] += " " + shlex.quote(self.ws)   # the far side runs the turn in this workspace
        self.batch = [tid for tid, _ in ready]
        env = None if self.remote else dict(os.environ, Q_WS=self.ws)
        self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     start_new_session=True, env=env)
        self.started = time.monotonic()
        self.inflight = {"ids": self.batch, "pid": self.proc.pid}
        self.save()
        log("reporting %s%s" % (", ".join(_clean(t.get("label") or tid, 40) for tid, t in ready),
                                " on %s" % self.key if self.remote else ""))

    def reap(self, rc):
        ids, self.proc, self.batch, self.inflight = self.batch, None, [], None
        mono = time.monotonic()
        if rc == 0 or rc < 0:          # delivered, or stopped (Esc, SUPER+T, timeout): done either way
            self.mark(ids)
        elif rc == BUSY_EXIT:          # Beck got in first; go again once the panel is idle
            for i in ids:
                self.retry_at[i] = mono + (REMOTE_BUSY_RETRY if self.remote else 5)
        elif self.remote and rc == SSH_FAILED:
            # asleep or off the tailnet: not a failed turn, so no try is spent; the 12 h age limit ends the wait
            for i in ids:
                self.retry_at[i] = mono + RETRY
            if self.waiting != "away":
                log("%s is unreachable, %d agent report(s) waiting" % (self.key, len(ids)))
                self.waiting = "away"
        else:
            given_up = []
            for i in ids:
                self.tries[i] = self.tries.get(i, 0) + 1
                if self.tries[i] >= TRIES:
                    given_up.append(i)
                else:
                    self.retry_at[i] = mono + RETRY
            if given_up:
                self.mark(given_up)
                emit({"type": "error", "message": "couldn't fetch %d agent report(s); the results are in "
                      "the agents list" % len(given_up)})
            log("pickup turn failed (exit %d), %s" % (rc, "gave up on %d" % len(given_up) if given_up
                                                      else "retrying in %ds" % RETRY))
        self.save()


class Pickups:
    """This panel's pickup plus, when configured, the other machine's (Q_PICKUP_REMOTE_KEY / _CMD).
    Each watches one requester session with its own state file, so a report only ever goes to the
    conversation that started the agent. One failing never stops the other."""

    def __init__(self):
        self.all = [Pickup()]
        key, cmd = (CONF.get("Q_PICKUP_REMOTE_KEY") or "").lower(), shlex.split(CONF.get("Q_PICKUP_REMOTE_CMD") or "")
        if key and cmd and key != self.all[0].key:
            root, ext = os.path.splitext(STATEF)
            self.all.append(Pickup(key, root + "-remote" + ext, cmd))
        for p in self.all:
            log("watching %s %s" % (p.key, "over ssh" if p.remote else "here"))
        # ("local"|"remote", workspace id) -> Pickup for the extra panel workspaces (q_voice.py ws) on either machine
        self.ws = {}

    def sync_ws(self, tasks=()):
        """One Pickup per extra panel workspace, so an agent a workspace started reports there: this machine's
        workspaces.json, plus every <base>-<id> requester in the feed, for this panel and the other machine's."""
        try:
            with open(WS_FILE) as f:
                ids = [w.get("id") for w in (json.load(f).get("list") or []) if isinstance(w, dict)]
        except (OSError, ValueError, AttributeError):
            ids = []
        want = {("local", i) for i in ids if isinstance(i, str) and i != "main" and WS_ID.fullmatch(i)}
        bases = [("local", self.all[0])] + [("remote", p) for p in self.all[1:]]
        for t in tasks:
            req = (t.get("requesterSessionKey") or "").lower()
            for side, base in bases:
                if req.startswith(base.key + "-"):
                    i = req[len(base.key) + 1:]
                    if i != "main" and WS_ID.fullmatch(i):
                        want.add((side, i))
        root, ext = os.path.splitext(STATEF)
        for side, i in want:
            if (side, i) not in self.ws:
                if side == "local":
                    self.ws[(side, i)] = Pickup(self.all[0].key + "-" + i, "%s-ws-%s%s" % (root, i, ext), None, i)
                elif len(self.all) > 1:
                    far = self.all[1]
                    self.ws[(side, i)] = Pickup(far.key + "-" + i, "%s-remote-ws-%s%s" % (root, i, ext), far.remote, i)
        for k in list(self.ws):
            if k not in want and self.ws[k].proc is None:
                del self.ws[k]     # gone from both: stop watching (a running report finishes first)

    def tick(self, tasks, now_ms):
        err = None
        try:
            self.sync_ws(tasks)
        except Exception as exc:                                  # noqa: BLE001
            err = exc
        for p in self.all + list(self.ws.values()):
            try:
                p.tick(tasks, now_ms)
            except Exception as exc:                              # noqa: BLE001
                err = exc
        if err:
            raise err
