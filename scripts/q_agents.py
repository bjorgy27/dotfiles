#!/usr/bin/env python3
"""q_agents.py - background-agent feed for the quickshell Q chat panel.

Polls the gateway session list (`openclaw gateway call sessions.list`) and writes the panel's
agent list to $XDG_RUNTIME_DIR/q-voice/agents.json:

  openclaw tasks --> group by childSessionKey --> one row per agent session,
       showing its latest run, with earlier runs collapsed into row["runs"]

QChatWidget.qml watches that file, so the write is atomic (temp + os.replace)
and only happens when the content actually changed. A failing, hanging or
junk-returning openclaw leaves the previous file untouched.

  q_agents.py                 poll forever (installed as q-agents.service)
  q_agents.py --once          one pass, then exit
  q_agents.py --interval 5    poll every 5s instead of 2s

Only the machine running the gateway has the openclaw CLI. Q_AGENTS_MIRROR, if
set, is a shell command that gets each new agents.json on stdin, run off the
poll loop and retried until it succeeds, so a machine without openclaw (the
laptop) can be fed over SSH from this one; see scripts/q_agents_recv.sh.

Each poll also drives the agent pickup (q_pickup.py): agents the panel spawned
without a completion announce are reported through an ordinary panel turn.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time

import q_agent_steps
import q_pickup

POLL_TIMEOUT = 25          # openclaw is a node CLI; a cold start is not instant
MIRROR = os.environ.get("Q_AGENTS_MIRROR", "")
MIRROR_TIMEOUT = 15
MIRROR_RETRY = 30          # seconds between attempts while the other machine is away
MIRROR_REFRESH = 300       # resend unchanged content this often
MAX_AGE_MS = 24 * 60 * 60 * 1000
MAX_ENTRIES = 50

# openclaw status -> what the panel paints. Anything unmapped falls through to
# "failed", which the panel renders red, so a new upstream status fails loud.
STATUS_MAP = {
    "running": "running",
    "queued": "queued",
    "succeeded": "done",
    "failed": "failed",
    "timed_out": "failed",
    "cancelled": "failed",
    "lost": "failed",
    "blocked": "failed",
}
LIVE = ("running", "queued")


def log(msg):
    print("%s q_agents: %s" % (time.strftime("%H:%M:%S"), msg), file=sys.stderr, flush=True)


def openclaw_bin():
    """systemd --user often has a bare PATH, so fall back to the known install."""
    found = shutil.which("openclaw")
    if found:
        return found
    local = os.path.expanduser("~/.local/bin/openclaw")
    return local if os.access(local, os.X_OK) else "openclaw"


# The gateway's session status -> the old task-ledger status the rest of this
# file and q_pickup.py still speak. "killed" maps to cancelled: q_pickup reports it as
# stopped, unless a newer agent with the same label replaced it in the same conversation.
SESSION_STATUS = {
    "running": "running",
    "queued": "queued",
    "done": "succeeded",
    "failed": "failed",
    "timed_out": "timed_out",
    "killed": "cancelled",
}
SPAWN_GRACE_MS = 5 * 60 * 1000   # a session with no status yet this young is still starting
DEAD_MS = 10 * 60 * 1000         # "running" with no live run and no activity this long: the run died silently


def session_task(s, now_ms):
    """One gateway session row -> the task-shaped dict `openclaw tasks list` gave.

    The session list has no task id, so the id is built from the session key and
    the run's start time: stable for a run, new when the session runs again."""
    key = s.get("key")
    if not isinstance(key, str) or ":subagent:" not in key:
        return None
    created = as_ms(s.get("createdAt")) or as_ms(s.get("startedAt"))
    started = as_ms(s.get("startedAt"))
    # age by the latest run, not the session's birth: a child reused with followup rounds days after it
    # was spawned is still news (2026-12-13: mount-two-level, created 12-03, its 12-13 round never reported)
    if created is None or now_ms - (started or created) > MAX_AGE_MS:
        return None
    ended = as_ms(s.get("endedAt"))
    last = as_ms(s.get("lastActivityAt")) or as_ms(s.get("lastInteractionAt"))
    raw = s.get("status")
    if raw is None:
        # never got a run: starting if young or active, otherwise it died at spawn (lost, so it is reported)
        live = s.get("hasActiveRun") or now_ms - created < SPAWN_GRACE_MS
        status = "queued" if live else "lost"
        if not live:
            ended = ended or as_ms(s.get("updatedAt"))
    elif (raw == "running" and not s.get("hasActiveRun") and not s.get("hasActiveSubagentRun")
          and now_ms - (last or started or created) > DEAD_MS):
        # the gateway still says running but no run is left and nothing has moved: a silent death
        # (output cap, killed CLI, gateway restart mid-run). Reported as lost instead of hanging forever.
        status = "lost"
        ended = ended or last or started or created
    else:
        status = SESSION_STATUS.get(raw, raw)
    return {
        "taskId": "%s@%d" % (key, started or created),
        "childSessionKey": key,
        "requesterSessionKey": s.get("parentSessionKey") or s.get("spawnedBy") or "",
        # the list doesn't say how a child reports; q_pickup only acts on the
        # panel's own children, which are always spawned without an announce
        "deliveryStatus": "not_applicable",
        "status": status,
        "label": s.get("label") or s.get("displayName") or "",
        "agentId": s.get("agentId") or "",
        "createdAt": created,
        "startedAt": started,
        "endedAt": ended,
        "lastEventAt": last,
        "active": bool(s.get("hasActiveRun") or s.get("hasActiveSubagentRun")),
        "error": s.get("lastRunError") or "",
        # the run a parent's `subagents cancel` names; q_pickup keeps a stop the panel ordered itself quiet
        "runId": s.get("lastRunId") or "",
        "task": "",
        "progressSummary": "",
    }


def fetch_tasks():
    """Return the task list, or raise on anything that is not clean JSON.

    `openclaw tasks` is gone as of 2026.11.3; the gateway's session list is the
    source now, adapted back into the same task dicts by session_task()."""
    params = {"activeMinutes": MAX_AGE_MS // 60000, "limit": 1000, "rowMode": "compact", "excludeCron": True}
    proc = subprocess.run(
        [openclaw_bin(), "gateway", "call", "sessions.list", "--json", "--params", json.dumps(params)],
        capture_output=True, text=True, timeout=POLL_TIMEOUT,
    )
    if proc.returncode != 0:
        raise RuntimeError("exit %d: %s" % (proc.returncode, (proc.stderr or proc.stdout or "").strip()[:200]))
    payload = json.loads(proc.stdout)
    sessions = payload.get("sessions")
    if not isinstance(sessions, list):
        raise ValueError("no sessions array in output")
    now_ms = int(time.time() * 1000)
    tasks = [session_task(s, now_ms) for s in sessions if isinstance(s, dict)]
    return [t for t in tasks if t]


def as_ms(value):
    return value if isinstance(value, (int, float)) and value > 0 else None


def run_entry(task, run_no):
    """The {run, status, startedAt, endedAt, task, result} shape shared by runs[]."""
    status = STATUS_MAP.get(task.get("status"), "failed")
    created = as_ms(task.get("createdAt"))
    entry = {
        "run": run_no,
        "status": status,
        "startedAt": as_ms(task.get("startedAt")) or created,
        "task": task.get("task") or "",
        "result": task.get("progressSummary") or "",
    }
    ended = as_ms(task.get("endedAt"))
    # live rows must carry no endedAt at all: the panel drops finished rows 30
    # minutes after endedAt, and a stray value would hide a working agent.
    if ended and status not in LIVE:
        entry["endedAt"] = ended
    return entry


def build_agents(tasks, now_ms):
    groups = {}
    for task in tasks:
        key = task.get("childSessionKey")
        created = as_ms(task.get("createdAt"))
        if not key or created is None or now_ms - created > MAX_AGE_MS:
            continue
        groups.setdefault(key, []).append(task)

    agents = []
    for key, runs in groups.items():
        runs.sort(key=lambda t: (t.get("createdAt") or 0, t.get("taskId") or ""))
        numbered = [(i + 1, t) for i, t in enumerate(runs)]

        # trailing queued runs are follow-ups waiting their turn: the first one
        # is the row's current run, the rest are counted in "pending"
        queued_tail = 0
        for _, task in reversed(numbered):
            if STATUS_MAP.get(task.get("status")) != "queued":
                break
            queued_tail += 1
        cut = len(numbered) - queued_tail if queued_tail else len(numbered) - 1

        run_no, current = numbered[cut]
        entry = run_entry(current, run_no)
        row = {
            "id": key,
            "label": current.get("label") or current.get("agentId") or "agent",
            "status": entry["status"],
            "startedAt": entry["startedAt"],
        }
        if "endedAt" in entry:
            row["endedAt"] = entry["endedAt"]
        row["task"] = entry["task"]
        row["result"] = entry["result"]
        row["run"] = run_no
        # live progress for the panel: the task to cancel, how much work it has done, what it's doing now
        row["taskId"] = current.get("taskId") or ""
        tools = current.get("toolUseCount")
        row["tools"] = int(tools) if str(tools).isdigit() else 0
        row["lastTool"] = current.get("lastToolName") or ""
        row["lastEventAt"] = as_ms(current.get("lastEventAt")) or entry["startedAt"]
        earlier = [run_entry(t, n) for n, t in numbered[:cut]]
        if earlier:
            row["runs"] = earlier
        pending = max(0, queued_tail - 1)
        if pending:
            row["pending"] = pending
        if run_no > 1:
            row["followup"] = entry["task"]
        row["_sort"] = as_ms(current.get("createdAt")) or 0
        row["_req"] = current.get("requesterSessionKey") or ""
        agents.append(row)

    # "panel": spawned from a Q panel session, or by an agent that was (the grey progress blips show these)
    panel = {a["id"] for a in agents if ":openai-user:" in a["_req"]}
    for _ in range(4):
        panel |= {a["id"] for a in agents if a["_req"] in panel}
    for a in agents:
        a["panel"] = a["id"] in panel
        a.pop("_req", None)

    agents.sort(key=lambda a: a["_sort"], reverse=True)
    for row in agents[:MAX_ENTRIES]:
        row.pop("_sort", None)
    return agents[:MAX_ENTRIES]


def add_steps(steps, agents):
    """Copy each running agent's latest step (q_agent_steps.py, looked up in the background) into its row."""
    running = [a for a in agents if a["status"] == "running"]
    steps.observe([(a["id"], a.get("startedAt") or 0) for a in running])
    for a in running:
        step, at = steps.get(a["id"])
        if step:
            a["step"] = step
            a["stepAt"] = at


def write_if_changed(path, text):
    tmp = path + ".tmp.%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


class Mirror(threading.Thread):
    """Sends the latest agents.json through Q_AGENTS_MIRROR, never blocking the poll.

    Only the newest content matters, so a pending send is simply replaced."""

    def __init__(self, cmd):
        super().__init__(daemon=True)
        self.cmd = cmd
        self.cond = threading.Condition()
        self.pending = None
        self.failing = False

    def push(self, text):
        with self.cond:
            self.pending = text
            self.cond.notify()

    def run(self):
        while True:
            with self.cond:
                while self.pending is None:
                    self.cond.wait()
                text = self.pending
            try:
                proc = subprocess.run(self.cmd, shell=True, input=text, text=True,
                                      capture_output=True, timeout=MIRROR_TIMEOUT)
                ok = proc.returncode == 0
                err = "exit %d: %s" % (proc.returncode, (proc.stderr or "").strip()[:200])
            except subprocess.TimeoutExpired:
                ok, err = False, "timed out after %ds" % MIRROR_TIMEOUT
            with self.cond:
                if ok:
                    if self.pending == text:
                        self.pending = None
                    if self.failing:
                        log("mirror recovered")
                        self.failing = False
                    continue
                if not self.failing:
                    log("mirror failed (%s), retrying every %ds" % (err, MIRROR_RETRY))
                    self.failing = True
                self.cond.wait(MIRROR_RETRY)


def main():
    ap = argparse.ArgumentParser(description="write the Q panel's background-agent list")
    ap.add_argument("--once", action="store_true", help="single pass, then exit")
    ap.add_argument("--interval", type=float, default=2.0, help="seconds between polls (default 2)")
    args = ap.parse_args()

    runtime = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    outdir = os.path.join(runtime, "q-voice")
    os.makedirs(outdir, exist_ok=True)
    path = os.path.join(outdir, "agents.json")

    try:
        with open(path, encoding="utf-8") as fh:
            last = fh.read()
    except OSError:
        last = None

    mirror = None
    if MIRROR and not args.once:
        mirror = Mirror(MIRROR)
        mirror.start()
        if last is not None:
            mirror.push(last)
    pushed = time.monotonic()
    pickup = q_pickup.Pickups() if q_pickup.ENABLED and not args.once else None
    pickup_err = None
    steps = None
    if not args.once:
        steps = q_agent_steps.Steps(openclaw_bin())
        steps.start()

    failing = False
    while True:
        try:
            tasks = fetch_tasks()
            agents = build_agents(tasks, int(time.time() * 1000))
            if steps:
                add_steps(steps, agents)
            text = json.dumps({"agents": agents}, ensure_ascii=False) + "\n"
            if text != last:
                write_if_changed(path, text)
                last = text
                if mirror:
                    mirror.push(text)
                    pushed = time.monotonic()
            elif mirror and time.monotonic() - pushed > MIRROR_REFRESH:
                mirror.push(text)   # the other machine may have rebooted and lost its copy
                pushed = time.monotonic()
            if pickup:
                try:                # a pickup bug must never stop the agent list
                    pickup.tick(tasks, int(time.time() * 1000))
                    pickup_err = None
                except Exception as exc:                          # noqa: BLE001
                    if str(exc) != pickup_err:
                        log("pickup %s: %s" % (type(exc).__name__, exc))
                    pickup_err = str(exc)
            if failing:
                log("openclaw recovered, %d agents" % len(agents))
                failing = False
        except subprocess.TimeoutExpired:
            if not failing:
                log("openclaw timed out after %ds, keeping previous file" % POLL_TIMEOUT)
                failing = True
        except Exception as exc:                                  # noqa: BLE001
            if not failing:
                log("%s: %s - keeping previous file" % (type(exc).__name__, exc))
                failing = True
        if args.once:
            return 0
        time.sleep(max(0.5, args.interval))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
