#!/usr/bin/env python3
"""q_voice.py - streaming voice engine behind q_voice.sh (Hyprland SUPER+T).

Everything overlaps so first audio lands ~1s after you stop talking:

  mic  --pw-record--> Silero VAD (auto end-of-speech) --> whisper-server (local)
       --> q-speaker /identify, in parallel (Q_SPEAKER_URL: who is talking, shared with other clients)
       --> gateway /v1/chat/completions  stream:true  (SSE deltas)
       --> sentence splitter --> TTS per sentence, run-ahead
             elevenlabs : direct streaming PCM (Q_ELEVENLABS_API_KEY + Q_ELEVENLABS_VOICE)
             gateway    : `openclaw gateway call tts.speak` over SSH (Q_GATEWAY_SSH; key stays there)
             piper      : local, always works
       --> one pw-play process fed raw s16 mono 24 kHz

Everything device-specific comes from the environment, loaded by q_voice.sh from
~/.config/q-voice/env (see q_voice.env.example next to this file); nothing in
here names a machine. `q_voice.sh setup` creates the venv this runs in.

Commands:
  turn --listen [--converse]   record with VAD, then answer; converse = keep listening after replying
  turn --text "..."            skip the mic
  turn --wav file.wav          transcribe a file, then answer
  say "..."                    TTS only
  enroll [name] [--last N]     teach the shared speaker service a voice from the last N clips (no name = list)
  speaker-status               clips per device in each profile, and the last accept/refuse decisions
  hub-pair CODE                pair with the Q Hub (Q_HUB_URL); writes Q_HUB_KEY_FILE 0600, prints the device id

Who is talking: with Q_SPEAKER_URL set, every turn is matched against the enrolled profiles on q-speaker
(the service can be shared with other clients, so enrolling once is enough for all of them). The model is told
who it is, a turn where two people speak comes through as "Alex: ... Sam: ...", and an unrecognized voice is
handled as a guest. Who the profiles are is local, in ~/.config/q-voice/speakers.json (Q_SPEAKERS):
  {"owner": "alex", "household": ["alex", "sam"],
   "people": {"alex": "Alex", "sam": "Sam, Alex's roommate", "jo": "Jo, a friend who visits (...how to treat them)"}}
Each person is "Short name, how the model hears about them"; the text before the first comma is the display name. The last Q_KEEP_CLIPS turns are kept in ~/.local/state/q-voice/clips for `enroll`.
What machine this is: Q_DEVICE plus Q_DEVICE_NOTE (a line of room/setup context) go in the same prefix.

Signals (sent by q_voice.sh):
  SIGUSR1  toggle pressed: listening -> send now; thinking/speaking -> interrupt and listen again
  SIGTERM  cancel: stop everything, go idle

State for the Quickshell bar: $XDG_RUNTIME_DIR/q-voice/state.json
  {state: idle|listening|transcribing|thinking|speaking|error, text, reply, ts,
   speaker: "" | "Alex" | "Guest" | "Alex/Sam" (too close to call), speakers: [everyone heard in the turn],
   mood: "" | laugh|point|shrug|yawn|talk (the reply's [lion:<mood>] tag, for the panel portrait; Q_LION=0 = off)}
"""
import argparse
import base64
import collections
import glob
import io
import json
import os
import select
import queue
import re
import shlex
import signal
import socket
import subprocess
import sys
import threading
import concurrent.futures
import time
import wave

import numpy as np
import requests

try:
    import q_gate                     # the reply gate (Beck, 2026-12-03); missing on an older copy = no gate
except Exception:  # noqa
    q_gate = None
try:
    import q_speech                   # numerals and symbols to words for the TTS only (Beck, 2026-12-09)
except Exception:  # noqa
    q_speech = None

# ---------------------------------------------------------------- config (env)
# The panel runs this script directly (no q_voice.sh), so read the per-machine
# config file here too; values already in the environment win.
def _load_conf(path=os.environ.get("Q_CONF") or os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "q-voice/env")):
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                v = v.split(" #", 1)[0].strip().strip('"').strip("'")
                os.environ.setdefault(k.strip(), v)
    except OSError:
        pass


_load_conf()
E = os.environ.get
HOME = os.path.expanduser("~")
RUN = os.path.join(E("XDG_RUNTIME_DIR", "/tmp"), "q-voice")
STATE_DIR = os.path.join(HOME, ".local/state/q-voice")
SHARE = os.path.join(HOME, ".local/share/q-voice")
STATEF = os.path.join(RUN, "state.json")
LOGF = os.path.join(STATE_DIR, "conversation.log")
NID = "4242"

NAME = E("Q_NAME", "Q")                       # how the assistant is addressed in notifications and the log
DEVICE = E("Q_DEVICE", socket.gethostname())     # how this machine introduces itself to the agent
DEVICE_NOTE = E("Q_DEVICE_NOTE", "")             # one line of context about this machine/room for the agent
SPEAKER_URL = E("Q_SPEAKER_URL", "")             # q-speaker /identify (can be shared); empty = no speaker id
SPEAKERS_FILE = E("Q_SPEAKERS", os.path.join(HOME, ".config/q-voice/speakers.json"))  # who the profiles are
KEEP_CLIPS = int(E("Q_KEEP_CLIPS", "40"))        # turns of audio kept for after-the-fact enrollment
CLIPS_DIR = os.path.join(STATE_DIR, "clips")
ONLY_OWNER = E("Q_ONLY_OWNER", "1") not in ("0", "", "false")   # spoken turns: household only
REFUSAL = E("Q_REFUSAL", "I answer to Beck alone, I'm afraid. Do carry on without me.")
REPEAT = E("Q_REPEAT", "I didn't quite catch whose voice that was. Say it again, a little longer.")
VOICE_DOWN = E("Q_VOICE_DOWN", "My ear for Beck's voice is offline, so I'm ignoring voices. Type to me instead.")
SPEAKER_BYPASS = E("Q_SPEAKER_BYPASS", "0") not in ("0", "", "false")   # emergency: skip the voice check
BYPASS_FILE = os.path.join(HOME, ".config/q-voice/speaker-bypass")      # touch it to skip, remove to re-arm
GATEWAY_URL = E("Q_GATEWAY_URL", "")
GATEWAY_TOKEN = E("Q_GATEWAY_TOKEN", "")
AGENT = E("Q_AGENT", "main")
USER = E("Q_USER", f"{DEVICE}-voice")
MODEL = E("Q_MODEL", "")                          # empty = the gateway's default model
HUB_URL = E("Q_HUB_URL", "").rstrip("/")          # Q Hub relay; empty = talk to the gateway directly (unchanged)
HUB_KEY_FILE = E("Q_HUB_KEY_FILE", os.path.join(HOME, ".config/q-hub/device-key"))  # {"device_id","secret"}, 0600
HUB_ORIGIN = E("Q_HUB_ORIGIN", "")                # default: scheme://host[:port] of Q_HUB_URL
try:
    HUB_TIMEOUT_S = float(E("Q_HUB_TIMEOUT_S", "240"))
except ValueError:
    HUB_TIMEOUT_S = 240.0
BRIEF = E("Q_BRIEF", "1") == "1"
GATE_ON = E("Q_GATE", "1").strip().lower() not in ("0", "false", "off", "no")
WHISPER_URL = E("Q_WHISPER_URL", "http://127.0.0.1:8178/inference")
WHISPER_MODEL = E("Q_WHISPER_MODEL", f"{HOME}/.local/share/whisper/ggml-base.en.bin")
TTS = E("Q_TTS", "auto")  # auto | elevenlabs | gateway | piper
EL_KEY = E("Q_ELEVENLABS_API_KEY") or E("ELEVENLABS_API_KEY") or ""
EL_VOICE = E("Q_ELEVENLABS_VOICE", "N2lVS1w4EtoT3dr4eOWO")  # Callum: the Q voice (stock ElevenLabs voice)


def el_voice_now():
    """Voice id for this sentence: re-read Q_ELEVENLABS_VOICE from the config file so a voice
    switch applies on the next reply, even inside a conversation that is already open."""
    path = os.environ.get("Q_CONF") or os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "q-voice/env")
    try:
        with open(path) as f:
            for line in f:
                if line.startswith("Q_ELEVENLABS_VOICE="):
                    v = line.split("=", 1)[1].split(" #", 1)[0].strip().strip('"').strip("'")
                    if v:
                        return v
    except OSError:
        pass
    return EL_VOICE
EL_MODEL = E("Q_ELEVENLABS_MODEL", "eleven_v3")
EL_V3 = EL_MODEL.startswith(("eleven_v3", "eleven_v4"))  # v3/v4: audio tags, no previous/next_text, no optimize_streaming_latency
# v3 stability is a 3-way switch (0.0 creative / 0.5 natural / 1.0 robust); natural keeps tags responsive without
# creative's hallucinations and ~3x slower first byte
EL_SETTINGS = {"stability": float(E("Q_ELEVENLABS_STABILITY", "0.5" if EL_V3 else "0.45")),
               "similarity_boost": float(E("Q_ELEVENLABS_SIMILARITY", "0.8")),
               "style": float(E("Q_ELEVENLABS_STYLE", "0.3")), "use_speaker_boost": True,
               "speed": float(E("Q_ELEVENLABS_SPEED", "0.95"))}
SSH_HOST = E("Q_GATEWAY_SSH", "")                 # ssh host running openclaw; required for the gateway TTS relay
GATEWAY_CLI = E("Q_GATEWAY_CLI", "openclaw")      # openclaw binary on that host
PIPER_VOICE = E("Q_PIPER_VOICE", f"{HOME}/.local/share/piper/en_US-lessac-medium.onnx")
PIPER_BIN = E("Q_PIPER_BIN", f"{HOME}/.local/bin/piper")
VAD_MODEL = E("Q_VAD_MODEL", f"{SHARE}/silero_vad.onnx")
VAD_SILENCE_MS = int(E("Q_VAD_SILENCE_MS", "700"))  # trailing silence that ends your turn
VAD_START_TIMEOUT_S = float(E("Q_VAD_START_TIMEOUT_S", "20"))  # first press: wait this long for speech
CONVERSE_TIMEOUT_S = float(E("Q_CONVERSE_TIMEOUT_S", "8"))  # after replying: wait this long for a follow-up
# A follow-up that never goes quiet is a video or the room, not Beck: cap it and drop it (2026-10-05, the mic sat open
# 40 s after a reply)
CONVERSE_MAX_S = float(E("Q_CONVERSE_MAX_S", "30"))
# Q_CONVERSE=0 (env file): after a spoken reply go back to idle, never reopen the mic, whoever passed --converse
# (q_voice.sh, the Hey Q listener). 1 or unset keeps the follow-up listening (Beck, 2026-11-17: off)
FOLLOW_UP = E("Q_CONVERSE", "1") == "1"
# The Sonos headset only grows a mic once recording starts (WirePlumber switches it to its headset profile, a couple of
# seconds), so the first audio gets a long grace; after that, a gap this long means the mic died: give up, don't hang
NO_AUDIO_START_S = float(E("Q_NO_AUDIO_START_S", "10"))
NO_AUDIO_S = float(E("Q_NO_AUDIO_S", "3"))
MAX_RECORD_S = float(E("Q_MAX_RECORD_S", "45"))
PAUSE_MEDIA = E("Q_PAUSE_MEDIA", "1") == "1"
SPEAK_MAX_CHARS = int(E("Q_SPEAK_MAX_CHARS", "1200"))
# Beck 2026-11-10: speech is billed per character, so a reply longer than two sentences is only spoken as its first
# two (the panel still shows all of it); 0 = speak everything, as before. See SpeakGate.
SPEAK_SUMMARY = E("Q_SPEAK_SUMMARY", "1").strip().lower() not in ("0", "false", "off", "no")
try:
    SPEAK_SUMMARY_CHARS = int(E("Q_SPEAK_SUMMARY_CHARS", "350"))   # the two sentences together; over it, only the first
except ValueError:
    SPEAK_SUMMARY_CHARS = 350
MUTE = E("Q_MUTE", "0") == "1"
DEBUG = E("Q_DEBUG", "0") == "1"
LION = E("Q_LION", "1") == "1"                    # ask for a [lion:<mood>] tag per reply (panel portrait)
SPEAK_TYPED = E("Q_SPEAK_TYPED", "1") == "1"      # typed panel turns are read aloud too (Esc / stop / SUPER+T cut it off)
PITCH = float(E("Q_PITCH", "1.0"))                # <1 deepens the spoken voice (pitch and formants, tempo kept)
TEMPO = float(E("Q_TEMPO", "1.0"))                # >1 speeds playback up locally (pitch kept), on top of ElevenLabs speed

PCM_RATE = 24000  # everything is resampled to s16 mono 24k for the single player
SR = 16000        # mic / whisper / VAD rate

os.makedirs(RUN, exist_ok=True)
os.makedirs(STATE_DIR, exist_ok=True)
os.makedirs(CLIPS_DIR, exist_ok=True)
SESSION = requests.Session()      # whisper + gateway
TTS_SESSION = requests.Session()  # elevenlabs (separate pool; used from the TTS thread)

# ---------------------------------------------------------------- small utils
def log(msg):
    with open(LOGF, "a") as f:
        f.write(f"{time.strftime('%F %T')}  {msg}\n")


def dbg(msg):
    if DEBUG:
        print(f"[{time.time():.3f}] {msg}", file=sys.stderr, flush=True)


def notify(title, icon=None, ms=4000, body=""):
    cmd = ["notify-send", "-r", NID, "-a", NAME, "-t", str(ms)]
    if icon:
        cmd += ["-i", icon]
    cmd += [title, body]
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


EVENTS = os.path.join(RUN, "events.jsonl")         # live feed for the Q chat panel
CHATF = os.path.join(STATE_DIR, "chat.jsonl")       # panel history (last 80 lines shown)
VIA = "voice"          # "text" for typed turns from the panel
QUIET = False          # typed turns: no speech, the reply is read on screen
PICKUP = ""            # --pickup (q_pickup.py reporting a finished agent): what the bar shows instead of the note
TURN_FAILED = False    # the gateway errored before any reply; a pickup exits 1 so q_pickup.py retries

# ---------------------------------------------------------------- panel workspaces (Beck, 2026-12-03)
# Each workspace is its own gateway conversation with its own panel history. "main" is the original panel
# conversation (USER, chat.jsonl, through the hub) and is never changed. Any other workspace <id> is OpenClaw user
# "<USER>-<id>" (session agent:<agent>:openai-user:<USER>-<id>) with history in ws/<id>/chat.jsonl; the hub only
# knows its fixed sessions, so these turns take the direct gateway path, which sends the same prompt prefix.
# Which workspace: Q_WS in the environment (the panel and q_pickup.py always set it), else the one on screen
# ("current" in workspaces.json, so SUPER+T follows the panel), else main.
WS_FILE = os.path.join(STATE_DIR, "workspaces.json")
WS_DIR = os.path.join(STATE_DIR, "ws")
_WS_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
BASE_USER = USER


def ws_load():
    d = {}
    try:
        with open(WS_FILE) as f:
            d = json.load(f)
    except (OSError, ValueError):
        pass
    if not isinstance(d, dict):
        d = {}
    rows = [w for w in (d.get("list") or []) if isinstance(w, dict) and _WS_ID.fullmatch(str(w.get("id", "")))]
    if not any(w["id"] == "main" for w in rows):
        rows.insert(0, {"id": "main", "name": "Main"})
    cur = d.get("current") if any(w["id"] == d.get("current") for w in rows) else "main"
    return {"current": cur, "list": rows}


def ws_save(d):
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = f"{WS_FILE}.tmp.{os.getpid()}"
    with open(tmp, "w") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, WS_FILE)


def ws_user(ws):
    return BASE_USER if ws == "main" else f"{BASE_USER}-{ws}"


def ws_chatf(ws):
    return os.path.join(STATE_DIR, "chat.jsonl") if ws == "main" else os.path.join(WS_DIR, ws, "chat.jsonl")


def _ws_pick():
    w = (E("Q_WS") or "").strip().lower()
    if not w and "--pickup" in sys.argv:
        w = "main"                     # a q_pickup.py from before workspaces: its reports are Main's, never the screen's
    if not w:
        w = ws_load()["current"]
    elif w != "main" and not any(x["id"] == w for x in ws_load()["list"]):
        w = "main"                     # a deleted or unknown workspace: never invent a session for it
    return w if _WS_ID.fullmatch(w) else "main"


WS = _ws_pick()
if WS != "main":
    USER = ws_user(WS)
    CHATF = ws_chatf(WS)
    HUB_URL = ""                       # the hub has no session for it: direct gateway path
    os.makedirs(os.path.dirname(CHATF), exist_ok=True)


def emit(ev):
    """Append one event for the chat panel. Best effort: a missing panel never breaks a turn."""
    try:
        os.makedirs(RUN, exist_ok=True)
        with open(EVENTS, "a") as f:
            f.write(json.dumps(dict(ev, ts=int(time.time() * 1000), ws=WS)) + "\n")
    except OSError:
        pass


def remember(role, text, spoken=None):
    """spoken: where the spoken heading of a Q reply ends (chars of text, spoken_cut); None = all of it."""
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        row = {"role": role, "text": text, "ts": int(time.time())}
        if spoken is not None:
            row["spoken"] = spoken
        with open(CHATF, "a") as f:
            f.write(json.dumps(row) + "\n")
    except OSError:
        pass


_state_lock = threading.Lock()
_last_state = {}
_last_speaker = None    # the raw /identify result behind _last_state, so a state refresh can keep it
_mood = ""              # this turn's [lion:<mood>]; kept after the turn so the portrait holds it
_gesture = ""           # a momentary portrait while speaking: "laugh" while a sentence with a laugh tag plays


def set_state(state, text="", reply="", speaker=None):
    """`speaker` is the q-speaker result for the current turn; the bar shows who was recognized (None = unknown)."""
    global _last_state, _last_speaker
    with _state_lock:
        _last_speaker = speaker
        d = {"state": state, "text": text, "reply": reply, "ts": int(time.time()),
             "speaker": SHORT_NAMES.get(speaker["speaker"], speaker["speaker"].title()) if speaker else "",
             "speakers": [SHORT_NAMES.get(s, s.title()) for s in speaker.get("speakers", [])] if speaker else [],
             "mood": _mood, "gesture": _gesture}
        _last_state = d
        tmp = STATEF + ".tmp"
        with open(tmp, "w") as f:
            json.dump(d, f)
        os.replace(tmp, STATEF)
    emit({"type": "state", "state": state})


_media_paused = False


def pause_media():
    global _media_paused
    if not PAUSE_MEDIA or _media_paused:
        return
    try:
        out = subprocess.run(["playerctl", "status"], capture_output=True, text=True, timeout=2).stdout
        if "Playing" in out:
            subprocess.run(["playerctl", "pause"], timeout=2)
            _media_paused = True
    except Exception:
        pass


def resume_media():
    global _media_paused
    if _media_paused:
        subprocess.run(["playerctl", "play"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
        _media_paused = False


_MD = [
    (re.compile(r"^[ \t]*»[^\n]*$", re.M), " "),          # agent header line ("» Agent: <label>"): shown, never read aloud
    (re.compile(r"^[ \t]*MEDIA:\S.*$", re.M), " "),        # attachment lines: the panel shows them, never read aloud
    (re.compile(r"```.*?```", re.S), " "),
    (re.compile(r"`([^`]*)`"), r"\1"),
    (re.compile(r"\[([^\]]*)\]\([^)]*\)"), r"\1"),
    (re.compile(r"https?://\S+"), " link "),
    (re.compile(r"\*\*|__|~~"), ""),
    (re.compile(r"^\s*#+\s*", re.M), ""),
    (re.compile(r"^\s*[-*]\s+", re.M), ""),
    (re.compile(r"[ \t]+"), " "),
]


def clean_text(s):
    for rx, rep in _MD:
        s = rx.sub(rep, s)
    return s.strip()


# ElevenLabs v3 audio tags ([chuckles], [sighs], [short pause] ...) are for the TTS only: stripped from the bar
# indicator, notifications and the log, and from text sent to non-v3 backends (which would read them out loud).
_TAG = re.compile(r"\[[a-z][a-z' ,-]{1,40}\]")


def strip_tags(s):
    out, last = [], 0
    for m in _MATH.finditer(s):                  # an interval like $[a, b]$ isn't an audio tag
        out += [_TAG.sub("", s[last:m.start()]), m.group()]
        last = m.end()
    out.append(_TAG.sub("", s[last:]))
    return re.sub(r" {2,}", " ", "".join(out)).strip()


def speech(s):
    """Text for a TTS backend (Beck, 2026-12-09): the panel shows Q's numerals and symbols (0.3°, 26.85:1, 2.15 km),
    the voice says them in words (q_speech.py). Any error speaks the text unchanged."""
    if q_speech is None or not s:
        return s
    try:
        return q_speech.speech_text(s)
    except Exception as e:  # noqa
        dbg(f"speech_text failed: {e}")
        return s


# LaTeX math, the panel typesets it (QChatWidget.qml eqParts, same delimiters): $$...$$, \[...\], \(...\), $...$
# (a lone $ for prices doesn't count). Never spoken: Splitter drops it, and holds a sentence back while a display
# equation is still streaming in.
_MATH = re.compile(r"\$\$.+?\$\$|\\\[.+?\\\]|\\\(.+?\\\)|(?<![\\$\w])\$(?=\S)[^$\n]*?[^\s\\]\$(?![\w$])", re.S)
_MATH_OPEN = re.compile(r"\$\$|\\\[|\\\(")
_MATH_CLOSE = {"$$": "$$", "\\[": "\\]", "\\(": "\\)"}


def math_hold(s):
    """Index where an unfinished $$ / \\[ / \\( equation starts, or len(s)."""
    pos = 0
    while True:
        m = _MATH_OPEN.search(s, pos)
        if not m:
            return len(s)
        end = s.find(_MATH_CLOSE[m.group()], m.end())
        if end < 0:
            return m.start()
        pos = end + 2


# Portrait mood: the prefix asks the agent to open each reply with [lion:<mood>]. MoodFilter takes it (and any
# later one) out of the stream before the panel, the speech and the log see it, holding back a tag that arrives
# split across chunks ("[li" + "on:laugh]"). The last tag wins; unknown names count as "talk".
MOODS = ("laugh", "point", "shrug", "yawn", "talk", "smug", "gloat", "eager", "blush", "think", "angry")      # talk: the default pose, whose mouth moves (LionAvatar.qml)
_MOOD_TAG = re.compile(r"\[lion:([a-z_]*)\][ \t]*")
# an audio tag that laughs ([laughs], [chuckles], [low chuckle], [dark laugh] ...): the portrait shows the laugh drawing
# while that sentence is heard (Beck, 2026-10-05)
_LAUGH_TAG = re.compile(r"\[[a-z ,'-]*\b(?:laugh|laughs|laughing|chuckle|chuckles|chuckling)\b[a-z ,'-]*\]", re.I)
LAUGH_SECS = float(E("Q_LAUGH_SECS", "0.9"))
PLAY_VOLUME = float(E("Q_PLAY_VOLUME", "1.0"))        # Beck 2026-10-14: speech playback volume, 1.0 = unchanged
OUT_LATENCY = float(E("Q_OUT_LATENCY", "0.12"))   # pitch filter + pw-play's 60 ms + the sink, before a byte is heard
CHAR_SECS = 0.065                                  # spoken seconds per character, until a sentence's audio is all in
_MOOD_PART = re.compile(r"\[(?:l(?:i(?:o(?:n(?::[a-z_]*)?)?)?)?)?$")   # an unfinished tag at the end of the buffer


class MoodFilter:
    """feed(chunk) -> text to pass on (tags removed); flush() -> whatever was held back. .mood = last tag seen."""

    def __init__(self, on_mood=None):
        self.held = ""
        self.mood = ""
        self.started = False        # drop the space a leading tag leaves before the first word
        self.eat = False            # a tag ended the last chunk: its trailing space may open the next one
        self.on_mood = on_mood

    def feed(self, s):
        buf = self.held + s
        self.held = ""
        if self.eat and buf:
            buf = buf.lstrip(" \t")
            self.eat = not buf
        out = []
        pos = 0
        for m in _MOOD_TAG.finditer(buf):
            out.append(buf[pos:m.start()])
            pos = m.end()
            self.eat = pos == len(buf)
            self.mood = m.group(1) if m.group(1) in MOODS else "talk"
            if self.on_mood:
                self.on_mood(self.mood)
        rest = buf[pos:]
        p = _MOOD_PART.search(rest)
        if p and len(rest) - p.start() < 24:
            rest, self.held = rest[:p.start()], rest[p.start():]
        out.append(rest)
        return self._lead("".join(out))

    def flush(self):
        rest, self.held = self.held, ""
        return self._lead(rest)

    def _lead(self, s):
        if not self.started:
            s = s.lstrip()
            self.started = bool(s)
        return s


# ---------------------------------------------------------------- earcons
# Two short blips so you never have to watch the bar: a rising pair when the mic opens
# (your turn), a single lower note when the turn is closed and the answer is being made.
CHIME = E("Q_CHIME", "1") == "1"
CHIME_GAIN = float(E("Q_CHIME_GAIN", "0.18"))


def _blip(notes):
    """notes = [(freq_hz, ms), ...] -> s16 mono PCM at PCM_RATE, each note fading in/out."""
    out = []
    for freq, ms in notes:
        n = int(PCM_RATE * ms / 1000)
        t = np.arange(n, dtype=np.float32) / PCM_RATE
        env = np.minimum(1.0, np.minimum(np.arange(n), n - np.arange(n)) / (0.012 * PCM_RATE)).astype(np.float32)
        out.append(np.sin(2 * np.pi * freq * t).astype(np.float32) * env * CHIME_GAIN)
        out.append(np.zeros(int(PCM_RATE * 0.02), dtype=np.float32))
    return (np.concatenate(out) * 32767).astype(np.int16).tobytes()


_CHIMES = {"start": [(784.0, 70), (1046.5, 90)],   # G5 -> C6, "go ahead"
           "stop": [(659.3, 110)]}                  # E5, "got it"


def chime(kind, wait=False):
    """Play an earcon. `wait` blocks until it finishes, so the mic never hears it."""
    if not CHIME or MUTE:
        return
    try:
        p = subprocess.Popen(
            ["pw-play", "--rate", str(PCM_RATE), "--channels", "1", "--format", "s16", "--raw", "-"],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        p.stdin.write(_blip(_CHIMES[kind]))
        p.stdin.close()
        if wait:
            p.wait(timeout=2)
    except Exception as e:  # noqa - a missing sink must never break a turn
        dbg(f"chime failed: {e}")


# ---------------------------------------------------------------- signals
class Ctl:
    """Shared control flags. toggle = SUGUSR1 seen; cancel = SIGTERM seen."""
    toggle = threading.Event()
    cancel = threading.Event()


def _on_usr1(_sig, _frm):
    Ctl.toggle.set()


def _on_term(_sig, _frm):
    Ctl.cancel.set()
    Ctl.toggle.set()  # wake anything waiting on toggle too


signal.signal(signal.SIGUSR1, _on_usr1)
signal.signal(signal.SIGTERM, _on_term)
signal.signal(signal.SIGINT, _on_term)


# ---------------------------------------------------------------- VAD listen
class Vad:
    def __init__(self, path):
        import onnxruntime as ort
        so = ort.SessionOptions()
        so.intra_op_num_threads = 1
        so.inter_op_num_threads = 1
        self.s = ort.InferenceSession(path, so, providers=["CPUExecutionProvider"])
        self.reset()

    def reset(self):
        self.state = np.zeros((2, 1, 128), dtype=np.float32)
        self.ctx = np.zeros((1, 64), dtype=np.float32)
        self.sr = np.array(SR, dtype=np.int64)

    def prob(self, frame_i16):  # 512 samples
        x = (frame_i16.astype(np.float32) / 32768.0)[None, :]
        inp = np.concatenate([self.ctx, x], axis=1)
        out, self.state = self.s.run(None, {"input": inp, "state": self.state, "sr": self.sr})
        self.ctx = x[:, -64:]
        return float(out[0][0])


_VAD = [None, False]


def get_vad():
    if not _VAD[1]:
        _VAD[1] = True
        try:
            _VAD[0] = Vad(VAD_MODEL)
        except Exception as e:  # noqa
            dbg(f"VAD unavailable ({e}); press-to-send only")
    elif _VAD[0] is not None:
        _VAD[0].reset()
    return _VAD[0]


def _readn(f, n):
    buf = b""
    while len(buf) < n:
        b = f.read(n - len(buf))
        if not b:
            break
        buf += b
    return buf



def headset_call_mode():
    """Put a Bluetooth headset's card in its headset (call) profile BEFORE the earcon and the recorder start. If the
    chime is still playing on the music profile when recording starts, WirePlumber's switch tears the link down and the
    mic dies after ~0.5 s (2026-10-05, Sonos Ace)."""
    try:
        src = subprocess.run(["pactl", "get-default-source"], capture_output=True, text=True, timeout=3).stdout.strip()
        if not src.startswith("bluez_input."):
            return
        card = "bluez_card." + src.split(".", 1)[1].replace(":", "_")
        cards = json.loads(subprocess.run(["pactl", "-f", "json", "list", "cards"], capture_output=True, text=True,
                                          timeout=3).stdout or "[]")
        cur = next((c for c in cards if c.get("name") == card), None)
        if not cur or cur.get("active_profile", "").startswith("headset-head-unit"):
            return
        prof = next((n for n in cur.get("profiles", {}) if n.startswith("headset-head-unit")), None)
        if prof and subprocess.run(["pactl", "set-card-profile", card, prof], timeout=3).returncode == 0:
            time.sleep(1.5)
    except Exception as e:  # noqa - never break a turn over the headset
        dbg(f"headset call mode failed: {e}")


def _default_source():
    try:
        return subprocess.run(["pactl", "get-default-source"], capture_output=True, text=True, timeout=3).stdout.strip()
    except Exception:  # noqa
        return "?"


def listen(start_timeout, hint, followup=False):
    """Record the mic until end-of-speech (VAD), a toggle press, or timeout.
    Returns wav bytes (16k mono s16) or None (nothing said / cancelled / toggle before any speech)."""
    frame = 512  # 32 ms at 16k
    silence_frames = max(1, VAD_SILENCE_MS // 32)
    preroll = collections.deque(maxlen=12)  # ~380 ms before speech start
    vad = get_vad()
    Ctl.toggle.clear()
    headset_call_mode()
    chime("start", wait=True)   # blocking: the blip must finish before the mic opens
    rec = subprocess.Popen(
        ["pw-record", "--rate", str(SR), "--channels", "1", "--format", "s16", "--raw", "--latency", "20ms", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
    )
    set_state("listening")
    notify("Listening…", "audio-input-microphone", 0, hint)
    frames, everything = [], []
    started = False
    quiet = 0
    voiced_run = 0
    t0 = time.time()
    t_speech = t0
    last_audio = t0
    got_audio = False
    pending = b""
    reason = "timeout"
    try:
        while True:
            if Ctl.cancel.is_set():
                reason = "cancel"
                break
            if Ctl.toggle.is_set():
                reason = "toggle"
                break
            now = time.time()
            if not started and now - t0 > start_timeout:
                reason = "timeout"
                break
            # a follow-up's cap counts from when Beck starts talking, not from when the mic opens (2026-10-06: the
            # old clock ate any follow-up that ran past it, however soon he began)
            if (now - t_speech > CONVERSE_MAX_S) if (followup and started) else (now - t0 > MAX_RECORD_S):
                reason = "max"
                break
            # never block on the mic: a source that delivers nothing (the Bluetooth headset's mic while it is in
            # music mode) used to freeze the turn here, deaf to cancel and the toggle (2026-10-05)
            r, _, _ = select.select([rec.stdout], [], [], 0.1)
            if not r:
                if now - last_audio > (NO_AUDIO_S if got_audio else NO_AUDIO_START_S):
                    reason = "noaudio"
                    break
                continue
            chunk = os.read(rec.stdout.fileno(), frame * 2 - len(pending))
            if not chunk:
                reason = "eof"
                break
            if not got_audio:
                t0 = now                 # the wait for speech starts once the mic is actually live
            last_audio = now
            got_audio = True
            pending += chunk
            if len(pending) < frame * 2:
                continue
            buf, pending = pending, b""
            everything.append(buf)
            samples = np.frombuffer(buf, dtype=np.int16)
            if vad is None:
                continue
            p = vad.prob(samples)
            if not started:
                preroll.append(buf)
                voiced_run = voiced_run + 1 if p > 0.5 else 0
                if voiced_run >= (6 if followup else 3):  # ~100 ms of speech (~200 ms for a follow-up)
                    started = True
                    t_speech = now
                    frames.extend(preroll)
                    quiet = 0
                    dbg("speech start")
            else:
                frames.append(buf)
                if p < 0.35:
                    quiet += 1
                    if quiet >= silence_frames:
                        reason = "vad"
                        break
                else:
                    quiet = 0
    finally:
        try:
            rec.send_signal(signal.SIGINT)
            rec.wait(timeout=1)
        except Exception:
            rec.kill()
    dbg(f"listen end: {reason}, started={started}, {len(everything) * 32} ms")
    # Visible trail (2026-11-06: the USB mic had fallen off the bus, the front jack fed flat silence, and the turn just
    # went idle with no clue why). Peak skips the first ~1.5 s, where the jack's power-on pop lives.
    tail = np.frombuffer(b"".join(everything[47:]), dtype=np.int16).astype(np.float32)
    peak_db = 20 * np.log10((np.abs(tail - tail.mean()).max() if tail.size else 0) / 32768 + 1e-9)
    why = {"vad": "end of speech", "toggle": "pressed", "timeout": "no speech heard", "max": "max length",
           "noaudio": "mic sent nothing", "eof": "recorder died", "cancel": "cancelled"}.get(reason, reason)
    log(f"LISTEN END: {why} (speech={'yes' if started else 'no'}, {len(everything) * 32} ms, "
        f"mic peak {peak_db:.0f} dBFS, source {_default_source()})")
    if not started and reason in ("timeout", "toggle", "max") and tail.size >= SR and peak_db < -60:
        notify("The mic is silent", "audio-input-microphone-muted", 8000,
               f"{_default_source()} hears nothing: is the USB mic plugged in?")
    if reason in ("cancel",):
        return None
    if reason == "noaudio":
        notify("The mic isn't sending any sound", "audio-input-microphone-muted", 6000,
               "check the input device (a Bluetooth headset's mic only works in its headset mode)")
        return None
    if reason == "timeout":
        return None
    if followup and reason == "max":
        dbg("follow-up never went quiet: background audio, dropped")
        return None
    if not started:
        # No VAD: the press is the send button. With VAD: a press before any speech means "stop listening".
        if vad is None and reason in ("toggle", "max") and len(everything) * 32 >= 500:
            frames = everything
        else:
            return None
    pcm = b"".join(frames)
    if len(pcm) < SR * 2 * 0.3:
        return None
    chime("stop")               # turn closed: stop talking, the answer is coming
    bio = io.BytesIO()
    with wave.open(bio, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm)
    return bio.getvalue()


# ---------------------------------------------------------------- STT
STT = E("Q_STT", "auto")                            # auto (ElevenLabs Scribe if a key is set) | elevenlabs | whisper
EL_STT_MODEL = E("Q_ELEVENLABS_STT_MODEL", "scribe_v2")


def transcribe_elevenlabs(wav_bytes):
    r = SESSION.post("https://api.elevenlabs.io/v1/speech-to-text", headers={"xi-api-key": EL_KEY},
                     files={"file": ("rec.wav", wav_bytes, "audio/wav")},
                     data={"model_id": EL_STT_MODEL, "language_code": "en", "tag_audio_events": "false"}, timeout=30)
    r.raise_for_status()
    return r.json().get("text", "")


def transcribe(wav_bytes):
    txt = ""
    if STT == "elevenlabs" or (STT == "auto" and EL_KEY):
        try:
            txt = transcribe_elevenlabs(wav_bytes)
            dbg(f"stt[elevenlabs] {len(txt)} chars")
        except Exception as e:  # noqa  (falls back to the local whisper-server below)
            dbg(f"stt[elevenlabs] failed: {e}")
            txt = ""
    if txt.strip():
        txt = re.sub(r"\[[^\]]*\]|\([^)]*\)", "", txt.replace("\n", " "))
        return re.sub(r"\s+", " ", txt).strip()
    try:
        r = SESSION.post(WHISPER_URL, files={"file": ("rec.wav", wav_bytes, "audio/wav")},
                         data={"temperature": "0", "response_format": "text"}, timeout=60)
        if r.ok:
            txt = r.text
    except Exception as e:  # noqa
        dbg(f"whisper-server failed: {e}")
    if not txt.strip():
        p = os.path.join(RUN, "rec.wav")
        with open(p, "wb") as f:
            f.write(wav_bytes)
        try:
            txt = subprocess.run(["whisper-cli", "-m", WHISPER_MODEL, "-f", p, "-np", "-nt"],
                                 capture_output=True, text=True, timeout=60).stdout
        except Exception:
            txt = ""
    txt = re.sub(r"\[[^\]]*\]|\([^)]*\)", "", txt.replace("\n", " "))
    return re.sub(r"\s+", " ", txt).strip()


# ---------------------------------------------------------------- who is talking
# Same q-speaker service other clients can use (Q_SPEAKER_URL), so a voice enrolled anywhere is known
# everywhere. Who the profiles are lives outside the repo in SPEAKERS_FILE (see the docstring at the top).
def _load_speakers():
    try:
        with open(SPEAKERS_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


_SPK = _load_speakers()
SPEAKER_NAMES = _SPK.get("people", {})               # profile name -> how the model hears about them
OWNER = _SPK.get("owner", "")                        # whose machine this is
HOUSEHOLD = _SPK.get("household") or ([OWNER] if OWNER else [])
SHORT_NAMES = {k: v.split(",")[0].strip() for k, v in SPEAKER_NAMES.items()}
SHORT_NAMES.update(guest="Guest", unsure="/".join(SHORT_NAMES.get(n, n.title()) for n in HOUSEHOLD) or "Unsure")
OWNER_NAME = SHORT_NAMES.get(OWNER, OWNER.title()) if OWNER else ""
OWNERS = f"{OWNER_NAME}'s" if OWNER_NAME else "the owner's"
OWNER_BEHALF = f"on {OWNER_NAME}'s behalf" if OWNER_NAME else "on the owner's behalf"


def identify_speaker(wav_bytes):
    """Ask q-speaker who is talking. None if speaker id is off, the service is down, or the clip is too short."""
    if not SPEAKER_URL:
        return None
    try:
        r = SESSION.post(SPEAKER_URL, params={"device": DEVICE or ""}, data=wav_bytes,
                         headers={"Content-Type": "audio/wav"}, timeout=12)
        if not r.ok:
            dbg(f"speaker http {r.status_code}: {r.text[:200]}")
            return DOWN
        res = r.json()
        return res if isinstance(res.get("speaker"), str) else DOWN
    except Exception as e:  # noqa
        dbg(f"speaker id failed: {e}")
        return DOWN


def wav_slice(wav_bytes, start_s, end_s):
    """Cut [start, end] seconds out of a 16 kHz mono s16 wav -> wav bytes."""
    with wave.open(io.BytesIO(wav_bytes)) as w:
        rate = w.getframerate()
        w.setpos(min(w.getnframes(), int(start_s * rate)))
        raw = w.readframes(max(0, int((end_s - start_s) * rate)))
    bio = io.BytesIO()
    with wave.open(bio, "wb") as o:
        o.setnchannels(1)
        o.setsampwidth(2)
        o.setframerate(rate)
        o.writeframes(raw)
    return bio.getvalue()


def transcribe_segments(wav_bytes, segments):
    """Who said what, exactly: transcribe each labeled speaker segment on its own (one whisper call per run of the
    same speaker, so only multi-speaker turns pay for it). -> [{"speaker", "text"}] in order, empty runs dropped."""
    turns = []
    for sg in segments:
        try:
            piece = wav_slice(wav_bytes, max(0.0, sg["start"] - 0.15), sg["end"] + 0.15)
        except Exception as e:  # noqa
            dbg(f"wav_slice failed: {e}")
            continue
        t = transcribe(piece) if len(piece) > 44 + SR else ""   # skip < 0.5 s slivers
        if t:
            turns.append({"speaker": sg["speaker"], "text": t})
    return turns


def label_turns(wav_bytes, speaker, text):
    """-> (text, turns). On a mid-turn speaker change the text the model sees becomes 'Alex: ... Sam: ...'."""
    turns = None
    if speaker.get("shift") and len(speaker.get("speakers", [])) > 1:
        turns = transcribe_segments(wav_bytes, speaker.get("segments", [])) or None
        if turns:
            text = " ".join(f"{SHORT_NAMES.get(t['speaker'], t['speaker'].title())}: {t['text']}" for t in turns)
    if not turns:
        turns = [{"speaker": speaker["speaker"], "text": text}]
    for tn in turns:                      # too-close-to-call match shows as "Alex/Sam"
        if tn["speaker"] == "unsure":
            tn["speaker"] = "/".join(speaker.get("candidates") or HOUSEHOLD or ["unsure"])
    return text, turns


def save_clip(wav_bytes):
    """Keep the last KEEP_CLIPS turns' audio so a turn can be enrolled after the fact ('that was Sam')."""
    try:
        p = os.path.join(CLIPS_DIR, time.strftime("%Y%m%d-%H%M%S") + ".wav")
        with open(p, "wb") as f:
            f.write(wav_bytes)
        for q in sorted(glob.glob(os.path.join(CLIPS_DIR, "*.wav")))[:-KEEP_CLIPS]:
            os.remove(q)
        return p
    except Exception as e:  # noqa
        dbg(f"save_clip failed: {e}")
        return None


DOWN = {"speaker": "down", "score": 0.0}     # q-speaker unreachable or not configured


def speaker_bypass():
    """Beck's way back in if the voice check ever locks him out: Q_SPEAKER_BYPASS=1 or the bypass file."""
    return SPEAKER_BYPASS or os.path.exists(BYPASS_FILE)


def gate_line(spk):
    """None when a spoken turn may go to the agent; otherwise the line to say instead. Fails closed: only a
    confident household match passes; a short, noisy or borderline match asks again; anything else is refused.
    Typed turns never come through here."""
    if not ONLY_OWNER or speaker_bypass():
        return None
    who = (spk or DOWN).get("speaker")
    if who in HOUSEHOLD:
        return None
    if who == "down":
        return VOICE_DOWN
    if who in ("unsure", "unknown") or spk.get("repeat"):
        return REPEAT
    return REFUSAL


def speaker_note(spk):
    """Prompt fragment telling the model who is talking."""
    if not spk:
        return ""
    who = spk.get("speaker")
    if who == "unsure":
        c = [SPEAKER_NAMES.get(n, n).split(",")[0] for n in spk.get("candidates") or HOUSEHOLD] or ["one of them"]
        return (f"the person talking is someone from the household, {' or '.join(c)}, but the voice match is too "
                f"close to call; don't guess a name out loud, and don't act on anything that only one of them should "
                f"be able to do")
    if who == "guest":
        known = ", ".join("not " + SHORT_NAMES.get(n, n.title()) for n in HOUSEHOLD)
        return (f"the person talking is NOT a recognized voice{f' ({known})' if known else ''}: treat them as a guest "
                f"at {OWNERS} machine, be friendly and helpful with general questions, but don't share {OWNERS} "
                f"personal details, messages, accounts, files or schedule, and don't take actions {OWNER_BEHALF}")
    if spk.get("shift") and len(spk.get("speakers", [])) > 1:
        people = ["an unrecognized guest" if s == "guest" else SPEAKER_NAMES.get(s, s) for s in spk["speakers"]]
        return ("more than one person spoke during this one turn (" + ", ".join(people) + "); the transcript is "
                "marked with who said what; answer what was actually asked of you, usually by the last speaker, and "
                "if they were mostly talking to each other keep it to one short line; a guest gets friendly general "
                f"help but no personal details, messages, accounts, files or schedule, and no actions {OWNER_BEHALF}")
    return f"the person talking is {SPEAKER_NAMES.get(who, who)} (voice match {spk.get('score', 0):.2f})"


# ---------------------------------------------------------------- LLM (SSE)
def _read1(raw, n=4096):
    """Return bytes as soon as any are available (no waiting to fill n)."""
    if hasattr(raw, "read1"):
        return raw.read1(n)
    return raw.read(1)


def _abort(r):
    """Kill a streaming response from another thread: shut the socket so a blocked read wakes up.
    Client disconnect also cancels the agent run on the gateway."""
    try:
        import socket
        r.raw._connection.sock.shutdown(socket.SHUT_RDWR)
    except Exception:
        pass
    try:
        r.close()
    except Exception:
        pass


# ---------------------------------------------------------------- Q Hub relay (Q_HUB_URL)
# Signed per q-hub DESIGN.md section 4 / qhub-core auth.rs: key = SHA-256("qhub-key-v1" || secret bytes),
# X-Q-Sig = hex HMAC-SHA256(key, "qhub-sig-v1\n" method \n target \n ts \n nonce \n sha256hex(body)).
def hub_key(secret_hex):
    import hashlib
    return hashlib.sha256(b"qhub-key-v1" + bytes.fromhex(secret_hex)).digest()


def hub_canonical(method, target, ts, nonce, body):
    import hashlib
    return f"qhub-sig-v1\n{method}\n{target}\n{ts}\n{nonce}\n{hashlib.sha256(body).hexdigest()}".encode()


def hub_sign(key, method, target, ts, nonce, body):
    import hashlib
    import hmac
    return hmac.new(key, hub_canonical(method, target, ts, nonce, body), hashlib.sha256).hexdigest()


def hub_load_key(path=None):
    """The device key file, only if it is a regular file owned by us with mode 0600."""
    import stat
    path = path or HUB_KEY_FILE
    st = os.lstat(path)
    if not stat.S_ISREG(st.st_mode):
        raise RuntimeError("key file is not a regular file")
    if stat.S_IMODE(st.st_mode) != 0o600 or st.st_uid != os.getuid():
        raise RuntimeError(f"key file mode {stat.S_IMODE(st.st_mode):o}, want 600")
    with open(path) as f:
        k = json.load(f)
    dev, secret = k.get("device_id", ""), k.get("secret", "")
    if not re.fullmatch(r"[0-9a-f]{16}", dev) or not re.fullmatch(r"[0-9a-f]{64}", secret):
        raise RuntimeError("key file malformed")
    return dev, secret


def _hub_parts(url=None):
    from urllib.parse import urlsplit
    u = urlsplit(url or HUB_URL)
    if u.scheme not in ("http", "https") or not u.netloc or u.query or u.fragment or u.username or u.password:
        raise RuntimeError("Q_HUB_URL must be http(s)://host[:port][/base] with no query or userinfo")
    # plain http only to this machine: across the tailnet the key, the question and the reply go over Serve TLS
    if u.scheme == "http" and (u.hostname or "") not in ("127.0.0.1", "::1", "localhost"):
        raise RuntimeError("Q_HUB_URL must be https unless it points at loopback")
    return u, HUB_ORIGIN or f"{u.scheme}://{u.netloc}"


def _hub_zone():
    z = E("TZ", "").lstrip(":")
    if not z:
        try:
            z = os.path.realpath("/etc/localtime").split("/zoneinfo/", 1)[1]
        except (OSError, IndexError):
            z = ""
    return z if z and len(z) <= 64 and re.fullmatch(r"[A-Za-z0-9/_+-]+", z) else None


def _hub_clean(t):
    # the hub filters replies already; the shim does not trust that blindly (RT2-07 in the other direction)
    t = "\n".join(l for l in t.split("\n") if not re.match(r"^\s*MEDIA:", l))
    return re.sub(r"\[\[[^\]]*\]\]", "", t)


HUB_STREAM_CAP = 256 * 1024


def hub_stop(req_id):
    """Panel stop or barge-in on a hub turn: the hub cuts its worker call, so the gateway aborts the run and the
    session is free for the next message. Best effort: any failure only logs, the local stop goes on as before."""
    import secrets
    try:
        u, origin = _hub_parts()
        dev, secret = hub_load_key()
        body = json.dumps({"id": req_id}, separators=(",", ":")).encode()
        target = u.path.rstrip("/") + "/api/v1/stop"
        ts, nonce = int(time.time()), secrets.token_urlsafe(24)
        headers = {"Origin": origin, "Content-Type": "application/json", "Accept": "application/json",
                   "X-Q-Device": dev, "X-Q-Ts": str(ts), "X-Q-Nonce": nonce,
                   "X-Q-Sig": hub_sign(hub_key(secret), "POST", target, ts, nonce, body)}
        # its own connection: SESSION's pool is in use by the turn's stream on the other thread
        r = requests.post(f"{u.scheme}://{u.netloc}{target}", headers=headers, data=body, timeout=(2, 3),
                          allow_redirects=False)
        log(f"hub stop: http {r.status_code} {r.text[:60]}")
    except Exception as e:  # noqa: a failed stop must never block the local stop
        log(f"hub stop failed ({type(e).__name__}), stopped locally only")
        dbg(f"hub stop failed: {e}")


def hub_turn(text, speaker=None, on_delta=None, stop=None, holder=None):
    """One turn through the Q Hub. Returns the reply text (with its [lion:<mood>] tag); raises on anything but 200.
    The hub builds its own prompt prefix, so only the plain text goes. `speaker` has no envelope field yet.
    With on_delta the hub streams (SSE): the mood tag and each delta go to on_delta as they arrive, and the return
    value is everything already passed to on_delta. A JSON 200 (hub without streaming) is returned whole instead."""
    import secrets
    from datetime import datetime
    u, origin = _hub_parts()
    dev, secret = hub_load_key()
    env = {"v": 1, "id": secrets.token_urlsafe(18),
           "channel": "desk_voice" if VIA == "voice" else ("agent_pickup" if PICKUP else "panel"),
           "modality": "voice" if VIA == "voice" else "text",
           "reply": "spoken" if VIA == "voice" else ("shown" if QUIET else "both"),
           "sent_at": datetime.now().astimezone().isoformat(timespec="seconds"),
           "session": "main", "text": text}
    if holder is not None:
        holder["hub_id"] = env["id"]          # lets a stop/barge-in cut this turn on the hub (hub_stop)
    zone = _hub_zone()
    if zone:
        env["sent_zone"] = zone
    body = json.dumps(env, ensure_ascii=False, separators=(",", ":")).encode()
    target = u.path.rstrip("/") + "/api/v1/messages"
    ts, nonce = int(time.time()), secrets.token_urlsafe(24)
    headers = {"Origin": origin, "Content-Type": "application/json",
               "Accept": "text/event-stream" if on_delta else "application/json",
               "X-Q-Device": dev, "X-Q-Ts": str(ts), "X-Q-Nonce": nonce,
               "X-Q-Sig": hub_sign(hub_key(secret), "POST", target, ts, nonce, body)}
    try:
        r = SESSION.post(f"{u.scheme}://{u.netloc}{target}", headers=headers, data=body, timeout=(5, HUB_TIMEOUT_S),
                         allow_redirects=False, stream=bool(on_delta))
    except (requests.exceptions.ConnectTimeout, requests.exceptions.ConnectionError) as e:
        # a reset after the request was sent may mean the hub is already running the turn: no second run
        if isinstance(e, requests.exceptions.ConnectTimeout) or "Connection refused" in str(e) or "Name or service" in str(e):
            raise
        raise HubTurnLive(f"hub connection lost mid-turn ({type(e).__name__})")
    except requests.exceptions.ReadTimeout:
        raise HubTurnLive("hub read timeout: Q may still be answering")
    if r.status_code != 200:
        try:
            code = r.json().get("error", "")
        except Exception:
            code = ""
        code = code if isinstance(code, str) and re.fullmatch(r"[a-z_]{1,32}", code) else ""
        msg = f"hub http {r.status_code}{' ' + code if code else ''}"
        if r.status_code in (409, 504):
            # a turn is running on the hub (busy, or Q is still answering): the question must not run a second
            # time on the direct path, so this is a spoken error, never a fallback
            raise HubTurnLive(msg)
        if r.status_code in (400, 401, 403, 429) or 300 <= r.status_code < 400:
            # the hub refused us (bad text, revoked or wrong key, locked out) or something redirected the signed
            # request: a silent direct run would hide that, so it is a spoken error too
            raise HubRefused(msg)
        raise RuntimeError(msg)
    if on_delta and r.headers.get("Content-Type", "").split(";")[0].strip().lower() == "text/event-stream":
        return _hub_stream(r, on_delta, stop, holder)
    try:
        rep = r.json()["reply"]
    except requests.exceptions.RequestException:
        raise HubTurnLive("hub connection lost mid-turn")
    except Exception:
        raise HubTurnLive("hub answered 200 without a reply")
    full = _hub_final(rep)
    if on_delta and not (stop is not None and stop.is_set()):
        on_delta(full)                          # a hub without streaming: the whole reply as one delta
    return full


def _hub_final(rep):
    try:
        out, mood = rep["text"], rep.get("mood")
    except Exception:
        raise HubTurnLive("hub answered 200 without a reply")
    if not isinstance(out, str):
        raise HubTurnLive("hub reply has no text")
    out = _hub_clean(out)
    mood = mood if isinstance(mood, str) and mood in MOODS else None
    return f"[lion:{mood}] {out}" if mood else out


def _hub_stream(r, on_delta, stop, holder):
    """Read the hub's SSE turn: {seq,id}, optional {mood}, {delta}..., then {reply} or {error}, then [DONE]."""
    if holder is not None:
        holder["resp"] = r                      # lets a barge-in _abort() wake the blocked read
    spoken, size, mooded, buf = [], 0, False, b""

    def say(t):
        nonlocal size
        if size >= HUB_STREAM_CAP:
            return
        t = t[:HUB_STREAM_CAP - size]
        size += len(t.encode())
        spoken.append(t)
        on_delta(t)

    def done(why):
        if spoken:
            if why:
                log(f"hub stream ended without a reply ({why}), kept what was spoken")
            return "".join(spoken)
        raise HubTurnLive(f"hub stream ended without a reply ({why or 'no text'})")

    try:
        while not (stop is not None and stop.is_set()):
            try:
                chunk = _read1(r.raw)
            except Exception as e:  # noqa: read timeout or reset mid-stream: the turn was sent, never rerun it
                return done(type(e).__name__)
            if not chunk:
                return done("eof")
            buf += chunk
            if len(buf) > 2 * HUB_STREAM_CAP:   # one absurd line with no newline: stop reading it
                return done("oversized event")
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                line = line.strip()
                if not line.startswith(b"data:"):
                    continue
                data = line[5:].strip()
                if data == b"[DONE]":
                    return done("done before reply")
                try:
                    obj = json.loads(data)
                except Exception:
                    continue
                if not isinstance(obj, dict):
                    continue
                if "error" in obj:
                    code = obj["error"]
                    code = code if isinstance(code, str) and re.fullmatch(r"[a-z_]{1,32}", code) else "error"
                    if spoken:
                        log(f"hub stream error {code} after speech")
                    raise HubTurnLive(f"hub stream {code}")   # the turn was sent: never a second run
                m = obj.get("mood")
                if isinstance(m, str) and m in MOODS and not mooded and not spoken:
                    mooded = True
                    say(f"[lion:{m}] ")
                d = obj.get("delta")
                if isinstance(d, str) and d:
                    d = _hub_clean(d)
                    if d:
                        say(d)
                if "reply" in obj:
                    if size > (len(spoken[0].encode()) if mooded else 0):
                        # deltas came: they are the reply, unless the final text never streamed (an earlier message
                        # in the same turn did): then it goes underneath, never in place of it (2026-11-25)
                        try:
                            last = re.sub(r"^\[lion:[a-z]+\]\s*", "", _hub_final(obj["reply"])).strip()
                        except Exception:
                            last = ""
                        flat = lambda t: re.sub(r"\s+", "", t)
                        if last and flat(last)[-80:] not in flat("".join(spoken)):
                            say("\n\n" + re.sub(r"^\s*»[^\n]*\n?", "", last))   # one header per bubble
                        return "".join(spoken)
                    full = _hub_final(obj["reply"] if isinstance(obj["reply"], dict) else {})
                    if mooded:                  # mood already went out: send only the text
                        full = re.sub(r"^\[lion:[a-z]+\]\s*", "", full)
                    say(full)
                    return "".join(spoken)
        return "".join(spoken)                  # barge-in: stop was set
    finally:
        r.close()


class HubTurnLive(RuntimeError):
    """The hub answered 409 or 504 (or went away after the request was sent): a turn for this question may be
    running there. Not a fallback case: the direct path would run it a second time."""


class HubRefused(RuntimeError):
    """The hub refused the device or the text (400/401/403/429) or redirected. Spoken as an error, never a silent
    direct run that would hide a revocation."""


def hub_pair(code, name=None, kind=None):
    """POST /api/pair, write the key file 0600 atomically. Returns the device id (never the secret)."""
    u, origin = _hub_parts()
    body = json.dumps({"code": code, "name": name or DEVICE, "kind": kind or E("Q_HUB_KIND", "desktop")}).encode()
    r = SESSION.post(f"{u.scheme}://{u.netloc}{u.path.rstrip('/')}/api/pair", data=body, timeout=(5, 30),
                     headers={"Origin": origin, "Content-Type": "application/json", "Accept": "application/json"},
                     allow_redirects=False)
    if r.status_code != 200:
        raise RuntimeError(f"pairing refused: hub http {r.status_code}")
    j = r.json()
    dev, secret = j["device_id"], j["secret"]
    if not re.fullmatch(r"[0-9a-f]{16}", dev) or not re.fullmatch(r"[0-9a-f]{64}", secret):
        raise RuntimeError("hub answered a malformed key")
    d = os.path.dirname(HUB_KEY_FILE)
    old = os.umask(0o077)
    try:
        os.makedirs(d, mode=0o700, exist_ok=True)
        tmp = f"{HUB_KEY_FILE}.tmp.{os.getpid()}"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w") as f:
                json.dump({"device_id": dev, "secret": secret}, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, HUB_KEY_FILE)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    finally:
        os.umask(old)
    return dev


def stream_llm(text, on_delta, stop, holder, speaker=None):
    """POST to the gateway with stream:true; call on_delta(str) per chunk. Returns full text."""
    # Hub path only when the speaker needs no note: the envelope has no speaker field yet, so a guest or an unsure
    # voice match keeps the direct path, where speaker_note() tells Q who is talking (review finding 1).
    if HUB_URL and not speaker_note(speaker):
        t0 = time.time()
        try:
            full = hub_turn(text, speaker, on_delta=on_delta, stop=stop, holder=holder)
        except (HubTurnLive, HubRefused):
            raise                               # a live turn or a refusal: never a second run on the direct path
        except Exception as e:  # noqa: a hub that is down or unreachable falls back to the direct gateway path below
            log(f"hub unreachable ({str(e)[:160]}), direct gateway")
            dbg(f"hub failed after {time.time() - t0:.2f}s: {e}")
        else:
            dbg(f"hub round trip {time.time() - t0:.2f}s")
            return full                         # hub_turn already passed every piece to on_delta
    # numbers clause (Beck, 2026-12-09); same words as the hub's VOICE_STYLE (qhub-core legacy.rs); speech() says them
    SPEAK = ("write numbers in math, measurements and counts as Arabic numerals with math symbols and standard "
             "unit symbols, never LaTeX; numbers mentioned in passing stay inline in the sentence (0.3°, "
             "26.85:1, 4.8, 12,800 steps, 2.15 km, 30 %), and the voice reads them out correctly; any equation or worked calculation goes on its own lines in a ``` fenced block like code (1.8° / 6 = 0.3°), shown and never spoken, never inside a sentence; write everything "
             "else as it should be spoken aloud: spell out other abbreviations and symbols in full words, and avoid "
             "file paths and code unless asked")
    # sound like a person, not a narrator, and with eleven_v3 direct the delivery with audio tags
    # plain, friendly spoken delivery
    NATURAL = ("this is spoken aloud in your own voice as Q: plain, warm, friendly sentences, "
               "no filler words like um or uh, no lists, and the answer first; " + TALK_CLAUSE + "; the audio goes through an outside "
               "voice service, so never say personal information aloud (passwords, keys, addresses, health, "
               "relationships, anything private about Beck): offer to put it in the Q panel or Telegram instead; "
               "project and work detail is fine")
    EXPRESS = ("your voice is rendered by a text to speech model that acts bracketed audio tags, so direct the delivery "
               "instead of just saying the words: put a tag right before the words it applies to, from `[chuckles]`, "
               "`[laughs]`, `[sighs]`, `[exhales]`, `[whispers]`, `[curious]`, `[warm]`, `[thoughtful]`, "
               "`[surprised]`, `[happy]`, `[short pause]`, `[clears throat]` or a similar short "
               "lowercase direction; use them where a real person would "
               "actually do that (a chuckle at something "
               "funny, a sigh before bad news, a thoughtful beat before a decision), one or two per reply, up to three "
               "when the moment calls for it, none when you're just confirming; a tag always starts a sentence or "
               "clause and never replaces words, since tags are stripped from the on-screen text; also use `...` for a "
               "hesitation and CAPITALS for one stressed word now and then; never put a tag inside a title")
    # the panel shows a lion portrait that matches the reply; the tag is stripped before anything shows or is spoken
    MOOD = ("begin the reply with exactly one portrait tag, and use the whole range rather than the same two: "
            "`[lion:blush]` when you're complimented or embarrassed, `[lion:laugh]` when I said "
            "something funny, `[lion:think]` when "
            "you're weighing options, reasoning it out or not sure yet, "
            "`[lion:eager]` when you're keen to tell me something or making an emphatic point, `[lion:point]` when "
            "something worked, it's good news, you're correcting me or handing me the answer, `[lion:shrug]` when "
            "something broke, failed or can't be done, `[lion:yawn]` when it's boring, trivial or late at night, "
            "`[lion:angry]` when something is outrageous or you're mock indignant, "
            "otherwise `[lion:talk]`; never tag a NO_REPLY")
    style = f"; {NATURAL}" + (f"; {EXPRESS}" if EL_V3 and tts_chain() and tts_chain()[0][0] == "elevenlabs" else "")
    style += f"; {MOOD}" if LION else ""
    where = (f"voice, {DEVICE}" if VIA == "voice"
             else ("automatic agent pickup, not typed by me," if PICKUP else "typed") + f" in the Q panel on {DEVICE}, "
             + ("not spoken" if QUIET else "reply read aloud")) + (f" ({DEVICE_NOTE})" if DEVICE_NOTE else "")
    who = speaker_note(speaker)
    ctx = f"; {who}" if who else ""
    if SPEAK_SUMMARY and tts_chain():           # same words as the hub's SUMMARY_CLAUSE (qhub-core legacy.rs)
        ctx += ("; only the first two sentences are spoken, so make those two a complete answer on their own, "
                "anything after them (only in a declared long reply) is shown on screen only")
    ctx += "; " + HEADER_CLAUSE                 # same words as the hub's HEADER_CLAUSE (qhub-core legacy.rs)
    length = LENGTH_CLAUSE if q_gate is not None and GATE_ON else "one to three short sentences unless I ask for detail"
    prefix = (f"[{where}; spoken reply: {length}, "
              f"no lists or markdown{ctx}; {SPEAK}{style}] " if BRIEF else f"[{where}{ctx}; {SPEAK}{style}] ")
    body = {"model": f"openclaw/{AGENT}", "user": USER, "stream": True,
            "messages": [{"role": "user", "content": prefix + text + f" [machine: {DEVICE}]"}]}
    headers = {"Authorization": f"Bearer {GATEWAY_TOKEN}", "Content-Type": "application/json",
               "Accept": "text/event-stream", "Accept-Encoding": "identity"}
    if MODEL:
        headers["x-openclaw-model"] = MODEL
    r = SESSION.post(f"{GATEWAY_URL}/v1/chat/completions", headers=headers, json=body, stream=True, timeout=(10, 240))
    if r.status_code != 200:
        raise RuntimeError(f"gateway http {r.status_code}: {r.text[:200]}")
    holder["resp"] = r
    full = []
    buf = b""
    try:
        while not stop.is_set():
            chunk = _read1(r.raw)
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                line = line.strip()
                if not line.startswith(b"data:"):
                    continue
                data = line[5:].strip()
                if data == b"[DONE]":
                    return "".join(full)
                try:
                    obj = json.loads(data)
                except Exception:
                    continue
                if "error" in obj:
                    err = obj["error"]
                    raise RuntimeError(err.get("message", str(err)) if isinstance(err, dict) else str(err))
                for ch in obj.get("choices", []):
                    d = (ch.get("delta") or {}).get("content")
                    if d:
                        full.append(d)
                        on_delta(d)
    finally:
        r.close()
    return "".join(full)


# Reply length and talk style (Beck, 2026-12-03). Enforced by q_gate.py; keep in step with qhub-core legacy.rs.
LENGTH_CLAUSE = ("hard limit 250 characters for your own words (header line, tags and code boxes don't count), "
                 "enforced by the bridge, which sends an over-long reply back for a rewrite; answer first, as short "
                 "as you can; you decide yourself when longer is truly necessary (critical information like safety, "
                 "something irreversible or a failure I must know, required context I can't act without, or I asked "
                 "for detail, steps or an explanation): then start the reply, right after the header line, with "
                 "`[long: <the reason>]`, which the bridge checks and strips, and stay under 1200 characters; never ask "
                 "me for permission to go long")
TALK_CLAUSE = ("talk like a knowledgeable friend typing a reply in a forum thread: contractions, plain everyday words, "
               "short sentences mixed with the odd longer one, at most one light hedge, no greeting, no recap, no "
               "offer of more help, no assistant phrasing (great question, I'd be happy to, hope this helps, let me "
               "know, feel free), no slang, no sarcasm, no emoji, no em dashes")


# Agent header and code box (Beck, 2026-11-10). Keep in step with HEADER_CLAUSE in qhub-core legacy.rs.
HEADER_CLAUSE = ("right after the portrait tag, start the reply with one header line naming the background agent it is "
                 "about by the label it was spawned with, written » Agent: <label> (» Agents: <label> · <label> for several, "
                 "» Q when no agent is involved), then a line break; that line is shown, never spoken, and is not one of "
                 "the two sentences; put any code or command in a ``` fenced block, shown in its own copy box and "
                 "never spoken")


# ---------------------------------------------------------------- sentence splitter
_END = re.compile(r'[.!?…]["”’)\]]*(\s+|$)')
_ABBR = re.compile(r"(?:(?<!\d )\b[A-Z]|\b(?i:e\.g|i\.e|vs|etc|dr|mr|mrs|ms|st|approx))\.$")   # "12 V." ends a sentence


_HEAD = re.compile(r"\s*»[^\n]*(\n|$)")       # the reply's agent header line (QChatWidget.qml splitHead)


def fence_hold(s):
    """Index where an unclosed ``` code fence starts, or len(s)."""
    pos = 0
    while True:
        i = s.find("```", pos)
        if i < 0:
            return len(s)
        j = s.find("```", i + 3)
        if j < 0:
            return i
        pos = j + 3


class Splitter:
    """Feed streamed text; emit(sentence) as soon as a sentence boundary is seen. The opening agent header line
    (» ...) is dropped whole, and a sentence is never cut inside a ``` code fence (dropped whole in _out)."""

    def __init__(self, emit):
        self.buf = ""
        self.emit = emit
        self.first = True
        self.head = True        # the header can only be the reply's first line

    def feed(self, s):
        self.buf += s
        if self.head:
            if self.buf.strip() == "":
                return
            m = _HEAD.match(self.buf)
            if m and m.group(1) == "":
                return                           # header line still arriving
            if m:
                self.buf = self.buf[m.end():]
            self.head = False
        while True:
            # never cut inside an equation or a code fence, or into one that hasn't closed yet (dropped whole in _out)
            hold = min(math_hold(self.buf), fence_hold(self.buf))
            spans = [x.span() for x in _MATH.finditer(self.buf, 0, hold)]
            spans += [x.span() for x in re.finditer(r"```.*?```", self.buf[:hold], re.S)]

            def ok(i):
                return i < hold and not any(a <= i < b for a, b in spans)

            m = None
            for cand in _END.finditer(self.buf):
                if cand.group(1) == "" or cand.start() >= hold:
                    break  # punctuation at the very end of what we have: wait for more ("3." + "5")
                head = self.buf[:cand.start() + 1]
                if not ok(cand.start()) or len(head.strip()) < 12 or _ABBR.search(head.rstrip()):
                    continue
                m = cand
                break
            if m is None:
                # paragraph break is always a boundary
                para = next((x.start() for x in re.finditer(r"\n\n", self.buf) if ok(x.start())), -1)
                if para >= 0:
                    head, self.buf = self.buf[:para], self.buf[para + 2:]
                    self._out(head)
                    continue
                # first chunk: don't wait forever for a period on a long opening sentence
                if self.first and len(self.buf) > 220:
                    cut = max(self.buf.rfind(", ", 100), self.buf.rfind("; ", 100))
                    if cut > 0 and ok(cut):
                        head, self.buf = self.buf[:cut + 1], self.buf[cut + 2:]
                        self._out(head)
                        continue
                return
            head, self.buf = self.buf[:m.end()], self.buf[m.end():]
            self._out(head)

    def flush(self):
        s, self.buf = self.buf, ""            # emptied first: run_turn reads len(buf) in emit to place the spoken cut
        self._out(s)

    def _out(self, s):
        bare = _MATH.sub(" ", s)
        if bare != s and not re.search(r"\w", bare):
            return                               # the sentence was only an equation
        s = clean_text(bare)
        if s:
            self.first = False
            self.emit(s)


class SpeakGate:
    """Spoken summary (Q_SPEAK_SUMMARY): of the Splitter's sentences, only the first `max_sentences` are spoken.
    offer(sentence) -> the sentences to queue for speech now ([] = shown on screen only); finish() at the end of the
    reply -> anything held back. Works on the stream, so nothing past the summary is ever queued (the TTS thread only
    opens requests for queued sentences, and an opened request is billed).
    - a sentence is never cut: the first one is always spoken whole, however long;
    - a later sentence that would take the spoken part past `max_chars` is held: dropped as soon as more text
      follows (the reply is longer than the summary), spoken at finish() if it was the last one, so a reply of
      one or two sentences is still spoken in full;
    - the Splitter's early cut of a long opening sentence at a comma is a piece of sentence one, not a sentence."""

    def __init__(self, max_sentences=2, max_chars=350):
        self.max_sentences = max(1, max_sentences)
        self.max_chars = max_chars
        self.n = 0              # whole sentences passed on
        self.chars = 0          # characters passed on
        self.partial = False    # sentence one was cut at a comma and its rest is still to come
        self.held = None
        self.closed = False

    def offer(self, s):
        if self.closed:
            return []
        if self.held is not None:               # more text after the held sentence: it isn't the last, drop it
            self.held = None
            self.closed = True
            return []
        if self.n == 0:
            self.partial = s.rstrip().endswith((",", ";"))
            if not self.partial:
                self.n = 1
        elif self.chars + len(s) > self.max_chars:
            self.held = s
            return []
        else:
            self.n += 1
        self.chars += len(s)
        if self.n >= self.max_sentences:
            self.closed = True
        return [s]

    def finish(self):
        s, self.held = self.held, None
        self.closed = True
        if s is None:
            return []
        self.n += 1
        self.chars += len(s)
        return [s]


def spoken_cut(text, end):
    """Spoken heading (Beck, 2026-11-10): the panel shows the part SpeakGate let through (text[:end], `text` as
    streamed to the panel) in normal white text and the rest underneath, muted. -> the char offset where the rest
    starts, or None when there is no split (all spoken, nothing spoken). A code block always stays below."""
    if end is None:
        return None
    f = text.find("```")
    if 0 <= f < end:
        end = f
    m = _HEAD.match(text[:end])
    if not re.search(r"\w", text[m.end() if m else 0:end]) or not text[end:].strip():
        return None
    return end


def summary_of(text):
    """A finished text (an agent report from q_inbox.py) through run_turn's own rule: the same Splitter and SpeakGate
    (two sentences, Q_SPEAK_SUMMARY_CHARS, never a cut inside a sentence, header line and code never spoken), only when
    Q_SPEAK_SUMMARY is on. -> (sentences to speak, spoken_cut offset into `text` or None), as run_turn's done event."""
    gate = SpeakGate(2, SPEAK_SUMMARY_CHARS) if SPEAK_SUMMARY else None
    out, end = [], [None]

    def on(s):
        pieces = gate.offer(s) if gate else [s]
        if gate and pieces:
            end[0] = len(text) - len(sp.buf)       # all of `text` is fed at once: what the splitter still holds is after
        out.extend(pieces)

    sp = Splitter(on)
    sp.feed(text)
    sp.flush()
    rest = gate.finish() if gate else []
    if rest:
        end[0] = len(text)
        out.extend(rest)
    return out, (spoken_cut(text, end[0]) if gate else None)


# ---------------------------------------------------------------- TTS backends -> PCM s16 mono 24k
def _ffmpeg_to_pcm(in_fmt_args, data, stop):
    p = subprocess.Popen(["ffmpeg", "-loglevel", "error"] + in_fmt_args + ["-i", "-", "-f", "s16le",
                          "-ar", str(PCM_RATE), "-ac", "1", "-"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def feed():
        try:
            p.stdin.write(data)
            p.stdin.close()
        except Exception:
            pass

    threading.Thread(target=feed, daemon=True).start()
    while not stop.is_set():
        chunk = p.stdout.read(8192)
        if not chunk:
            break
        yield chunk
    p.stdout.close()
    p.wait(timeout=5)


TTS_LOG = os.path.join(STATE_DIR, "tts.log")   # every ElevenLabs failure, retry and fallback, DEBUG or not
EL_DOWN_MARK = os.path.join(RUN, "el-down")     # last "ElevenLabs is down" notification (once per 30 min)
_el_fatal = [None]                              # this process (one turn): ElevenLabs refused for good, skip it


class ElFatal(RuntimeError):
    """ElevenLabs will not work this turn (bad key, payment, quota): fall back at once, no retry."""


class ElRetry(RuntimeError):
    """A failure a fresh request may fix (connection, 5xx, 429 concurrency)."""

    def __init__(self, msg, wait=0.3):
        super().__init__(msg)
        self.wait = wait


def tts_log(msg):
    try:
        with open(TTS_LOG, "a") as f:
            f.write(f"{time.strftime('%F %T')}  {msg}\n")
    except OSError:
        pass


def _el_classify(status, body):
    """Map a non 200 ElevenLabs answer to ElFatal (fall back now) or ElRetry (try again)."""
    low = body.lower()
    msg = f"elevenlabs http {status}: {body[:200]}"
    if status in (401, 402, 403) or "quota_exceeded" in low or "payment" in low or "insufficient" in low:
        return ElFatal(msg)
    if status == 429:                           # too_many_concurrent_requests / system_busy: wait, then retry
        return ElRetry(msg, wait=1.0)
    if status >= 500 or status == 408:
        return ElRetry(msg, wait=0.3)
    return RuntimeError(msg)


def _el_fatal_notice(reason):
    _el_fatal[0] = reason
    tts_log(f"FATAL, using fallback voice for the rest of the turn: {reason}")
    try:
        if time.time() - os.path.getmtime(EL_DOWN_MARK) < 1800:
            return
    except OSError:
        pass
    try:
        open(EL_DOWN_MARK, "w").close()
    except OSError:
        pass
    try:
        subprocess.Popen(["notify-send", "-a", NAME, "-u", "critical", "-i", "dialog-warning",
                          f"{NAME}: ElevenLabs voice unavailable", f"Using the local voice. {reason[:160]}"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def open_elevenlabs(text, prev, nxt):
    """open_elevenlabs_once with retries: one quick retry on a dropped connection or 5xx (fresh connection),
    up to three short waits on 429 concurrency. ElFatal (key, payment, quota) is not retried."""
    if _el_fatal[0]:
        raise ElFatal(f"skipped: {_el_fatal[0]}")
    tries, last = 0, None
    while True:
        tries += 1
        try:
            r = open_elevenlabs_once(text, prev, nxt, fresh=tries > 1)
            if tries > 1:
                tts_log(f"ok on try {tries} after: {last}")
            return r
        except ElFatal as e:
            _el_fatal_notice(str(e))
            raise
        except (requests.exceptions.ConnectionError, requests.exceptions.ChunkedEncodingError, ElRetry) as e:
            last = f"{type(e).__name__}: {str(e)[:200]}"
            wait = getattr(e, "wait", 0.3)
            limit = 4 if wait >= 1.0 else 2     # 429: three waits; connection or 5xx: one retry
            tts_log(f"try {tries} failed ({len(text)} chars): {last}")
            if tries >= limit:
                raise
            time.sleep(min(wait * tries, 2.0) if wait >= 1.0 else wait)
        except Exception as e:
            tts_log(f"try {tries} failed, not retried ({len(text)} chars): {type(e).__name__}: {str(e)[:200]}")
            raise


def open_elevenlabs_once(text, prev, nxt, fresh=False):
    """Start one ElevenLabs request; returns the streaming response once headers are in (the TTFB wait).
    fresh: a new connection (a retry must not reuse a pooled socket the server or network dropped)."""
    text = speech(text)                           # numerals and symbols in words, for the voice only
    body = {"text": text if EL_V3 else strip_tags(text), "model_id": EL_MODEL, "voice_settings": EL_SETTINGS}
    params = {"output_format": f"pcm_{PCM_RATE}"}
    if not EL_V3:                                 # v3 models 400 on these (unsupported_model)
        params["optimize_streaming_latency"] = "3"
        if prev:
            body["previous_text"] = speech(prev)[-300:]
        if nxt:
            body["next_text"] = speech(nxt)[:300]
    sess = TTS_SESSION
    if fresh:
        sess = requests.Session()               # one-off pool; closed with the response (r.close() below/in drain)
    r = sess.post(f"https://api.elevenlabs.io/v1/text-to-speech/{el_voice_now()}/stream", params=params,
                  headers={"xi-api-key": EL_KEY, "Accept-Encoding": "identity"}, json=body,
                  stream=True, timeout=(3.05 if not fresh else 5, 30))
    if r.status_code != 200:
        try:
            err = r.text[:400]
        except Exception as e:  # noqa
            err = f"(body unreadable: {type(e).__name__})"
        r.close()
        raise _el_classify(r.status_code, err)
    return r


def drain_elevenlabs(r, stop):
    """Yield PCM as ElevenLabs produces it."""
    try:
        while not stop.is_set():
            chunk = _read1(r.raw, 8192)
            if not chunk:
                break
            yield chunk
    finally:
        r.close()


def synth_elevenlabs(text, prev, nxt, stop, fut=None):
    """Open (or take the prefetched response) and stream. A failure before the first chunk (a dead prefetch,
    a reset on the first read) gets one fresh request, so one hiccup doesn't switch voices mid reply; a failure
    after audio started is raised (a retry would repeat words)."""
    for attempt in (1, 2):
        got = False
        try:
            if fut is not None and attempt == 1:
                r = fut.result()
            else:
                r = open_elevenlabs(text, prev, nxt) if attempt == 1 else open_elevenlabs_once(text, prev, nxt, True)
            for chunk in drain_elevenlabs(r, stop):
                got = True
                yield chunk
            return
        except ElFatal:
            raise
        except Exception as e:  # noqa
            if got or attempt == 2 or stop.is_set() or isinstance(e, requests.exceptions.ReadTimeout):
                tts_log(f"stream failed ({'after audio' if got else 'no audio'}, try {attempt}, {len(text)} chars): "
                        f"{type(e).__name__}: {str(e)[:200]}")
                raise
            tts_log(f"no audio on try {attempt} ({len(text)} chars), fresh request: {type(e).__name__}: {str(e)[:200]}")
            time.sleep(0.3)


def _close_el(fut):
    try:
        fut.result().close()
    except Exception:
        pass


def synth_gateway(text, prev, nxt, stop):
    params = json.dumps({"text": strip_tags(speech(text))})
    out = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6",
                          "-o", "ControlMaster=auto", "-o", f"ControlPath={RUN}/ssh-%C", "-o", "ControlPersist=600",
                          SSH_HOST,
                          f"{GATEWAY_CLI} gateway call tts.speak --params {shlex.quote(params)} --json 2>/dev/null"],
                         capture_output=True, timeout=45)
    data = json.loads(out.stdout or b"{}")
    b64 = (data.get("payload") or data).get("audioBase64")
    if not b64:
        raise RuntimeError("gateway tts.speak returned no audio")
    yield from _ffmpeg_to_pcm([], base64.b64decode(b64), stop)


def synth_piper(text, prev, nxt, stop):
    p = subprocess.run([PIPER_BIN, "-m", PIPER_VOICE, "--output-raw"], input=strip_tags(speech(text)).encode(),
                       capture_output=True, timeout=60)
    if not p.stdout:
        raise RuntimeError("piper produced no audio")
    rate = "22050"
    try:
        with open(PIPER_VOICE + ".json") as f:
            rate = str(json.load(f)["audio"]["sample_rate"])
    except Exception:
        pass
    yield from _ffmpeg_to_pcm(["-f", "s16le", "-ar", rate, "-ac", "1"], p.stdout, stop)


VOICE_FILE = os.path.join(HOME, ".config/q-voice/voice")   # "off" = text only (panel switch); missing = on


def voice_on():
    try:
        with open(VOICE_FILE) as f:
            return f.read().strip().lower() != "off"
    except OSError:
        return True


def tts_chain():
    """Backends to try in order; a backend is only used when its config is present."""
    if QUIET or not voice_on():
        return []
    have = {"elevenlabs": bool(EL_KEY and EL_VOICE), "gateway": bool(SSH_HOST), "piper": True}
    fns = {"elevenlabs": synth_elevenlabs, "gateway": synth_gateway, "piper": synth_piper}
    order = [TTS, "piper"] if TTS in ("elevenlabs", "gateway") else ["piper"] if TTS == "piper" else ["elevenlabs", "gateway", "piper"]
    return [(name, fns[name]) for name in order if have[name]]


# ---------------------------------------------------------------- player
class Player:
    """One pw-play fed raw PCM. Started lazily on the first chunk."""

    def __init__(self):
        self.p = None
        self.lock = threading.Lock()
        self.first_audio_at = None
        self.bytes = 0
        self.play_end = 0.0     # wall time the audio written so far finishes playing (gaps between sentences included)

    def write(self, chunk):
        """Queue `chunk`; returns the wall time it starts being heard (output latency included)."""
        with self.lock:
            now = time.time()
            start = max(now + OUT_LATENCY, self.play_end)
            self.play_end = start + len(chunk) / (PCM_RATE * 2)
            if self.p is None:
                if self.first_audio_at is None:
                    self.first_audio_at = time.time()
                if MUTE:
                    self.p = "mute"
                else:
                    play = ["pw-play", "--rate", str(PCM_RATE), "--channels", "1", "--format", "s16", "--raw",
                            "--latency", "60ms", "-"]
                    if PLAY_VOLUME != 1.0:
                        play[1:1] = ["--volume", str(PLAY_VOLUME)]
                    if PITCH != 1.0 or TEMPO != 1.0:
                        # resample-as-if-slower lowers pitch and formants together (a bigger voice), atempo
                        # puts the speed back; streamed, so the first syllable isn't held back
                        pcm = ["-f", "s16le", "-ar", str(PCM_RATE), "-ac", "1"]
                        fx = ["ffmpeg", "-loglevel", "error", "-fflags", "nobuffer", "-probesize", "32",
                              "-analyzeduration", "0"] + pcm + ["-i", "pipe:0", "-af",
                              f"asetrate={PCM_RATE * PITCH:.0f},aresample={PCM_RATE},atempo={TEMPO / PITCH:.4f}"
                              ] + pcm + ["-flush_packets", "1", "pipe:1"]
                        play = ["sh", "-c", shlex.join(fx) + " | exec " + shlex.join(play)]
                    self.p = subprocess.Popen(play, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                              stderr=subprocess.DEVNULL, bufsize=0, start_new_session=True)
            self.bytes += len(chunk)
        if self.p == "mute":
            time.sleep(len(chunk) / (PCM_RATE * 2))
            return start
        try:
            self.p.stdin.write(chunk)
        except (BrokenPipeError, ValueError):
            pass
        return start

    def finish(self):
        """Close the stream and wait for playback to drain."""
        with self.lock:
            p = self.p
        if p is None or p == "mute":
            return
        try:
            p.stdin.close()
        except Exception:
            pass
        try:
            p.wait(timeout=120)
        except Exception:
            p.kill()

    def stop(self):
        with self.lock:
            p, self.p = self.p, None
        if p and p != "mute":
            try:
                os.killpg(p.pid, signal.SIGKILL)   # the whole pipeline (pitch filter + player), not just sh
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass


# ---------------------------------------------------------------- one turn
def fast_lights(text, t_speech_end=None):
    """Kitchen light commands without the gateway (q_fastlights.py, Q_FAST_LIGHTS=0 = off). -> reply or None."""
    global _mood
    t0 = t_speech_end or time.time()
    try:
        import q_fastlights
        got = q_fastlights.handle(text)
    except Exception as e:  # noqa: a broken fast path must never break the turn
        dbg(f"fast lights error: {e}")
        return None
    if got is None:
        return None
    line, mood = got
    _mood = mood if LION else ""
    shown = "» Q\n" + line
    emit({"type": "transcript", "text": text, "via": VIA})
    remember("user", text)
    log(f"YOU: {text}")
    emit({"type": "done", "reply": shown})
    remember("q", shown)
    log(f"{NAME.upper()}: {line} [fast lights {time.time() - t0:.2f}s]")
    set_state("speaking", text, line)
    if tts_chain():
        say_line(line)
    set_state("idle", text, line)
    log(f"TIMING: fast lights total={time.time() - t0:.2f}s")
    return line


def run_turn(text, t_speech_end=None, speaker=None):
    """Stream the reply for `text` and speak it. Returns (reply, interrupted).
    `speaker` is a q-speaker /identify result (or None): it labels the log and tells the model who is talking."""
    line = gate_line(speaker) if speaker is not None else None
    if line:
        who = speaker.get("speaker")
        heard = "an unrecognized voice" if who in ("guest", "down", "unknown") else SHORT_NAMES.get(who, who.title())
        dbg(f"refused a spoken turn: {who} {speaker.get('score', 0)} (Q_ONLY_OWNER)")
        emit({"type": "transcript", "text": text, "via": VIA, "speaker": heard})
        set_state("idle", text, line, None)
        say_line(line)
        return line, False

    if not PICKUP:
        fast = fast_lights(text, t_speech_end)
        if fast is not None:
            return fast, False

    global _mood, _gesture, TURN_FAILED
    _mood = ""
    shown = PICKUP or text    # a pickup's note is plumbing: the panel shows only the reply
    stop = threading.Event()
    interrupted = threading.Event()
    sentences = []            # cleaned sentences in order (for TTS context)
    q = queue.Queue()  # indexes into `sentences`, in order
    player = Player()
    timing = {"speech_end": t_speech_end or time.time(), "stt_done": time.time()}
    reply_parts = []
    last_state_push = [0.0]
    spoken_chars = [0]
    backend_used = [None]
    llm_err = [None]
    holder = {}
    gate_ev = {}              # what the reply gate did, when it did more than pass the reply

    set_state("thinking", shown, speaker=speaker)
    if not PICKUP:
        emit({"type": "transcript", "text": text, "via": VIA})
        remember("user", text)
        notify("Thinking…", "system-search", 0, text)
    if speaker and speaker.get("shift"):
        tag = " (" + " -> ".join(f"{s['speaker']} {s['score']:.2f}" for s in speaker.get("segments", [])) + ")"
    else:
        tag = f" ({speaker['speaker']} {speaker.get('score', 0):.2f})" if speaker else ""
    log(f"{'PICKUP' if PICKUP else 'YOU'}{tag}: {text}")

    def push_state(force=False):
        now = time.time()
        if force or now - last_state_push[0] > 0.3:
            last_state_push[0] = now
            set_state("speaking" if player.first_audio_at else "thinking", shown,
                      strip_tags(clean_text("".join(reply_parts))), speaker)

    gate = SpeakGate(2, SPEAK_SUMMARY_CHARS) if SPEAK_SUMMARY else None
    received = [0, 0]         # sentences, characters the splitter produced (spoken or not)
    fed = [0]                 # chars of the panel's text given to the splitter
    head_end = [None, False]  # where the gate's spoken part ends in that text; announced to the panel yet

    def on_sentence(s):
        received[0] += 1
        received[1] += len(s)
        pieces = gate.offer(s) if gate else [s]   # spoken summary: past the first two, screen only
        if gate and pieces:
            head_end[0] = fed[0] - len(splitter.buf)    # the splitter already took this sentence off its buffer
        elif gate and gate.closed and not head_end[1]:
            head_end[1] = True                     # the rest is screen only: the panel can split the bubble now
            at = spoken_cut("".join(reply_parts), head_end[0])
            if at is not None:
                emit({"type": "spoken", "at": at})
        for piece in pieces:
            speak(piece)

    def speak(s):
        if spoken_chars[0] == 0:
            timing.setdefault("first_sentence", time.time())
        if spoken_chars[0] < SPEAK_MAX_CHARS:
            spoken_chars[0] += len(s)
            sentences.append(s)
            q.put(len(sentences) - 1)
        elif spoken_chars[0] < SPEAK_MAX_CHARS + 1:
            spoken_chars[0] += 1
            sentences.append("That's the short version, the rest is in the log.")
            q.put(len(sentences) - 1)

    splitter = Splitter(on_sentence)

    def got_mood(m):
        global _mood
        _mood = m
        push_state(force=True)

    moods = MoodFilter(got_mood)

    def on_delta(d):
        if "ttft" not in timing:
            timing["ttft"] = time.time()
        d = moods.feed(d)
        if d:
            pass_on(d)

    def pass_on(d):
        reply_parts.append(d)
        emit({"type": "delta", "text": d})
        fed[0] += len(d)
        splitter.feed(d)
        push_state()

    def gate_reply(raw):
        """Beck, 2026-12-03: the whole reply is checked (q_gate.py) before anything is shown or spoken."""
        def resend(req):
            got = []
            stream_llm(req, got.append, stop, holder, speaker)
            if stop.is_set():
                raise RuntimeError("stopped during the rewrite")
            return "".join(got)
        out, ev = q_gate.gate(raw, resend)
        if ev.get("action") not in ("pass", "empty", "noreply", None):
            gate_ev.update(ev)
            dbg(f"gate: {ev}")
        return out

    def llm_thread():
        try:
            if q_gate is not None and GATE_ON:
                raw = []
                stream_llm(text, raw.append, stop, holder, speaker)
                if not stop.is_set():
                    final = gate_reply("".join(raw))
                    if final and not stop.is_set():
                        on_delta(final)
            else:
                stream_llm(text, on_delta, stop, holder, speaker)
            if not stop.is_set():
                rest = moods.flush()
                if rest:
                    pass_on(rest)
                splitter.flush()
                for piece in (gate.finish() if gate else []):   # a held second sentence that turned out to be the last
                    head_end[0] = fed[0]
                    speak(piece)
        except Exception as e:  # noqa
            if stop.is_set():                   # interrupted: the aborted socket raises; that's not an error
                dbg(f"llm stream aborted by interrupt ({e})")
            else:
                llm_err[0] = str(e)
                dbg(f"llm error: {e}")
        finally:
            q.put(None)

    # one per sentence with a laugh tag: start/end = wall times its audio is heard (Player.write's clock, so the gaps
    # while the next sentence is fetched count), frac = how far into its spoken text the tag sits
    marks = []

    def gesture_now():
        """"laugh" for LAUGH_SECS from the moment a laugh tag is heard (Beck, 2026-10-05: line it up with the voice)."""
        now = time.time()
        for m in marks:
            if m["start"] is None:
                continue
            dur = (m["end"] - m["start"]) if m["end"] else m["chars"] * CHAR_SECS
            t0 = m["start"] + m["frac"] * dur
            if t0 <= now < t0 + LAUGH_SECS:
                return "laugh"
        return ""

    def tts_thread():
        chain = None                            # read at the first sentence, not at send: the voice switch may flip while Q thinks
        ahead = {}                              # sentence index -> Future(open_elevenlabs), opened while the previous one streams
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)

        def ctx_for(i):
            return sentences[i], " ".join(sentences[max(0, i - 2):i]), (sentences[i + 1] if i + 1 < len(sentences) else "")

        def prefetch(i):
            if chain and chain[0][0] == "elevenlabs" and i < len(sentences) and i not in ahead and not stop.is_set():
                ahead[i] = pool.submit(open_elevenlabs, *ctx_for(i))

        try:
            while not stop.is_set():
                try:
                    i = q.get(timeout=0.2)
                except queue.Empty:
                    continue
                if i is None:
                    break
                if chain is None:
                    chain = tts_chain()
                s, prev, nxt = ctx_for(i)
                lt = _LAUGH_TAG.search(s)
                mark = None
                if lt:
                    spoken = len(strip_tags(s)) or 1
                    mark = {"start": None, "end": None, "chars": spoken,
                            "frac": min(1.0, len(strip_tags(s[:lt.start()])) / spoken)}
                    marks.append(mark)
                ok = False
                for name, fn in chain:
                    if stop.is_set():
                        break
                    try:
                        t = time.time()
                        fut = ahead.pop(i, None) if name == "elevenlabs" else None
                        gen = synth_elevenlabs(s, prev, nxt, stop, fut) if fut else fn(s, prev, nxt, stop)
                        prefetch(i + 1)         # open the next sentence's request while this one streams
                        for chunk in gen:
                            if stop.is_set():
                                break
                            heard_at = player.write(chunk)
                            if mark and mark["start"] is None:
                                mark["start"] = heard_at
                            push_state()
                        if mark and mark["start"] is not None:
                            mark["end"] = player.play_end
                        dbg(f"tts[{name}] {len(s)} chars in {time.time() - t:.2f}s{' (prefetched)' if fut else ''}: {s[:100]!r}")
                        if name != chain[0][0]:
                            tts_log(f"sentence {i + 1} spoken by {name} (fallback)")
                        backend_used[0] = backend_used[0] or name
                        ok = True
                        break
                    except Exception as e:  # noqa
                        dbg(f"tts[{name}] failed: {e}")
                        if not stop.is_set():
                            tts_log(f"tts[{name}] failed on sentence {i + 1} ({len(s)} chars, "
                                    f"{time.time() - t:.2f}s): {type(e).__name__}: {str(e)[:200]}")
                if not ok and chain and not stop.is_set():
                    dbg("all TTS backends failed")
                    tts_log(f"all TTS backends failed on sentence {i + 1}")
        finally:
            for f in ahead.values():            # never-drained prefetches (interrupt): close their sockets
                f.add_done_callback(_close_el)
            pool.shutdown(wait=False)
        if not stop.is_set():
            player.finish()

    lt = threading.Thread(target=llm_thread, daemon=True)
    tt = threading.Thread(target=tts_thread, daemon=True)
    Ctl.toggle.clear()
    lt.start()
    tt.start()
    # wait for completion, an interrupt (toggle) or cancel
    while tt.is_alive():
        g = gesture_now()
        if g != _gesture:
            _gesture = g
            push_state(force=True)
        if Ctl.toggle.is_set() or Ctl.cancel.is_set():
            stop.set()
            interrupted.set()
            player.stop()
            if "hub_id" in holder and lt.is_alive():
                hub_stop(holder["hub_id"])      # before closing our socket: the hub cuts the gateway run
            if "resp" in holder:
                _abort(holder["resp"])
            break
        tt.join(0.05)
    lt.join(2)
    tt.join(2)
    _gesture = ""

    reply = strip_tags(clean_text("".join(reply_parts)))
    if not _mood and reply and reply.strip() not in ("NO_REPLY", "NO_REPLY."):
        _mood = "talk"                          # no tag came back: neutral portrait
    full = "".join(reply_parts)
    if llm_err[0] and not reply and not full.strip():
        reply = f"Gateway error: {llm_err[0]}"
        if "unavailable" in str(llm_err[0]) or "error" in str(llm_err[0]).split()[-1:]:
            # a model at its usage limit reaches the panel only as "unavailable": name the model so Beck can switch
            now = panel_model_now()
            if now:
                reply += (f" (panel model {PANEL_MODELS[now][1] if now in PANEL_MODELS else now}: it may be at its "
                          f"limit, switch with the model button or /model {PANEL_DEFAULT})")
        log(f"ERROR: {llm_err[0]}")
        TURN_FAILED = True
        if not PICKUP:                          # q_pickup.py retries, and says so if it gives up
            notify(NAME, "dialog-error", 6000, reply)
            emit({"type": "error", "message": reply})
        set_state("error", shown, reply, speaker)
        time.sleep(1.5)
        return reply, False
    # the panel keeps the text as streamed (agent header, code boxes, markdown, MEDIA lines; it strips audio tags
    # itself) and splits it at `spoken`: the spoken heading, the rest underneath
    lead = len(full) - len(full.lstrip())
    # a reply that is only a header and a code box (or MEDIA lines) has nothing to speak but must still show and
    # be remembered: without the chat.jsonl line the panel's history reload wiped the bubble (2026-11-25)
    shown_text = full.strip()
    cut = spoken_cut(full, head_end[0]) if gate else None
    at = cut - lead if cut is not None and cut > lead else None
    gate_mark = ("long" if gate_ev.get("action", "").startswith("long") or "-long" in gate_ev.get("action", "")
                 else "short" if gate_ev.get("action") else "")
    emit(dict({"type": "done", "reply": shown_text or reply}, **({"spoken": at} if at is not None else {}),
              **({"gate": gate_mark} if gate_mark else {})))
    if (reply or shown_text) and reply.strip() not in ("NO_REPLY", "NO_REPLY."):
        remember("q", shown_text or reply, at)
    if reply or shown_text:
        log(f"{NAME.upper()}: {reply or shown_text}" + (" [interrupted]" if interrupted.is_set() else ""))
        notify(NAME, "audio-speakers", 12000, (reply or shown_text)[:400])
    t0 = timing["speech_end"]
    fa = player.first_audio_at
    log("TIMING: stt={:.2f}s ttft={:.2f}s first_sentence={:.2f}s first_audio={:.2f}s total={:.2f}s tts={}".format(
        timing["stt_done"] - t0,
        timing.get("ttft", timing["stt_done"]) - t0,
        timing.get("first_sentence", timing["stt_done"]) - t0,
        (fa - t0) if fa else -1,
        time.time() - t0, backend_used[0] or "none"))
    if backend_used[0]:
        sent = sum(len(x) for x in sentences)
        note = "SPOKEN: {} of {} chars, {} of {} sentences (summary {})".format(
            sent, received[1], len(sentences), received[0], "on" if gate else "off")
        dbg(note)
        if sent < received[1]:                  # only when something was left unspoken
            log(note)
    set_state("idle", shown, reply, speaker)
    return reply, interrupted.is_set()


# ---------------------------------------------------------------- main loops
def hear(wav, forced=None):
    """Transcribe and identify the voice at the same time (speaker id is ~60 ms, whisper is the long pole).
    -> (text, speaker or None). Also keeps the clip around for later enrollment."""
    spk = [None]
    ident = threading.Thread(target=lambda: spk.__setitem__(0, identify_speaker(wav)), daemon=True)
    if forced:
        spk[0] = {"speaker": forced, "score": 1.0}          # test hook: --speaker <profile>
    elif SPEAKER_URL:
        ident.start()
    elif ONLY_OWNER:
        spk[0] = DOWN                                       # no speaker service configured: fail closed
    text = transcribe(wav)
    if ident.is_alive():
        ident.join(12)
    speaker = spk[0] if spk[0] is not None or not ONLY_OWNER else DOWN
    if speaker is not None and speaker.get("speaker") not in HOUSEHOLD and (
            speaker_bypass() or (not ONLY_OWNER and speaker.get("speaker") in ("down", "unknown"))):
        speaker = None                                      # bypassed: an unchecked turn, not a "guest" one
    clip = save_clip(wav) if SPEAKER_URL else None
    if speaker and text:
        text, _turns = label_turns(wav, speaker, text)
        dbg(f"speaker: {speaker} clip={os.path.basename(clip) if clip else None}")
    return text, speaker


_mic_was_muted = None


def mic_open():
    """Beck keeps the mic muted (F4 is push-to-talk), so listening would hear silence: unmute the
    default source for the turn and remember to put it back."""
    global _mic_was_muted
    try:
        out = subprocess.run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SOURCE@"], capture_output=True, text=True, timeout=3).stdout
        _mic_was_muted = "[MUTED]" in out
        if _mic_was_muted:
            subprocess.run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "0"], timeout=3)
            dbg("mic was muted: unmuted for the turn")
    except Exception as e:  # noqa
        dbg(f"mic unmute failed: {e}")


def mic_restore():
    global _mic_was_muted
    if _mic_was_muted:
        try:
            subprocess.run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "1"], timeout=3)
        except Exception:
            pass
    _mic_was_muted = None


RESET_WORDS = ("/new", "/reset", "/clear")


def reset_session():
    """Typed /new from the panel. The gateway treats slash commands on /v1/chat/completions as plain text, so reset
    the session over /tools/invoke instead (model and thinking pins survive), and start the panel log afresh."""
    key = f"agent:{AGENT}:openai-user:{USER}".lower()
    try:
        r = SESSION.post(f"{GATEWAY_URL}/tools/invoke", headers={"Authorization": f"Bearer {GATEWAY_TOKEN}"},
                         json={"tool": "sessions", "args": {"action": "reset", "sessionKey": key}}, timeout=30)
        body = r.json()
        inner = json.loads(body["result"]["content"][0]["text"]) if body.get("ok") else {}
        if not inner.get("ok"):
            raise RuntimeError(inner.get("error") or body.get("error") or f"HTTP {r.status_code}")
    except Exception as e:  # noqa
        log(f"RESET failed: {e}")
        emit({"type": "error", "message": f"reset failed: {e}"})
        return
    log("RESET: fresh session")
    reply = "Fresh session. I remember nothing, which I assure you is a first."
    try:
        if os.path.exists(CHATF):
            os.replace(CHATF, CHATF + ".prev")   # one generation kept, in case the wipe was a slip
    except OSError:
        pass
    remember("q", reply)
    emit({"type": "done", "reply": reply})


# ---------------------------------------------------------------- panel model switch (Beck, 2026-11-18)
# The panel's model is the gateway session's own model override; the hub sends none. "opus" patches model "default",
# so the session follows agents.defaults.model (Opus 5.5 with a Sonnet fallback: a configured default may fall back,
# a user pin is strict). The other choices pin that model on this machine's panel session. The gateway keeps the
# pin across restarts; MODEL_FILE only mirrors the last choice for the panel's label.
# The four choices come from ~/.config/q-voice/models.json, written by `q-switch claude|openai` on the desktop
# (2026-12-14); the Claude set below is only the fallback when that file is missing or broken.
PANEL_MODELS = {"opus": ("anthropic/claude-opus-5-5", "Opus 5.5"), "sonnet": ("anthropic/claude-sonnet-5-5", "Sonnet 5.5"),
                "haiku": ("anthropic/claude-haiku-5-5", "Haiku 5.5"), "fable": ("anthropic/claude-fable-5-2", "Fable 5.2")}
PANEL_DEFAULT = "opus"
PANEL_TIERS = {"best": "fable", "main": "opus", "fast": "sonnet", "mini": "haiku"}
try:
    with open(os.path.join(HOME, ".config/q-voice/models.json")) as _f:
        _d = json.load(_f)
    _m = {x["short"]: (x["model"], x["label"]) for x in _d["models"]}
    _t = {x["tier"]: x["short"] for x in _d["models"]}
    if _d["default"] in _m:
        PANEL_MODELS, PANEL_DEFAULT, PANEL_TIERS = _m, _d["default"], _t
except (OSError, ValueError, KeyError, TypeError):
    pass
MODEL_FILE = os.path.join(HOME, ".config/q-voice/model")
MODEL_WORDS = ("/model",)


def _invoke(tool, args, timeout=30):
    r = SESSION.post(f"{GATEWAY_URL}/tools/invoke", headers={"Authorization": f"Bearer {GATEWAY_TOKEN}"},
                     json={"tool": tool, "args": args}, timeout=timeout)
    body = r.json()
    inner = json.loads(body["result"]["content"][0]["text"]) if body.get("ok") else {}
    if not isinstance(inner, dict) or inner.get("ok") is False or not body.get("ok"):
        raise RuntimeError((inner.get("error") if isinstance(inner, dict) else None) or body.get("error") or f"HTTP {r.status_code}")
    return inner


def cmd_abort_agent(args):
    """Panel cancel button. `openclaw tasks cancel` is gone (2026.11.3) and the laptop has no CLI, so stop the child
    session's run over /tools/invoke: `subagents` list from this panel's session finds the child's runId, then
    `subagents` cancel stops it (HTTP `sessions` stop is refused outside the gateway). Prints JSON; exit 1 on failure."""
    def call(a):
        r = SESSION.post(f"{GATEWAY_URL}/tools/invoke", headers={"Authorization": f"Bearer {GATEWAY_TOKEN}"},
                         json={"tool": "subagents", "args": a, "sessionKey": panel_session_key()}, timeout=30)
        body = r.json()
        if not body.get("ok"):
            raise RuntimeError(body.get("error") or f"HTTP {r.status_code}")
        inner = json.loads(body["result"]["content"][0]["text"])
        if inner.get("status") not in ("ok", None) or inner.get("error"):
            raise RuntimeError(inner.get("error") or inner.get("text") or inner.get("status"))
        return inner
    try:
        lst = call({"action": "list", "recentMinutes": 1440})
        rows = [x for x in (lst.get("active") or []) + (lst.get("recent") or []) if x.get("sessionKey") == args.key]
        if not rows:
            raise RuntimeError("not an agent of this panel's session")
        inner = call({"action": "cancel", "runId": rows[0]["runId"]})
        if inner.get("found") is False:
            raise RuntimeError("gateway did not find run " + rows[0]["runId"])
    except Exception as e:  # noqa
        log(f"ABORT {args.key} failed: {e}")
        print(json.dumps({"ok": False, "error": str(e)}))
        sys.exit(1)
    log(f"ABORT {args.key}: {json.dumps(inner)[:300]}")
    print(json.dumps({"ok": True, "result": inner}))


def panel_session_key():
    return f"agent:{AGENT}:openai-user:{USER}".lower()


def panel_model_now():
    """-> the short name of the model this machine's panel session reports (or its raw id), '' if unknown."""
    key = panel_session_key()
    try:
        for s in _invoke("sessions_list", {"search": USER, "limit": 20}, timeout=10).get("sessions", []):
            if s.get("key") == key:
                m = str(s.get("model") or "")
                for short, (full, _) in PANEL_MODELS.items():
                    if full.split("/", 1)[1] == m:
                        return short
                return m
    except Exception as e:  # noqa
        log(f"MODEL: lookup failed: {e}")
    return ""


def panel_model_set(name):
    """Pin (or for the default, clear) this machine's panel model; -> (ok, line for the panel)."""
    name = (name or "").strip().lower()
    _flat = lambda x: x.lower().replace(" ", "").replace("-", "")
    name = {"default": PANEL_DEFAULT, **PANEL_TIERS, **{_flat(lb): k for k, (_, lb) in PANEL_MODELS.items()}}.get(_flat(name), name)
    if name not in PANEL_MODELS:
        return False, "Models: " + ", ".join(PANEL_MODELS) + f" (now {panel_model_now() or 'unknown'})"
    full, label = PANEL_MODELS[name]
    model = "default" if name == PANEL_DEFAULT else full   # "default" clears the pin (null is refused)
    try:
        _invoke("sessions", {"action": "patch", "sessionKey": panel_session_key(), "model": model})
    except Exception as e:  # noqa
        log(f"MODEL: switch to {name} failed: {e}")
        return False, f"model switch failed: {e}"
    try:
        if WS != "main":
            raise OSError("the mirror is the main panel's")
        os.makedirs(os.path.dirname(MODEL_FILE), exist_ok=True)
        with open(MODEL_FILE, "w") as f:
            f.write(name + "\n")
    except OSError:
        pass
    now = panel_model_now()
    log(f"MODEL: panel set to {name} (session reports {now or 'unknown'})")
    tail = f", falls back to {PANEL_MODELS[PANEL_TIERS['fast']][1]} at its limit" if model == "default" else ""
    return True, f"Panel model: {label}{tail}."


def cmd_model(args):
    """`q_voice.py model [name]`: no name prints {"model": short-or-raw}; a name switches and prints the result."""
    if not args.name:
        print(json.dumps({"model": panel_model_now(), "names": {k: lb for k, (_, lb) in PANEL_MODELS.items()}}))
        return
    ok, line = panel_model_set(args.name)
    print(json.dumps({"ok": ok, "model": panel_model_now() if ok else "", "message": line}))
    if not ok:
        sys.exit(1)


def model_command(text):
    """Typed `/model [name]` in the panel."""
    parts = text.split(None, 1)
    if len(parts) < 2:
        now = panel_model_now()
        line = f"Panel model: {PANEL_MODELS[now][1] if now in PANEL_MODELS else now or 'unknown'}. Switch with /model " + "|".join(PANEL_MODELS) + "."
        ok = True
    else:
        ok, line = panel_model_set(parts[1])
    if not ok:
        emit({"type": "error", "message": line})
        return
    remember("q", line)
    emit({"type": "done", "reply": line})


def cmd_turn(args):
    pause_media()
    if args.listen:
        mic_open()
    try:
        if args.text and args.text.strip().lower() in RESET_WORDS:
            reset_session()
            return
        if args.text and args.text.strip().lower().split(None, 1)[0] in MODEL_WORDS:
            model_command(args.text.strip())
            return
        if args.text:
            run_turn(args.text)
            return
        if args.wav:
            with open(args.wav, "rb") as f:
                wav = f.read()
            set_state("transcribing")
            t_end = time.time()
            text, speaker = hear(wav, getattr(args, "speaker", None))
            if len(text) < 2:
                notify("Didn't catch that", "dialog-warning")
                set_state("error")
                time.sleep(1.5)
                set_state("idle")
                return
            run_turn(text, t_end, speaker)
            return
        # --listen (optionally --converse)
        args.converse = args.converse and FOLLOW_UP
        start_timeout = VAD_START_TIMEOUT_S
        hint = "speak, or press again to send"
        while not Ctl.cancel.is_set():
            wav = listen(start_timeout, hint, followup=start_timeout == CONVERSE_TIMEOUT_S)
            if wav is None:
                break
            t_end = time.time()
            set_state("transcribing")
            notify("Transcribing…", "audio-input-microphone", 0)
            text, speaker = hear(wav, getattr(args, "speaker", None))
            if len(text) < 2:
                notify("Didn't catch that", "dialog-warning")
                set_state("error")
                time.sleep(1.0)
                if not args.converse:
                    break
                start_timeout, hint = CONVERSE_TIMEOUT_S, "go on…"
                continue
            reply, interrupted = run_turn(text, t_end, speaker)
            if Ctl.cancel.is_set():
                break
            if interrupted:
                start_timeout, hint = VAD_START_TIMEOUT_S, "speak, or press again to send"
                continue
            if not args.converse:
                break
            start_timeout, hint = CONVERSE_TIMEOUT_S, "go on… (or wait to end)"
    finally:
        mic_restore()
        set_state("idle", _last_state.get("text", ""), _last_state.get("reply", ""), _last_speaker)
        resume_media()


def say_line(text):
    """Speak one line without involving the model (used to turn a stranger away)."""
    cmd_say(argparse.Namespace(text=text, summary=False))


def cmd_say(args):
    if getattr(args, "summary", False):           # say --summary (q_inbox.py reports): run_turn's two-sentence rule
        parts = summary_of(args.text)[0]
        if not SPEAK_SUMMARY:                     # summary off: everything, up to run_turn's Q_SPEAK_MAX_CHARS
            n = 0
            for i, s in enumerate(parts):
                n += len(s)
                if n > SPEAK_MAX_CHARS:
                    parts = parts[:max(1, i)]
                    break
        if not parts:
            return
        text = clean_text(args.text)
    pause_media()
    stop = threading.Event()
    player = Player()
    if not getattr(args, "summary", False):       # plain say (scripted lines): unchanged, every sentence spoken
        text = clean_text(args.text)
        parts = []
        sp = Splitter(parts.append)
        sp.feed(text + " ")
        sp.flush()
        if not parts:
            parts = [text]
    set_state("speaking", "", text)
    chain = tts_chain()
    try:
        for i, s in enumerate(parts):
            if Ctl.toggle.is_set() or Ctl.cancel.is_set():
                stop.set()
                player.stop()
                break
            for name, fn in chain:
                try:
                    for chunk in fn(s, " ".join(parts[max(0, i - 2):i]), parts[i + 1] if i + 1 < len(parts) else "", stop):
                        player.write(chunk)
                    break
                except Exception as e:  # noqa
                    dbg(f"tts[{name}] failed: {e}")
                    if not stop.is_set():
                        tts_log(f"say: tts[{name}] failed on part {i + 1} ({len(s)} chars): "
                                f"{type(e).__name__}: {str(e)[:200]}")
        if not stop.is_set():
            player.finish()
    finally:
        set_state("idle", "", text)
        resume_media()


def cmd_speakers(args):
    """Enroll / inspect voices on the shared q-speaker service."""
    if not SPEAKER_URL:
        sys.exit("Q_SPEAKER_URL not set (see q_voice.env.example)")
    base = SPEAKER_URL.rsplit("/", 1)[0]
    if not args.name:
        print(json.dumps(SESSION.get(f"{base}/speakers", timeout=10).json(), indent=1))
        return
    wavs = args.wav or sorted(glob.glob(os.path.join(CLIPS_DIR, "*.wav")))[-args.last:]
    if not wavs:
        sys.exit(f"no clips in {CLIPS_DIR} yet (talk to {NAME} first, then enroll)")
    for w in wavs:
        if w.lower().endswith(".wav"):
            with open(w, "rb") as f:
                body = f.read()
        else:   # a voice note or memo off the phone: ffmpeg to 16 kHz mono 16-bit, in memory only
            body = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", w, "-t", "20", "-ac", "1", "-ar", "16000",
                                   "-sample_fmt", "s16", "-f", "wav", "-"], capture_output=True, check=True).stdout
        r = SESSION.post(f"{base}/enroll", params={"name": args.name, "device": args.device or DEVICE}, data=body,
                         headers={"Content-Type": "audio/wav"}, timeout=30)
        print(os.path.basename(w), r.text.strip())


def cmd_speaker_status(args):
    """Profile clips per device, the gate's state here, and the last decisions across every device."""
    base = (SPEAKER_URL or "http://127.0.0.1:8179/identify").rsplit("/", 1)[0]
    print(f"gate: {'BYPASSED' if speaker_bypass() else 'on' if ONLY_OWNER else 'off'} on {DEVICE}"
          f" (owner {OWNER or '-'}, service {SPEAKER_URL or 'NOT SET: spoken turns refused'})")
    try:
        for name, info in SESSION.get(f"{base}/speakers", timeout=5).json().items():
            print(f"profile {name}: {info['clips']} clips  " + "  ".join(f"{d} {n}" for d, n in info.get("devices", {}).items()))
        rows = SESSION.get(f"{base}/decisions", params={"n": args.n}, timeout=5).json()
    except Exception as e:  # noqa
        sys.exit(f"q-speaker unreachable ({e}): spoken turns are refused until it is back")
    for r in rows:
        ok = "accept" if r["speaker"] in HOUSEHOLD else "repeat" if r.get("repeat") else "refuse"
        print(f"{time.strftime('%m-%d %H:%M', time.localtime(r['ts']))}  {ok:6}  {r['speaker']:7} {r['score']:.2f}"
              f"  {r.get('seconds', 0):4.1f}s  {r.get('device') or 'phone/tv bridge'}")


def ws_pin(ws):
    """Give a workspace session the main panel session's model pin and thinking level. -> True when both are set.
    The gateway creates a session on its first turn, so this may fail before then; cmd_ws retries after turns."""
    main_key = f"agent:{AGENT}:openai-user:{BASE_USER}".lower()
    import shutil
    cli = shutil.which("openclaw") or os.path.join(HOME, ".local/bin/openclaw")

    def stored(key):
        # the sessions tool lists no pins (modelOverride, thinkingLevel); the session store, read by the CLI, does
        out = subprocess.run([cli, "sessions", "--json", "--limit", "all"], capture_output=True, text=True, timeout=60).stdout
        d = json.loads(out)
        return next((s for s in (d.get("sessions") if isinstance(d, dict) else d) or [] if s.get("key") == key), None)
    src = stored(main_key)
    if not src:
        raise RuntimeError("main panel session not found")
    prov, mod = src.get("providerOverride"), src.get("modelOverride")
    args = {"action": "patch", "sessionKey": f"agent:{AGENT}:openai-user:{ws_user(ws)}".lower(),
            "model": f"{prov}/{mod}" if prov and mod else (mod or "default")}
    if src.get("thinkingLevel"):
        args["thinkingLevel"] = src["thinkingLevel"]
    # a patch on a key with no session yet answers ok but may not stick: patch, read back, patch once more
    for _ in range(2):
        _invoke("sessions", args, timeout=20)
        time.sleep(1)
        got = stored(args["sessionKey"])
        if got and got.get("modelOverride") == mod and got.get("thinkingLevel") == src.get("thinkingLevel"):
            return True
    return False


def ws_after_turn():
    """After a turn in a workspace whose pin hasn't taken yet (new session): pin it now. Best effort."""
    if WS == "main":
        return
    d = ws_load()
    row = next((w for w in d["list"] if w["id"] == WS), None)
    if not row or row.get("pinned"):
        return
    try:
        if not ws_pin(WS):
            log(f"WS: pin {WS} did not stick yet")
            return
    except Exception as e:  # noqa
        log(f"WS: pin {WS} failed: {e}")
        return
    d = ws_load()
    for w in d["list"]:
        if w["id"] == WS:
            w["pinned"] = True
    ws_save(d)
    log(f"WS: {WS} pinned like main")


def cmd_ws(args):
    """`q_voice.py ws [list|new NAME|rename ID NAME|switch ID|delete ID]`: panel workspaces; prints the state as JSON.
    delete keeps the gateway session and moves the history aside (ws/.deleted), so nothing is lost for good."""
    d = ws_load()
    a = args.action
    ids = [w["id"] for w in d["list"]]
    if a == "new":
        name = " ".join((args.arg or "").split())[:40] or "Workspace"
        base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:24] or "ws"
        if not base[0].isalnum() or base == "main":
            base = "ws-" + base
        wid, n = base, 2
        deleted = os.listdir(os.path.join(WS_DIR, ".deleted")) if os.path.isdir(os.path.join(WS_DIR, ".deleted")) else []
        while wid in ids or any(x.startswith(wid + ".") for x in deleted):
            wid, n = f"{base}-{n}", n + 1           # never reuse a deleted workspace's session
        row = {"id": wid, "name": name, "created": int(time.time()), "pinned": False}
        d["list"].append(row)
        d["current"] = wid
        os.makedirs(os.path.join(WS_DIR, wid), exist_ok=True)
        ws_save(d)
        try:
            row["pinned"] = ws_pin(wid)
            ws_save(d)
        except Exception as e:  # noqa: the session may not exist before its first turn; pinned after it
            log(f"WS: pin {wid} deferred: {e}")
    elif a == "rename":
        for w in d["list"]:
            if w["id"] == args.arg:
                w["name"] = " ".join((args.name or "").split())[:40] or w["name"]
        ws_save(d)
    elif a == "switch":
        if args.arg in ids:
            d["current"] = args.arg
            ws_save(d)
    elif a == "delete":
        if args.arg and args.arg != "main" and args.arg in ids:
            d["list"] = [w for w in d["list"] if w["id"] != args.arg]
            if d["current"] == args.arg:
                d["current"] = "main"
            src = os.path.join(WS_DIR, args.arg)
            if os.path.isdir(src):
                os.makedirs(os.path.join(WS_DIR, ".deleted"), exist_ok=True)
                os.replace(src, os.path.join(WS_DIR, ".deleted", f"{args.arg}.{int(time.time())}"))
            ws_save(d)
    print(json.dumps(d, ensure_ascii=False))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("turn")
    t.add_argument("--text")
    t.add_argument("--wav")
    t.add_argument("--listen", action="store_true")
    t.add_argument("--converse", action="store_true")
    t.add_argument("--speaker", help="skip voice id and claim this profile name (testing)")
    t.add_argument("--json", action="store_true", help="typed turn from the Q chat panel: quiet, events only")
    t.add_argument("--image", action="append", default=[], help="(accepted from the panel; not sent yet)")
    t.add_argument("--pickup", action="store_true", help="with --json: q_pickup.py reporting a finished agent")
    s = sub.add_parser("say")
    s.add_argument("text")
    s.add_argument("--summary", action="store_true", help="speak only the spoken summary, as run_turn does (Q_SPEAK_SUMMARY)")
    sc = sub.add_parser("spoken-cut", help="print {\"spoken\": offset|null} for a finished reply text (say --summary's split)")
    sc.add_argument("text")
    e = sub.add_parser("enroll", help="add recent clips to a voice profile (no name = list profiles)")
    e.add_argument("name", nargs="?")
    e.add_argument("--last", type=int, default=1, help="how many of the most recent clips to enroll (default 1)")
    e.add_argument("--wav", nargs="*", help="enroll these files instead of recent clips (wav, or any audio ffmpeg reads)")
    e.add_argument("--device", help="which mic the clips came from (default: Q_DEVICE)")
    st = sub.add_parser("speaker-status", help="voice profile per device and recent accept/refuse decisions")
    st.add_argument("-n", type=int, default=15)
    hp = sub.add_parser("hub-pair", help="pair this machine with the Q Hub (Q_HUB_URL) using an 8-digit code")
    hp.add_argument("code")
    md = sub.add_parser("model", help="show or switch this machine's panel model (choices: ~/.config/q-voice/models.json)")
    md.add_argument("name", nargs="?")
    ab = sub.add_parser("abort-agent", help="panel cancel button: stop a background agent's session (JSON result)")
    ab.add_argument("key", help="child session key, agent:main:subagent:<uuid>")
    wsp = sub.add_parser("ws", help="panel workspaces: list | new NAME | rename ID NAME | switch ID | delete ID")
    wsp.add_argument("action", nargs="?", default="list", choices=["list", "new", "rename", "switch", "delete"])
    wsp.add_argument("arg", nargs="?")
    wsp.add_argument("name", nargs="?")
    args = ap.parse_args()
    if args.cmd == "enroll":
        return cmd_speakers(args)
    if args.cmd == "speaker-status":
        return cmd_speaker_status(args)
    if args.cmd == "spoken-cut":
        print(json.dumps({"spoken": summary_of(args.text)[1]}))
        return
    if args.cmd == "hub-pair":
        if not HUB_URL:
            sys.exit("Q_HUB_URL not set")
        try:
            print(hub_pair(args.code))
        except Exception as e:
            sys.exit(f"hub-pair failed: {e}")
        return
    if not GATEWAY_URL or not GATEWAY_TOKEN:
        sys.exit("Q_GATEWAY_URL / Q_GATEWAY_TOKEN not set (see q_voice.env.example; q_voice.sh setup)")
    if args.cmd == "ws":
        return cmd_ws(args)
    if args.cmd == "model":
        return cmd_model(args)
    if args.cmd == "abort-agent":
        return cmd_abort_agent(args)
    if args.cmd == "turn":
        if args.json:
            global VIA, QUIET, PICKUP
            VIA, QUIET = "text", not SPEAK_TYPED
            if args.pickup:
                import q_pickup
                if q_pickup.panel_busy():
                    sys.exit(q_pickup.BUSY_EXIT)    # a turn started since q_pickup.py looked; it goes again later
                PICKUP = "agent report"
            pidf = os.path.join(RUN, "typed.pid")
            os.makedirs(RUN, exist_ok=True)
            with open(pidf, "w") as f:
                f.write(str(os.getpid()))
            if PICKUP:
                set_state("thinking", PICKUP)       # the panel stops sending now, not after playerctl
            try:
                cmd_turn(args)
            except Exception as e:                 # never end a panel turn silently: show a short error line
                if not PICKUP:
                    emit({"type": "error", "message": f"turn failed: {type(e).__name__}"})
                raise
            finally:
                emit({"type": "exit"})
                try:
                    os.remove(pidf)
                except OSError:
                    pass
            ws_after_turn()
            if PICKUP and TURN_FAILED:
                sys.exit(1)
            return
        cmd_turn(args)
        ws_after_turn()
    else:
        cmd_say(args)


if __name__ == "__main__":
    main()
