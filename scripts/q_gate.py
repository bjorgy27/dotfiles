"""Q panel reply gate (Beck, 2026-12-03): every reply is checked before it is shown or spoken.

Length: the reply's own words (portrait tag, "» Agent:" header line, audio tags, MEDIA lines, the long marker and
fenced code blocks not counted) must fit LIMIT characters. Q may go longer only by declaring it: the reply starts,
right after the portrait tag and header line, with `[long: <reason>]`, and the reason must say why (critical
information, required context, or Beck asked for detail). The marker is stripped before display and speech, and a
declared long reply is still cut at CEILING.

Style: STYLE_BANNED below is the one editable list of stiff or assistant phrases and characters. A hit, or an
undeclared long reply, sends one combined rewrite request back to the same session; if the rewrite still fails
the length rule it is cut at the last full sentence that fits. Any error in the gate delivers the original.
Each event is logged to LOG_FILE (one JSON line) so Beck can audit how often long replies happen.
"""
import json
import os
import re
import time

LIMIT = int(os.environ.get("Q_GATE_LIMIT", "250"))
CEILING = int(os.environ.get("Q_GATE_CEILING", "1200"))
LOG_FILE = os.path.expanduser(os.environ.get("Q_GATE_LOG", "~/.local/state/q-voice/gate.jsonl"))

# The marker. `[long:` can't be an audio tag (those have no colon) or the portrait tag (`[lion:`).
MARKER = re.compile(r"\[long:\s*([^\]\n]{0,300})\]", re.I)

# A declared reason must name one of Beck's grounds for going long.
REASON_WORDS = re.compile(
    r"\b(critical|safety|safe|danger|dangerous|irreversible|permanent|risk|risky|fail|failed|failure|broke|broken|"
    r"error|warning|data loss|delete|deleted|context|required|requires|need|needs|cannot act|can't act|asked|ask|"
    r"detail|details|detailed|steps|step|step by step|list|explain|explanation|walkthrough|instructions|compare|"
    r"comparison|options|several|multiple)\b", re.I)
REASON_BOILERPLATE = {"reason", "<reason>", "a reason", "needed", "necessary", "long", "detail", "details", "n/a",
                      "na", "none", "because", "required", "important", "context", "more info", "info"}

# Style list (Beck's standing rules plus stiff assistant phrasing). Lowercase; matched case-insensitively on the
# reply's own words. Edit here only.
STYLE_BANNED = [
    "—",                     # em dash
    "– ",                    # en dash used as a dash
    "here's the thing", "here is the thing", "let me be clear", "that said", "that being said",
    "it's worth noting", "it is worth noting", "worth mentioning", "delve", "robust", "leverage", "crucial",
    "nuanced", "testament", "tapestry", "landscape",
    "great question", "good question", "i hope this helps", "hope this helps", "feel free to",
    "let me know if you", "i'd be happy to", "i would be happy to", "happy to help", "certainly!", "absolutely!",
    "as an ai", "in summary", "in conclusion", "to summarize", "rest assured", "i understand your",
    "it's important to note", "it is important to note", "please note that", "navigate the",
    "seamless", "seamlessly", "utilize", "furthermore", "moreover", "additionally,",
]
# "actually" as a pivot: at the start of a sentence or after "but"
STYLE_PATTERNS = [re.compile(r"(?:^|[.!?]\s+|\bbut\s+)actually\b", re.I),
                  re.compile(r"\bnot (?:just|only|merely|simply)\b[^.!?]{1,80}?\bbut\b", re.I)]

_LION = re.compile(r"^\s*\[lion:[a-z_]*\]\s*")
_HEAD = re.compile(r"^\s*»[^\n]*(\n|$)")
_FENCE = re.compile(r"```.*?(```|$)", re.S)
_AUDIO = re.compile(r"\[[a-z][a-z' ,-]{1,40}\]")
_MEDIA = re.compile(r"(?im)^\s*media:.*$")
_SENT_END = re.compile(r'[.!?…]["”’)\]]*(?=\s|$)')


def split_parts(raw):
    """raw reply -> (lion tag, header line incl. newline, body)."""
    m = _LION.match(raw)
    lion = m.group(0) if m else ""
    rest = raw[len(lion):]
    h = _HEAD.match(rest)
    head = h.group(0) if h else ""
    return lion, head, rest[len(head):]


def own_words(body):
    """The reply's own words: no code, audio tags, MEDIA lines or long markers."""
    t = _FENCE.sub(" ", body)
    t = MARKER.sub(" ", t)
    t = _MEDIA.sub(" ", t)
    t = _AUDIO.sub(" ", t)
    return re.sub(r"\s+", " ", t).strip()


def count(raw):
    return len(own_words(split_parts(raw)[2]))


def find_marker(body):
    """-> (reason or None if no marker, valid?, body without any marker)."""
    s = body.lstrip()
    m = MARKER.match(s)
    stripped = MARKER.sub("", body)
    stripped = re.sub(r"^[ \t]+", "", stripped) if m else stripped
    if not m:
        return None, False, stripped
    reason = m.group(1).strip().strip(".").strip()
    ok = (len(reason) >= 8 and len(reason.split()) >= 2 and reason.lower() not in REASON_BOILERPLATE
          and "<" not in reason and REASON_WORDS.search(reason) is not None)
    return reason, ok, stripped


def style_hits(body):
    t = own_words(body).lower()
    hits = [w.strip() or w for w in STYLE_BANNED if w in t]
    hits += [("actually as a pivot" if "actually" in p.pattern else "not just X but Y")
             for p in STYLE_PATTERNS if p.search(own_words(body))]
    return [("em dash" if h == "—" else "en dash" if h.startswith("–") else h) for h in hits]


def cut_body(body, limit):
    """Cut the body so its own words fit `limit`: at the last full sentence end that fits, keeping code blocks
    out of the count. Falls back to a word boundary with an ellipsis when no sentence fits."""
    if len(own_words(body)) <= limit:
        return body
    best = None
    for m in _SENT_END.finditer(body):
        piece = body[:m.end()]
        if piece.count("```") % 2:              # never cut inside a code block
            continue
        if len(own_words(piece)) <= limit:
            best = piece
        else:
            break
    if best and best.strip():
        return best.rstrip()
    words, out = body.split(" "), ""
    for w in words:
        if len(own_words(out + " " + w)) > limit - 1:
            break
        out = (out + " " + w) if out else w
    return out.rstrip(" ,;:") + "…"


def fix_dashes(body):
    """Last resort for a delivered reply: an em dash becomes a comma (Beck's rule), outside code."""
    parts = re.split(r"(```.*?```)", body, flags=re.S)
    for i in range(0, len(parts), 2):
        parts[i] = re.sub(r"\s*—\s*", ", ", parts[i])
    return "".join(parts)


def rewrite_request(n, hits, ceiling_hit=False):
    why = []
    if n is not None:
        why.append(f"it was {n} characters with no valid long marker, and the limit is {LIMIT}")
    if hits:
        why.append("it used phrasing Beck has banned (" + ", ".join(hits[:6]) + ")")
    return ("Bridge check, automatic, not typed by Beck: your last reply was held back because "
            + " and ".join(why) + ". Send it again, rewritten. "
            f"Keep the actual answer, any key number and the one thing Beck must do, cut everything else, and stay "
            f"under {LIMIT} characters. Never drop a warning about safety or something that can't be undone: if the "
            "length is truly needed (critical information, required context, or Beck asked for detail, steps or an "
            "explanation), resend it in full and start it, right after the header line, with [long: the reason]. "
            "Write it the way a knowledgeable friend types: plain words, contractions, no em dashes. Same portrait "
            "tag and header line as before. Reply with only the rewritten reply, and don't mention this check.")


def log_event(**kw):
    try:
        os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
        kw = dict({"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z")}, **kw)
        with open(LOG_FILE, "a") as f:
            f.write(json.dumps(kw, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _judge(raw):
    """-> dict(lion, head, body (marker stripped), n, reason, valid, hits, over)."""
    lion, head, body = split_parts(raw)
    reason, valid, body = find_marker(body)
    n = len(own_words(body))
    hits = style_hits(body)
    limit = CEILING if valid else LIMIT
    return {"lion": lion, "head": head, "body": body, "n": n, "reason": reason, "valid": valid, "hits": hits,
            "over": n > limit}


def _final(j, action, orig_n, extra=None):
    limit = CEILING if j["valid"] else LIMIT
    body = fix_dashes(j["body"])
    if len(own_words(body)) > limit:
        body = cut_body(body, limit)
        action += "+cut"
    out = j["lion"] + j["head"] + body
    ev = {"orig": orig_n, "action": action, "final": len(own_words(body))}
    if j["reason"] is not None:
        ev["reason"] = j["reason"][:200]
        ev["reason_ok"] = j["valid"]
    if j["hits"]:
        ev["style"] = j["hits"][:8]
    if extra:
        ev.update(extra)
    log_event(**ev)
    return out, ev


def gate(raw, resend=None):
    """Check one reply. `resend(text) -> raw reply` sends a rewrite request to the same session (or None).
    Returns (reply to deliver, event dict). Never raises; any error delivers the original."""
    try:
        if not raw or not raw.strip():
            return raw, {"action": "empty"}
        _, _, b0 = split_parts(raw)
        if b0.strip() in ("NO_REPLY", "NO_REPLY.", "HEARTBEAT_OK"):
            return raw, {"action": "noreply"}
        j = _judge(raw)
        orig_n = j["n"]
        if not j["over"] and not j["hits"]:
            out = j["lion"] + j["head"] + j["body"]
            if j["reason"] is not None:     # declared long (valid), or a marker on a reply that fits anyway
                ev = {"orig": orig_n, "action": "long-ok" if j["valid"] and orig_n > LIMIT else "pass",
                      "final": orig_n, "reason": j["reason"][:200], "reason_ok": j["valid"]}
                log_event(**ev)
                return out, ev
            ev = {"orig": orig_n, "action": "pass", "final": orig_n}
            log_event(**ev)
            return out, ev
        need_len = j["over"] and not j["valid"]
        if j["valid"] and j["over"]:
            # a declared long reply past the ceiling: cut, no rewrite (it said why it is long)
            return _final(j, "long-ceiling", orig_n)
        if resend is not None:
            try:
                raw2 = resend(rewrite_request(orig_n if need_len else None, j["hits"]))
            except Exception as e:  # noqa
                raw2 = None
                err = str(e)[:120]
            else:
                err = None
            if raw2 and raw2.strip():
                j2 = _judge(raw2)
                if not j2["lion"]:
                    j2["lion"] = j["lion"]
                if not j2["head"]:
                    j2["head"] = j["head"]
                return _final(j2, "rewritten" + ("-long" if j2["valid"] and j2["n"] > LIMIT else ""), orig_n,
                              {"first_style": j["hits"][:8]} if j["hits"] else None)
            return _final(j, "cut-no-rewrite", orig_n, {"error": err} if err else None)
        return _final(j, "cut", orig_n)
    except Exception as e:  # noqa
        log_event(action="error-original", error=str(e)[:200])
        return raw, {"action": "error-original"}
