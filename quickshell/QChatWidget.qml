import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Io
import Quickshell.Widgets
import "QMd.js" as Md
import "QHl.js" as Hl
import "local.js" as Local
import "themes"

// Q chat panel (SUPER+A): type or talk to Q from the bar, voice and text in one log. Lives in the right-edge
// drawer in shell.qml (qDrawer), which sizes it and slides it in while bar.state is "q_chat".
// Backend: scripts/q_voice.py (the same engine as SUPER+T); typed turns run `q_voice.py turn --text`.
// Every client process appends its events to $XDG_RUNTIME_DIR/q-voice/events.jsonl and shell.qml tails
// that into root.qEvent, so turns show up here live (your words while you talk, then the reply) whether
// they came from SUPER+T, the mic button or the text box. Voice goes through q_voice.sh (same engine and
// pid as SUPER+T); typed turns run the client directly. History: ~/.local/state/q-voice/chat.jsonl.
Item {
  id: chat

  readonly property bool isOpen: bar.state === "q_chat"

  // the drawer's look (redesign 2026-12-19): frosted glass over the wallpaper, one wallpaper-derived accent and a
  // second tone for your bubbles. Every token lives in QPanelTheme.qml (ui); the old names below map onto it so the
  // rest of the file and anything reading them keep working.
  QPanelTheme { id: ui; z: -3 }               // also the hidden sampling canvas, under the backdrop
  // the shell's metric names at the panel's scale (ui.k, local.js panelScale), for QMdView and the older parts
  QtObject {
    id: qm
    function s(px) { return ui.s(px) }
    readonly property real fontTiny: Math.round(metrics.fontTiny * ui.k)
    readonly property real fontSmall: Math.round(metrics.fontSmall * ui.k)
    readonly property real fontNormal: Math.round(metrics.fontNormal * ui.k)
    readonly property real fontLarge: Math.round(metrics.fontLarge * ui.k)
    readonly property real spacingSmall: Math.round(metrics.spacingSmall * ui.k)
    readonly property real spacingNormal: Math.round(metrics.spacingNormal * ui.k)
    readonly property real spacingLarge: Math.round(metrics.spacingLarge * ui.k)
    readonly property real radiusNormal: Math.round(metrics.radiusNormal * ui.k)
  }
  readonly property real panelScale: ui.k     // local.js panelScale (Beck, 2026-12-09: 1.5x on the laptop)
  readonly property real radius: ui.rLg
  readonly property color gold: ui.accent
  readonly property color goldDim: ui.accentLine
  readonly property color crimson: ui.bubble
  readonly property color crimsonHi: ui.alpha(ui.accent, 0.40)   // text selection
  readonly property color violet: ui.accent
  readonly property color ink: ui.ink
  readonly property color inkDim: ui.inkDim
  readonly property color inkMute: ui.inkMute
  readonly property color glass: ui.fill
  // Markdown in Q's replies (QMd.js -> QMdView blocks, code highlighted by QHl.js); opaque colours for the HTML
  readonly property var mdColors: ({ text: "" + ink, strong: "#ffffff", muted: "" + inkMute, code: "" + Qt.lighter(ui.accent, 1.08),
                                     codeBg: "#1d1e28", link: "" + ui.accent,
                                     border: "#3a3d4c", th: "#262833", quote: "" + inkDim })

  readonly property string python: root.home + "/.local/share/q-voice/venv/bin/python"
  readonly property string client: root.home + "/.config/scripts/q_voice.py"
  readonly property string stateDir: (Quickshell.env("XDG_STATE_HOME") || (root.home + "/.local/state")) + "/q-voice"
  // workspaces (Beck, 2026-12-03): each its own gateway conversation and history; "main" is the original one
  readonly property string historyPath: wsCurrent === "main" ? stateDir + "/chat.jsonl" : stateDir + "/ws/" + wsCurrent + "/chat.jsonl"
  property var wsList: [{ id: "main", name: "Main" }]
  property string wsCurrent: "main"
  property var wsUnread: ({})            // id -> true: a reply arrived there while another workspace was on screen
  property string typedWs: "main"        // where the typed turn in flight was sent
  property bool wsSwitching: false
  property string wsEditing: ""          // id being renamed, "+" while a new one is being named
  property string wsArmed: ""            // id whose delete was clicked once (click again within 3 s)
  Timer { id: wsDisarm; interval: 3000; onTriggered: chat.wsArmed = "" }
  function wsEnv() { return ["env", "Q_WS=" + wsCurrent] }
  FileView {
    id: wsFile
    path: chat.stateDir + "/workspaces.json"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: {
      try {
        let d = JSON.parse(text())
        let l = (d.list || []).filter(w => w && /^[a-z0-9][a-z0-9-]{0,31}$/.test(w.id || ""))
        if (!l.some(w => w.id === "main")) l.unshift({ id: "main", name: "Main" })
        chat.wsList = l
        let cur = l.some(w => w.id === d.current) ? d.current : "main"
        if (cur !== chat.wsCurrent) chat.showWs(cur)
      } catch (e) {}
    }
  }
  // the queue of `q_voice.py ws ...` writes, run one at a time
  property var wsJobs: []
  function wsRun(args) { wsJobs = wsJobs.concat([args]); if (!wsProc.running) wsNext() }
  function wsNext() {
    if (!wsJobs.length) return
    let a = wsJobs[0]; wsJobs = wsJobs.slice(1)
    wsProc.command = [python, client, "ws"].concat(a)
    wsProc.running = true
  }
  Process {
    id: wsProc
    onExited: Qt.callLater(chat.wsNext)        // workspaces.json changes; wsFile picks it up
  }
  function showWs(id) {                          // put a workspace on screen (no write)
    if (id === wsCurrent) return
    let u = Object.assign({}, wsUnread); delete u[id]; wsUnread = u
    wsSwitching = true
    messages.clear()
    wsCurrent = id                                 // historyPath follows; historyFile reloads and loadHistory runs
    historyFile.reload()
    readModel()
  }
  function switchWs(id) {
    if (!wsList.some(w => w.id === id)) return
    wsEditing = ""
    showWs(id)
    wsRun(["switch", id])                          // voice (SUPER+T) follows the workspace on screen
    input.forceActiveFocus()
  }
  function switchBy(step) {
    let i = wsList.findIndex(w => w.id === wsCurrent)
    if (wsList.length > 1) switchWs(wsList[(i + step + wsList.length) % wsList.length].id)
  }
  function newWs(name) { wsEditing = ""; if (name.trim()) wsRun(["new", name.trim()]); input.forceActiveFocus() }
  function renameWs(id, name) { wsEditing = ""; if (name.trim()) wsRun(["rename", id, name.trim()]); input.forceActiveFocus() }
  function deleteWs(id) {
    if (id === "main") return
    if (wsArmed !== id) { wsArmed = id; wsDisarm.restart(); return }
    wsArmed = ""
    if (id === wsCurrent) showWs("main")
    wsRun(["delete", id])
  }
  readonly property string voiceSh: root.home + "/.config/scripts/q_voice.sh"

  // whose machine this is (profile name), from the local ~/.config/q-voice/speakers.json: their turns get no name tag
  property string owner: ""
  FileView {
    path: (Quickshell.env("Q_SPEAKERS") || (root.home + "/.config/q-voice/speakers.json"))
    printErrors: false
    onLoaded: { try { chat.owner = (JSON.parse(text()).owner || "").toLowerCase() } catch (e) {} }
  }

  property string status: ""            // listening / thinking / speaking ...
  property string lastTyped: ""
  property int wordPtr: -1              // token index of the word being read aloud in the latest reply

  // ---- background agents (bridge -> q-inbox.service -> $XDG_RUNTIME_DIR/q-voice/agents.json)
  property var agents: []
  property string openAgent: ""         // id of the agent whose task/result is expanded
  property string openRuns: ""          // id of the agent whose earlier runs are listed
  property real now: Date.now()
  // One row per agent session, showing its latest run. A finished agent that gets a follow-up comes back as
  // "queued" (follow-up accepted, not started) then "running" with run > 1; earlier runs sit in a.runs.
  function agentActive(a) { return a.status === "running" || a.status === "queued" }
  // cancel: the X arms on the first click and cancels on the second (within 3 s), so a stray click can't kill one
  property string armedCancel: ""
  property var cancelling: ({})
  Timer { id: disarm; interval: 3000; onTriggered: chat.armedCancel = "" }
  function cancelAgent(a) {
    if (armedCancel !== a.id) { armedCancel = a.id; disarm.restart(); return }
    armedCancel = ""
    let c = Object.assign({}, cancelling); c[a.id] = true; cancelling = c
    let e = Object.assign({}, cancelErr); delete e[a.id]; cancelErr = e
    // `openclaw tasks cancel` is gone since 2026.11.3 (and the laptop has no CLI): q_voice.sh abort-agent finds the
    // child's run from this panel's session and cancels it over the gateway, printing {ok, error}
    cancelQueue = cancelQueue.concat([a.id]); cancelNext()
  }
  property var cancelErr: ({})          // agent id -> why its cancel failed (shown on its row)
  property var cancelQueue: []
  function cancelNext() {
    if (cancelProc.running || cancelQueue.length === 0) return
    cancelProc.key = cancelQueue[0]; cancelQueue = cancelQueue.slice(1)
    cancelProc.command = [voiceSh, "abort-agent", cancelProc.key]
    cancelProc.running = true
  }
  function cancelFailed(key, msg) {
    let c = Object.assign({}, cancelling); delete c[key]; cancelling = c
    let e = Object.assign({}, cancelErr); e[key] = msg || "cancel failed"; cancelErr = e
  }
  Process {
    id: cancelProc
    property string key: ""
    property string out: ""
    stdout: StdioCollector { onStreamFinished: cancelProc.out = text }
    onExited: (code, st) => {
      let r = null
      try { r = JSON.parse(cancelProc.out.trim().split("\n").pop()) } catch (e) {}
      if (code !== 0 || !r || !r.ok) chat.cancelFailed(cancelProc.key, (r && r.error) || ("exit " + code))
      cancelProc.out = ""
      Qt.callLater(chat.cancelNext)
    }
  }
  // the latest thing a running agent said about its progress: the last sentence of its running summary
  function agentLatest(a) {
    let r = (a.result || "").trim()
    if (!r) return ""
    let m = r.match(/[^.!?]+[.!?]*$/)
    return m ? m[0].trim() : r
  }
  // finished agents drop off 30 min after they end; running/queued ones always show
  readonly property var shownAgents: agents.filter(a => agentActive(a) || !a.endedAt || now - a.endedAt < 30 * 60 * 1000)
  readonly property int agentsRunning: shownAgents.filter(a => a.status === "running").length
  readonly property int agentsQueued: shownAgents.filter(a => a.status === "queued").length
  readonly property int agentsFailed: shownAgents.filter(a => !agentActive(a) && a.status !== "done").length
  FileView {
    id: agentsFile
    path: (Quickshell.env("XDG_RUNTIME_DIR") || "/tmp") + "/q-voice/agents.json"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: { try { chat.agents = JSON.parse(text()).agents || [] } catch (e) {} }
  }
  Timer { interval: 1000; repeat: true; running: chat.isOpen && chat.agentsRunning + chat.agentsQueued > 0; onTriggered: chat.now = Date.now() }
  Timer { interval: 60000; repeat: true; running: chat.isOpen; triggeredOnStart: true; onTriggered: chat.now = Date.now() }
  function fmtDur(ms) {
    let s = Math.max(0, Math.round(ms / 1000))
    if (s < 60) return s + "s"
    let m = Math.floor(s / 60)
    if (m < 60) return m + "m " + (s % 60) + "s"
    return Math.floor(m / 60) + "h " + (m % 60) + "m"
  }
  function agentWhen(a) {
    if (a.status === "queued") return "queued " + fmtDur(now - (a.startedAt || now))
    if (a.status === "running") return "running " + fmtDur(now - (a.startedAt || now))
    let took = (a.endedAt && a.startedAt) ? "took " + fmtDur(a.endedAt - a.startedAt) : ""
    let ago = a.endedAt ? fmtDur(Date.now() - a.endedAt) + " ago" : ""
    return [took, ago].filter(x => x).join(" · ")
  }
  // a little icon per agent, picked from its label (then its task): Symbols Nerd Font, Material Design set
  readonly property var agentIcons: [
    [/lion|avatar|portrait|svg|icon|draw|art\b|paint|sprite|image/, 0xf03d8],            // palette
    [/\bgit\b|commit|push|branch|merge|rebase/, 0xf02a2],                               // git
    [/review|audit|verify/, 0xf08a8],                                                   // clipboard check
    [/\btest|benchmark|spike|prototype/, 0xf0096],                                      // flask
    [/\bbug|\bfix|debug|crash|broke/, 0xf0a30],                                         // bug
    [/satellite|goes|orbit|perigee|starlink|cubesat|sentinel/, 0xf0471],                // satellite
    [/dish|antenna|\bsdr|radio|\brf\b|hrit|satdump/, 0xf1119],                          // antenna
    [/voice|audio|tts|speak|speech|\bmic\b|sound/, 0xf147d],                            // waveform
    [/rocket|launch|space ?job/, 0xf14df],                                              // rocket
    [/homework|aero ?\d|controls|latex|math|equation|derive/, 0xf0871],                 // function
    [/\bcad\b|freecad|mount|gimbal|\bprint|\b3d\b|mesh|\bfea\b/, 0xf01a7],              // cube
    [/research|search|look up|\bfind|\bweb\b|compare/, 0xf0349],                        // magnify
    [/resume|cover letter|write|draft|\bdoc|essay|letter|notes/, 0xf0cb6],              // pencil
    [/\bmail|inbox/, 0xf01f0],                                                          // envelope
    [/calendar|schedule|remind/, 0xf0e18],                                              // calendar
    [/music|song|playlist/, 0xf0387],                                                   // note
    [/chart|plot|graph|\bdata\b|stats/, 0xf012a],                                       // chart
    [/build|compile|cargo|rust|install|package/, 0xf1323],                              // hammer & wrench
    [/panel|quickshell|\bui\b|layout|theme|\bbar\b|widget|hyprland/, 0xf0a07],          // monitor
    [/config|setup|service|systemd|gateway|automation/, 0xf08bb],                       // cog
    [/clean|tidy|prune|trash/, 0xf00e2],                                                // broom
    [/security|harden|firewall/, 0xf0cc8],                                              // shield
  ]
  function agentIcon(a) {
    for (let s of [a.label || "", a.task || ""]) {
      let t = s.toLowerCase()
      for (let [re, cp] of agentIcons) if (re.test(t)) return String.fromCodePoint(cp)
    }
    return String.fromCodePoint(0xf06a9)                                                // robot
  }
  function agentTint(a) {
    return a.status === "running" ? ui.accent : a.status === "queued" ? ui.attention
         : a.status === "done" ? ui.ok : ui.error
  }
  // ---- silent progress box (Beck, 2026-11-10): while agents spawned from a panel run (agents.json rows from
  // q_agents.py: label, startedAt, step) ONE grey box sits at the foot of the chat, under the newest message and
  // above the input, same bubble, width and font as Q's replies, header "Agents: progress". It is rewritten in place
  // every blipEvery seconds; a finished agent shows its done/stopped line in it, and the box goes blipLinger ms
  // after the last one ends. It lives in blipModel (0 or 1 row) as the log's footer, never as a row of messages:
  // never spoken, never in chat.jsonl, the gateway or the hub, no model turn, and a history or shell reload can't
  // leave copies behind. local.js agentBlips = seconds between rewrites (default 20), 0 = off.
  readonly property int blipEvery: (typeof Local.agentBlips === "number") ? Local.agentBlips : 20
  readonly property int blipLinger: 120000
  property var blipSeen: ({})               // id -> label for agents live at the last rewrite, to catch their finish
  property var blipDone: ({})               // id -> { at, label, line }: finished agents, shown for blipLinger
  readonly property bool blipLive: blipEvery > 0 && agents.some(a => a.panel !== false && agentActive(a))
  ListModel { id: blipModel }               // the box: 0 or 1 row, role "blip"
  function blipRow(text) { return { role: "blip", text: text, speaker: "", pending: false, hl: -1, spoken: -1, imgs: "" } }
  function makeBlip() {
    if (blipEvery <= 0) { blipSeen = ({}); blipDone = ({}); blipModel.clear(); return }
    let t = Date.now(), seen = {}, done = {}, rows = []
    for (let a of agents) {
      if (a.panel === false || !agentActive(a)) continue
      seen[a.id] = a.label || "agent"
      let when = (a.status === "queued" ? "queued " : "") + fmtDur(t - (a.startedAt || t))
      rows.push({ label: a.label || "agent", line: when + (a.step ? " · " + a.step : "") })
    }
    for (let id in blipDone) if (!seen[id] && t - blipDone[id].at < blipLinger) done[id] = blipDone[id]
    for (let a of agents) {                 // finished since the last rewrite: its closing line stays a while
      if (a.panel === false || seen[a.id] || !blipSeen[a.id] || done[a.id]) continue
      let took = (a.endedAt && a.startedAt) ? " after " + fmtDur(a.endedAt - a.startedAt) : ""
      done[a.id] = { at: t, label: a.label || "agent", line: (a.status === "done" ? "done" : "stopped (" + a.status + ")") + took }
    }
    for (let id in blipSeen) if (!seen[id] && !done[id])   // gone from agents.json without a final row
      done[id] = { at: t, label: blipSeen[id], line: "ended" }
    blipSeen = seen
    blipDone = done
    for (let id in done) rows.push(done[id])
    if (!rows.length) { if (blipModel.count) { blipModel.clear(); console.info("q-blip: box gone") } return }
    let text = "» Agents: progress\n" + rows.map(r => r.label + "  ·  " + r.line).join("\n")
    if (blipModel.count) blipModel.setProperty(0, "text", text)
    else { blipModel.append(blipRow(text)); console.info("q-blip: box shown, " + rows.length + " line(s)") }
    scrollDown()
  }
  Timer { interval: Math.max(5, chat.blipEvery) * 1000; repeat: true; running: chat.blipLive; triggeredOnStart: true; onTriggered: chat.makeBlip() }
  onBlipLiveChanged: if (!blipLive) makeBlip()          // the last one ended: its closing line now
  Timer { interval: 10000; repeat: true; running: !chat.blipLive && blipModel.count > 0; onTriggered: chat.makeBlip() }   // closing lines age out, then the box goes
  readonly property bool voiceBusy: root.voiceState !== "idle"      // SUPER+T / mic engine running a turn
  // typed turns run detached (a shell reload must not kill them); typedPending tracks ours until the client exits
  property bool typedPending: false
  readonly property bool busy: typedPending || voiceBusy
  readonly property string mode: typedPending ? "text" : voiceBusy ? "voice" : ""
  readonly property string typedPid: (Quickshell.env("XDG_RUNTIME_DIR") || "/tmp") + "/q-voice/typed.pid"

  // one accent for every live state; speaking reads in the text tone, errors in red, idle muted
  readonly property color statusColor: {
    switch (status) {
    case "listening":    return ui.accent;
    case "transcribing": return ui.accent;
    case "thinking":     return ui.accent;
    case "speaking":     return ui.ink;
    case "error":        return ui.error;
    default:             return typedPending ? ui.accent : ui.inkMute;
    }
  }
  readonly property bool working: status === "thinking" || status === "transcribing" || (typedPending && status === "")

  ListModel { id: messages }   // role: user | q | error | blip; text; speaker; pending

  onIsOpenChanged: {
    if (isOpen) {
      if (!busy) loadHistory()
      chat.readModel()
      input.forceActiveFocus()
    }
  }

  // ---- history (chat.jsonl, newest last)
  FileView {
    id: historyFile
    path: chat.historyPath
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: if (!chat.busy || chat.wsSwitching) { chat.wsSwitching = false; chat.loadHistory() }
    onLoadFailed: if (chat.wsSwitching) { chat.wsSwitching = false; messages.clear() }   // a new workspace: no history yet
  }

  function loadHistory() {
    let lines = (historyFile.text() || "").split("\n").filter(l => l.trim() !== "").slice(-80)
    messages.clear()                                     // the progress box is the footer, not a message row
    for (let l of lines) {
      try {
        let e = JSON.parse(l)
        messages.append({ role: e.role, text: e.text, speaker: e.speaker || "", pending: false, hl: -1,
                          spoken: (typeof e.spoken === "number") ? e.spoken : -1, imgs: (e.images || []).join("\n") })
      } catch (err) {}
    }
    scrollDown(true)
  }

  // follow new messages only while the log is at the bottom; reading back up isn't interrupted
  property bool follow: true
  readonly property real gutter: ui.s(12)            // room on the right for the scrollbar
  function scrollDown(force) {
    if (force) follow = true
    if (follow) Qt.callLater(() => log.positionViewAtEnd())
  }

  function liveUser() {
    for (let i = messages.count - 1; i >= 0 && i >= messages.count - 3; i--)
      if (messages.get(i).role === "user" && messages.get(i).pending) return i
    return -1
  }
  function dropLiveUser() { let i = liveUser(); if (i >= 0) messages.remove(i) }

  function lastQ() {
    let n = messages.count
    return n > 0 && messages.get(n - 1).role === "q" && messages.get(n - 1).pending ? n - 1 : -1
  }

  // ---- LaTeX in Q's replies ($...$ or \(...\) inline, $$...$$ or \[...\] on its own line): typeset by
  //      scripts/q_eq.py into transparent PNGs in ink colour, cached by a hash of the source, shown as inline images.
  //      Until a picture is ready (or if it can't be typeset) the source shows as text. q_voice.py never speaks it.
  readonly property string eqDir: (Quickshell.env("XDG_CACHE_HOME") || (root.home + "/.cache")) + "/q-voice/eq"
  readonly property int eqDpi: Math.round(ui.s(15) * 6.4 * 2)   // 12pt = the body's 15px, drawn at 2x for sharpness
  property var eqSizes: ({})        // key -> [w, h] in logical px, or false when it failed
  property var eqWant: []           // queued {key, tex, display}; plain JS list, changing it notifies nothing
  function eqParts(s) {             // [{text}, {text, tex, display}, ...]; a lone $ (prices) stays text
    let out = [], last = 0, m
    let rx = /\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\(([\s\S]+?)\\\)|(^|[^\\$\w])\$(?=\S)([^$\n]*?[^\s\\])\$(?![\w$])/g
    while ((m = rx.exec(s)) !== null) {
      let at = m.index + (m[4] || "").length
      if (at > last) out.push({ text: s.slice(last, at) })
      out.push({ text: s.slice(at, rx.lastIndex), tex: (m[1] || m[2] || m[3] || m[5]).trim(), display: !!(m[1] || m[2]) })
      last = rx.lastIndex
    }
    if (last < s.length) out.push({ text: s.slice(last) })
    return out
  }
  function eqHtml(p, maxW) {        // the <img> for a math part, or "" while it's not ready
    let key = Qt.md5((p.display ? "D|" : "I|") + chat.ink + "|" + chat.eqDpi + "|" + p.tex)
    let sz = chat.eqSizes[key]
    if (sz === undefined) {
      if (!chat.eqWant.some(q => q.key === key)) chat.eqWant.push({ key: key, tex: p.tex, display: p.display })
      Qt.callLater(chat.eqNext)
    }
    if (!sz) return ""
    let k = Math.min(1, maxW / sz[0])
    return "<img src=\"file://" + chat.eqDir + "/" + key + ".png\" width=\"" + Math.round(sz[0] * k)
           + "\" height=\"" + Math.round(sz[1] * k) + "\" style=\"vertical-align: middle\">"
  }
  function eqNext() {
    if (eqProc.running || chat.eqWant.length === 0) return
    let q = chat.eqWant[0]
    eqProc.job = q
    eqProc.command = ["python3", root.home + "/.config/scripts/q_eq.py", chat.eqDir + "/" + q.key + ".png",
                      chat.ink.toString(), q.display ? "1" : "0", String(chat.eqDpi), q.tex]
    eqProc.running = true
  }
  Process {
    id: eqProc
    property var job: null
    stdout: StdioCollector {
      onStreamFinished: {
        let wh = text.trim().split(/\s+/).map(Number), s = Object.assign({}, chat.eqSizes)
        s[eqProc.job.key] = wh.length === 2 && wh[0] > 0 ? [wh[0] / 2, wh[1] / 2] : false
        chat.eqSizes = s
        chat.eqWant = chat.eqWant.filter(q => q.key !== eqProc.job.key)
        Qt.callLater(chat.eqNext)
      }
    }
    onExited: Qt.callLater(chat.eqNext)
  }

  // ---- one turn = one client process
  // ---- attachments: Ctrl+V images from the clipboard (wl-paste), dropped files, or the paperclip picker,
  //      sent with the next message
  property var attachments: []
  property string preview: ""            // image path shown enlarged over the panel (click a picture)
  function isImage(p) { return /\.(png|jpe?g|webp|gif|bmp)$/i.test(p) }
  function attach(path) { if (path && attachments.length < 8) attachments = attachments.concat([path]) }
  function unattach(i) { let a = attachments.slice(); a.splice(i, 1); attachments = a }
  Process {
    id: pasteProc
    property bool gotImage: false
    command: ["bash", "-c", "d=\"$HOME/.local/state/q-voice/images\"; mkdir -p \"$d\"; " +
              "t=$(wl-paste -l 2>/dev/null | grep -m1 '^image/'); [ -n \"$t\" ] || exit 0; " +
              "f=\"$d/paste-$(date +%s%3N).${t#image/}\"; wl-paste -t \"$t\" > \"$f\" && echo \"$f\""]
    stdout: SplitParser { onRead: data => { if (data.trim()) { pasteProc.gotImage = true; chat.attach(data.trim()) } } }
    onExited: (code, st) => { if (!gotImage) input.paste() }   // no image on the clipboard: normal text paste
  }
  function pasteImage() { pasteProc.gotImage = false; pasteProc.running = true }
  DropArea {
    anchors.fill: parent
    keys: ["text/uri-list"]
    onDropped: drop => {
      for (let u of drop.urls) {
        let p = decodeURIComponent(u.toString().replace(/^file:\/\//, ""))
        chat.attach(p)
      }
    }
  }

  function send() {
    let t = input.text.trim()
    if ((t === "" && attachments.length === 0) || busy) return
    turnAnswered = false
    lastTyped = t
    input.text = ""
    follow = true
    // q_voice.py doesn't upload attachments, and Q runs on this machine: hand over the paths and Q reads them
    if (attachments.length) t = (t ? t + "\n\n" : "") + "[attached: " + attachments.join(", ") + "]"
    let cmd = wsEnv().concat([python, client, "turn", "--json", "--text", t])   // typed turns stay quiet; the reply shows here
    typedWs = wsCurrent
    for (let a of attachments) if (chat.isImage(a)) cmd.push("--image", a)
    attachments = []
    typedPending = true
    Quickshell.execDetached(cmd)
  }

  // pencil on one of your messages: interrupt whatever is running and load that message into the box
  function editMessage(t) {
    if (busy) { input.text = ""; stop() }
    input.text = t
    input.cursorPosition = t.length
    input.forceActiveFocus()
  }

  // same as SUPER+T: starts listening, or while a voice turn runs: send now / interrupt and listen again
  function micPressed() { if (!typedPending) Quickshell.execDetached([voiceSh, "toggle"]) }

  // interrupt and edit (like Claude Code): stopping a typed turn puts what you sent back in the box to fix and resend
  function stop() {
    turnAnswered = true                  // a stopped turn is not a failure
    if (typedPending && input.text === "") { input.text = lastTyped; input.cursorPosition = input.text.length }
    if (typedPending) Quickshell.execDetached(["bash", "-c", "kill -TERM $(cat '" + typedPid + "') 2>/dev/null"])
    if (voiceBusy) Quickshell.execDetached([voiceSh, "cancel"])
  }

  Connections {
    target: root
    function onQEvent(ev) { chat.onEvent(ev) }
    function onVoiceStateChanged() {
      if (root.voiceState === "idle") { chat.typedPending = false; chat.settle() }
    }
  }

  function settle() {
    status = ""
    dropLiveUser()
    for (let i = 0; i < messages.count; i++) if (messages.get(i).pending) messages.setProperty(i, "pending", false)
    historyFile.reload()
  }

  property bool turnAnswered: true
  function onEvent(ev) {
    let evWs = ev.ws || "main"                // events from before workspaces, and q-inbox reports, are Main's
    if (evWs !== wsCurrent) {                 // another workspace's turn: its history has it; flag the tab
      if (ev.type === "done" || ev.type === "error" || ev.type === "delta") turnAnswered = true
      if ((ev.type === "done" && (ev.reply || "") !== "") || ev.type === "report" || ev.type === "delta") {
        if (!wsUnread[evWs]) { let u = Object.assign({}, wsUnread); u[evWs] = true; wsUnread = u }
      }
      if (ev.type === "exit" && typedPending && typedWs === evWs) { turnAnswered = true; typedPending = false }
      if (ev.type === "state" && ev.state === "idle") status = ""
      return
    }
    if (ev.type === "done" || ev.type === "error" || ev.type === "delta") turnAnswered = true
    switch (ev.type) {
    case "state":
      status = ev.state === "idle" ? "" : ev.state
      if (ev.state === "listening") dropLiveUser()      // new listen round: nothing heard yet
      break
    case "speech_start":                 // live bubble for what you're saying, filled in by partials
      status = "listening"
      if (liveUser() < 0) messages.append({ role: "user", text: "…", speaker: "", pending: true, hl: -1, spoken: -1, imgs: "" })
      break
    case "partial": {
      let i = liveUser()
      if (i < 0) messages.append({ role: "user", text: ev.text, speaker: "", pending: true, hl: -1, spoken: -1, imgs: "" })
      else messages.setProperty(i, "text", ev.text)
      break
    }
    case "transcript": {
      let i = ev.via === "voice" ? liveUser() : -1
      if (i >= 0) {
        messages.setProperty(i, "text", ev.text)
        messages.setProperty(i, "speaker", ev.speaker || "")
        messages.setProperty(i, "pending", false)
      } else {
        messages.append({ role: "user", text: ev.text, speaker: ev.speaker || "", pending: false, hl: -1, spoken: -1,
                          imgs: (ev.images || []).join("\n") })
      }
      break
    }
    case "word": {                       // the word being spoken right now (-1 = done reading)
      let m = -1
      for (let k = messages.count - 1; k >= 0 && k >= messages.count - 4; k--)
        if (messages.get(k).role === "q") { m = k; break }
      if (m < 0) break
      if (ev.i < 0) { messages.setProperty(m, "hl", -1); wordPtr = -1; break }
      let norm = w => (w || "").toLowerCase().replace(/[^a-z0-9']/g, "")
      let toks = chat.eqParts(chat.stripTags(chat.splitHead(messages.get(m).text)[1])).filter(p => p.tex === undefined)   // equations aren't spoken
                   .map(p => p.text).join(" ").split(/\s+/).filter(t => t !== "")
      let want = norm(ev.w), hit = -1
      for (let k = wordPtr + 1; k < toks.length && k <= wordPtr + 8; k++)
        if (norm(toks[k]) === want) { hit = k; break }
      if (hit < 0) hit = Math.min(wordPtr + 1, toks.length - 1)   // no exact match (numbers, contractions): step on
      wordPtr = hit
      messages.setProperty(m, "hl", hit)
      break
    }
    case "delta": {
      let i = lastQ()
      if (i < 0) { messages.append({ role: "q", text: ev.text, speaker: "", pending: true, hl: -1, spoken: -1, imgs: "" }); wordPtr = -1 }
      else messages.setProperty(i, "text", messages.get(i).text + ev.text)
      break
    }
    case "done": {
      let i = lastQ()
      if (i >= 0 && !ev.reply && /^NO_REPLY\.?$/.test(messages.get(i).text.trim())) {
        messages.remove(i)                 // gateway's silent-turn token streamed in: nothing to show
        break
      }
      if (i >= 0) {
        if (ev.reply) messages.setProperty(i, "text", ev.reply)
        messages.setProperty(i, "pending", false)
        messages.setProperty(i, "spoken", (typeof ev.spoken === "number") ? ev.spoken : -1)
      } else if (ev.reply) {
        messages.append({ role: "q", text: ev.reply, speaker: "", pending: false, hl: -1,
                          spoken: (typeof ev.spoken === "number") ? ev.spoken : -1, imgs: "" })
      }
      if ((ev.reply || "").startsWith("Panel model:")) chat.readModel()   // a typed /model switched it
      break
    }
    case "spoken": {                     // the gate closed mid-stream: split the live bubble at its spoken heading
      let i = lastQ()
      if (i >= 0 && typeof ev.at === "number") messages.setProperty(i, "spoken", ev.at)
      break
    }
    case "report":                       // a background agent finished (q-inbox.service)
      messages.append({ role: "q", text: ev.text, speaker: "", pending: false, hl: -1,
                        spoken: (typeof ev.spoken === "number") ? ev.spoken : -1, imgs: "" })
      break
    case "error":
      dropLiveUser()
      messages.append({ role: "error", text: ev.message || "error", speaker: "", pending: false, hl: -1, spoken: -1, imgs: "" })
      break
    case "exit":
      if (typedPending && !turnAnswered)   // the turn ended with no reply and no error: say so instead of vanishing
        messages.append({ role: "error", text: "no reply came back", speaker: "", pending: false, hl: -1, spoken: -1, imgs: "" })
      turnAnswered = true
      typedPending = false
      if (!voiceBusy) dropLiveUser()
      break
    }
    scrollDown()
  }

  // ---- layout: a deep-space drawer. Portrait, name and status up top against a nebula, the conversation under
  //      that, then the agents tray, pending attachments and the input at the bottom.
  readonly property real pad: ui.s(20)

  // ElevenLabs audio tags ([chuckles], [low, sultry] ...) are for the voice only, never shown; while a reply streams,
  // a half-arrived tag at the end is hidden too. Same pattern as _TAG in q_voice.py.
  // Fenced code (```...```, still open while streaming) is left exactly as written: it shows in its own copy box.
  function stripTags(s) {
    return (s || "").split(/(```[\s\S]*?(?:```|$))/).map((p, i) => i % 2 ? p
      : p.replace(/\[[a-z][a-z' ,-]{1,40}\]/g, "").replace(/\[[a-z][a-z' ,-]{0,40}$/, "").replace(/ {2,}/g, " ").replace(/^ +/gm, "")).join("")
  }
  // Agent header (Beck, 2026-11-10): a reply's first line "» Agent: <label>" (or "» Agents: a · b", "» Q") names
  // the agent it is about. Shown as a small line at the top of the bubble, never spoken (q_voice.py Splitter drops it).
  // what a reply bubble shows of `s`: header line, MEDIA lines and audio tags off (row.shown; row.cut maps through it)
  function shownOf(s) { return chat.stripTags(chat.splitHead(s)[1].replace(/^[ \t]*MEDIA:\S.*$\n?/gm, "")) }
  function splitHead(s) {
    let m = /^\s*»[ \t]*([^\n]*)(?:\n|$)/.exec(s || "")
    return m ? [m[1].trim(), (s || "").slice(m[0].length)] : ["", s || ""]
  }

  // body: frosted glass. The wallpaper's thumbnail, cover-scaled to this screen like the wallpaper itself and
  // blurred once at a quarter of the size (a cached layer: it only re-renders when the wallpaper changes), shows
  // through a dark scrim; it stays put while the drawer slides. No still (a live wallpaper): the flat panel colour.
  // where this panel sits on its screen (the bar window covers the screen): summed up the parent chain, so the
  // binding follows the drawer's slide and any re-layout
  readonly property point scr: { let x = 0, y = 0; for (let p = chat; p; p = p.parent) { x += p.x; y += p.y } return Qt.point(x, y) }
  ClippingRectangle {
    id: surface
    z: -2
    anchors.fill: parent
    radius: ui.rLg
    color: ui.flat
    Item {
      id: backdrop
      visible: ui.hasWall
      x: -chat.scr.x; y: -chat.scr.y
      width: metrics.screenW; height: metrics.screenH
      // decoded tiny (already soft when scaled up), then blurred; the software renderer has no shader effects, so
      // there it shows the soft picture alone
      layer.enabled: visible && GraphicsInfo.api !== GraphicsInfo.Software
      layer.smooth: true
      layer.textureSize: Qt.size(Math.max(1, Math.round(width / 4)), Math.max(1, Math.round(height / 4)))
      layer.effect: MultiEffect { blurEnabled: true; blur: 1.0; blurMax: 32; saturation: 0.1 }
      Image {
        anchors.fill: parent
        source: ui.thumb
        sourceSize.width: 192
        fillMode: Image.PreserveAspectCrop
        asynchronous: true
        smooth: true
      }
    }
    Rectangle { anchors.fill: parent; color: ui.scrim }
  }
  Rectangle {                                   // hairline edge
    z: -1
    anchors.fill: parent
    radius: ui.rLg
    color: "transparent"
    border.width: 1
    border.color: ui.hairline
  }

  // header (redesign 2026-12-19): the portrait disc with its thin state ring on the left; beside it one quiet line
  // (Q · status | Voice | Model) and under it the agents as small round chips; usage and the agent count top right.
  // root.showLion false (local.js): no portrait, a zero-width avatar keeps the header compact and its timers stopped
  readonly property real headH: Math.max(avatar.height, headCol.implicitHeight)
  LionAvatar {
    id: avatar
    visible: root.showLion
    width: root.showLion ? Math.round(Math.min(ui.s(104), chat.height * 0.14)) : 0
    height: root.showLion ? width : 0
    x: chat.pad
    y: chat.pad
    restColor: ui.alpha(ui.ink, 0.14)
    restOpacity: 1
    accentColor: ui.accent
    speakColor: ui.inkDim
    errorColor: ui.error
    // the idle yawn: every 20 s while the panel is open and no typed turn is in flight, for as long as no message
    // comes (Beck, 2026-10-06); only a message, sent or received, starts the wait over
    idleYawn: chat.isOpen && !chat.busy
    idleYawnSecs: 20
    Connections {
      target: messages
      function onRowsInserted() { avatar.poke() }
      function onDataChanged() { avatar.poke() }
    }
    // click: show / hide the corner lion (shell.qml) on this screen; it outlives the panel
    HoverHandler { cursorShape: Qt.PointingHandCursor }
    TapHandler {
      onTapped: {
        let here = barWindow.modelData.name
        if (root.qCorner && root.qCornerScreen === here) root.qCorner = false
        else { root.qCornerScreen = here; root.qCorner = true }
      }
    }
  }


  Column {
    id: headCol
    x: avatar.x + avatar.width + (root.showLion ? ui.sp4 : 0)
    y: chat.pad + (chat.headH - implicitHeight) / 2
    width: parent.width - chat.pad - x
    spacing: ui.sp2
    Row {
      id: statusRow
      height: ui.s(30)
      spacing: ui.sp2
      Text {
        id: title
        anchors.verticalCenter: parent.verticalCenter
        text: "Q"
        color: ui.ink
        font.family: ui.font
        font.weight: Font.Bold
        font.pixelSize: ui.tLg
      }
      Text {
        anchors.verticalCenter: parent.verticalCenter
        text: "·"
        color: ui.inkMute
        font.family: ui.font; font.pixelSize: ui.tSm
      }
      // with no portrait the ring sits here; a still dot stands in for it otherwise only while there's an error
      QBusyRing {
        anchors.verticalCenter: parent.verticalCenter
        width: ui.s(12); height: width
        stroke: Math.max(1.5, ui.s(2))
        running: !root.showLion && chat.working
        color: ui.accent
        animate: chat.isOpen
      }
      Rectangle {
        id: dot
        visible: chat.status === "error" || (!root.showLion && !chat.working && chat.status !== "")
        anchors.verticalCenter: parent.verticalCenter
        width: ui.s(7); height: width; radius: width / 2
        color: chat.statusColor
      }
      Text {
        anchors.verticalCenter: parent.verticalCenter
        text: ({ listening: "Listening", transcribing: "Decoding…", thinking: "Thinking…", speaking: "Speaking",
                 error: "Error" })[chat.status] || (chat.status ? chat.status.charAt(0).toUpperCase() + chat.status.slice(1)
                                                    : chat.typedPending ? "Thinking…" : "Idle")
        color: chat.status === "" && !chat.typedPending ? ui.inkMute : chat.statusColor
        font.family: ui.font; font.pixelSize: ui.tSm; font.weight: Font.DemiBold
        Behavior on color { ColorAnimation { duration: ui.std } }
      }
      Item { width: ui.sp1; height: 1 }
      Rectangle { width: 1; height: ui.s(16); color: ui.hairline; anchors.verticalCenter: parent.verticalCenter }
      // voice switch: off = replies arrive as text only, nothing is synthesized or played (q_voice.py voice_on)
      QHeadButton {
        anchors.verticalCenter: parent.verticalCenter
        icon: chat.voiceOn ? "󰕾" : "󰖁"
        label: chat.voiceOn ? "Voice" : "Text"
        tint: chat.voiceOn ? ui.inkDim : ui.inkMute
        onClicked: chat.setVoice(!chat.voiceOn)
      }
      Rectangle { width: 1; height: ui.s(16); color: ui.hairline; anchors.verticalCenter: parent.verticalCenter }
      // model switch (Beck, 2026-11-18): shows this machine's panel model; click for the four choices, pick one.
      // q_voice.py model <name> patches the panel's gateway session (opus = the default, which may fall back)
      QHeadButton {
        id: modelBtn
        anchors.verticalCenter: parent.verticalCenter
        readonly property string name: chat.modelNames[chat.panelModel] || chat.panelModel || "Model"
        label: chat.modelBusy ? "…" : name.charAt(0).toUpperCase() + name.slice(1)
        trail: chat.modelPick ? "󰅃" : "󰅀"
        tint: chat.modelBusy ? ui.inkMute : ui.inkDim
        active: chat.modelPick
        onClicked: chat.modelPick = !chat.modelPick
      }
      Repeater {
        model: chat.modelPick ? Object.keys(chat.modelNames).filter(k => k !== chat.panelModel) : []
        QHeadButton {
          required property string modelData
          anchors.verticalCenter: parent.verticalCenter
          readonly property string name: chat.modelNames[modelData] || modelData
          label: name.charAt(0).toUpperCase() + name.slice(1)
          tint: ui.inkMute
          onClicked: chat.setModel(modelData)
        }
      }
    }
    // background agents: a small round chip each (icon, thin busy ring while it works). Hover one for what it is
    // (top right), click it for its card under the header.
    Flickable {
      id: agentDock
      visible: chat.shownAgents.length > 0
      width: parent.width
      height: chat.agentTile + ui.sp1
      contentWidth: dockFlow.implicitWidth
      clip: true
      flickableDirection: Flickable.HorizontalFlick
      boundsBehavior: Flickable.StopAtBounds
      Row {
        id: dockFlow
        y: ui.sp1 / 2
        spacing: ui.sp2
        Repeater {
          model: chat.shownAgents
          Item {
            id: tileItem
            required property var modelData
            readonly property bool open: chat.openAgent === modelData.id
            readonly property bool live: modelData.status === "running"
            readonly property color tint: chat.agentTint(modelData)
            width: chat.agentTile; height: chat.agentTile
            Rectangle {
              id: face
              anchors.fill: parent
              radius: width / 2
              color: tileItem.open ? ui.accentSoft : tileHover.hovered ? ui.fillHover : ui.fill
              border.width: tileItem.open ? 1 : 0
              border.color: ui.accentLine
              Behavior on color { ColorAnimation { duration: ui.quick } }
              Text {
                anchors.centerIn: parent
                text: chat.agentIcon(tileItem.modelData)
                color: tileItem.live || tileItem.open ? ui.accent : ui.inkDim
                font.family: ui.icons
                font.pixelSize: Math.round(chat.agentTile * 0.5)
              }
            }
            QBusyRing {                    // working: the panel's one busy ring round the chip
              anchors.fill: parent
              anchors.margins: -ui.s(2)
              stroke: Math.max(1.5, ui.s(2))
              running: tileItem.live
              color: ui.accent
              trackColor: "transparent"
              animate: chat.isOpen
            }
            Rectangle {                    // finished, queued or failed: a small still dot, bottom right
              visible: !tileItem.live
              x: parent.width - width + ui.s(1); y: parent.height - height + ui.s(1)
              width: ui.s(8); height: width; radius: width / 2
              color: tileItem.tint
            }
            HoverHandler {
              id: tileHover
              cursorShape: Qt.PointingHandCursor
              onHoveredChanged: {
                if (hovered) chat.hoverAgent = tileItem.modelData
                else if (chat.hoverAgent && chat.hoverAgent.id === tileItem.modelData.id) chat.hoverAgent = null
              }
            }
            TapHandler { onTapped: chat.openAgent = tileItem.open ? "" : tileItem.modelData.id }
          }
        }
      }
    }
  }
  property string panelModel: ""                 // short name from q_voice.py model: opus | sonnet | haiku | fable
  property bool modelPick: false
  property bool modelBusy: false
  property var modelNames: ({})                  // short name -> label, from q_voice.py model (~/.config/q-voice/models.json)
  function readModel() {
    if (modelBusy) return
    if (modelRead.running) { modelRead.again = true; return }
    modelRead.command = chat.wsEnv().concat([chat.python, chat.client, "model"])
    modelRead.running = true
  }
  function setModel(name) {
    modelPick = false
    if (modelBusy) return
    modelBusy = true
    modelWrite.command = chat.wsEnv().concat([chat.python, chat.client, "model", name])
    modelWrite.running = true
  }
  Process {
    id: modelRead
    property bool again: false
    running: true
    command: [chat.python, chat.client, "model"]
    stdout: StdioCollector { onStreamFinished: { try { const r = JSON.parse(text); if (r.names) chat.modelNames = r.names; chat.panelModel = r.model || "" } catch (e) {} } }
    onExited: if (again) { again = false; Qt.callLater(chat.readModel) }
  }
  Process {
    id: modelWrite
    stdout: StdioCollector {
      onStreamFinished: {
        chat.modelBusy = false
        let r = {}
        try { r = JSON.parse(text) } catch (e) { r = { ok: false, message: "model switch failed" } }
        if (r.ok) chat.panelModel = r.model || chat.panelModel
        else messages.append({ role: "error", text: r.message || "model switch failed", speaker: "", pending: false,
                               hl: -1, spoken: -1, imgs: "" })
      }
    }
  }
  property bool voiceOn: true
  readonly property string voiceFile: root.home + "/.config/q-voice/voice"
  function setVoice(on) {
    voiceOn = on
    voiceWrite.command = ["bash", "-c", "mkdir -p \"$(dirname \"$1\")\" && echo \"$2\" > \"$1\"", "_", voiceFile, on ? "on" : "off"]
    voiceWrite.running = true
  }
  Process { id: voiceWrite }
  Process {
    running: true
    command: ["cat", chat.voiceFile]
    stdout: StdioCollector { onStreamFinished: chat.voiceOn = text.trim().toLowerCase() !== "off" }
  }
  // plan usage readout, top right corner (Beck, 2026-12-02): q_usage.py reads the Claude plan's usage (the
  // endpoint Claude Code's /usage uses), cached 60 s on disk; refreshed every 60 s while the panel is open.
  // Hover swaps the percentages for reset times. Dim when the reading is stale (last good one, under 15 min old).
  property var usage: null
  function usagePct(w) { return w ? ("   " + w.pct + "%").slice(-4) : "  --" }
  function usageWhen(w) {
    if (!w || !w.reset) return "n/a"
    let d = new Date(w.reset)
    return isNaN(d.getTime()) ? "?" : Qt.formatDateTime(d, "ddd HH:mm")
  }
  Process {
    id: usageRead
    command: [chat.python, root.home + "/.config/scripts/q_usage.py"]
    stdout: StdioCollector { onStreamFinished: { try { chat.usage = JSON.parse(text) } catch (e) {} } }
  }
  Timer { interval: 60000; repeat: true; running: chat.isOpen; triggeredOnStart: true
    onTriggered: if (!usageRead.running) usageRead.running = true }
  // top right: plan usage on the first line, the agents' count (or the hovered agent) under it
  Column {
    id: headRight
    z: 5
    anchors.right: parent.right; anchors.rightMargin: chat.pad
    y: headCol.y + ui.s(5)
    spacing: ui.sp1
    opacity: chat.modelPick ? 0 : 1                 // the model choices may run under it
    Behavior on opacity { NumberAnimation { duration: ui.quick } }
    Text {
      id: usageLbl
      anchors.right: parent.right
      readonly property var u: chat.usage
      readonly property var sc: u && u.scoped && u.scoped.length ? u.scoped[0] : null
      readonly property bool high: !!(u && u.ok && ((u.h5 && u.h5.pct >= 90) || (u.week && u.week.pct >= 90)))
      text: !u ? "Usage …"
          : !u.ok ? "Usage ?" + (usageHover.containsMouse ? "  " + u.err : "")
          : usageHover.containsMouse
            ? "Resets  5h " + chat.usageWhen(u.h5) + "  ·  Week " + chat.usageWhen(u.week)
            : "5h " + chat.usagePct(u.h5).trim() + "  ·  Week " + chat.usagePct(u.week).trim()
              + (sc ? "  ·  " + sc.name + " " + chat.usagePct(sc).trim() : "")
      color: high ? ui.attention : u && u.ok && !u.stale ? ui.inkDim : ui.inkMute
      font.family: ui.font; font.pixelSize: ui.tXs
      font.features: { "tnum": 1 }
      MouseArea { id: usageHover; anchors.fill: parent; hoverEnabled: true }
    }
    Row {
      id: dockHead
      visible: chat.shownAgents.length > 0
      anchors.right: parent.right
      spacing: ui.sp1 + ui.s(2)
      Text {
        anchors.verticalCenter: parent.verticalCenter
        text: String.fromCodePoint(0xf0328)
        color: chat.agentsRunning ? ui.accent : ui.inkMute
        font.family: ui.icons; font.pixelSize: ui.tSm
      }
      Text {
        anchors.verticalCenter: parent.verticalCenter
        width: Math.min(implicitWidth, chat.width * 0.42)
        elide: Text.ElideLeft
        text: chat.hoverAgent ? chat.hoverAgent.label + " · " + chat.agentWhen(chat.hoverAgent)
            : [chat.agentsRunning ? chat.agentsRunning + (chat.agentsRunning === 1 ? " agent running" : " agents running") : "",
               chat.agentsQueued ? chat.agentsQueued + " queued" : "",
               (chat.shownAgents.length - chat.agentsRunning - chat.agentsQueued - chat.agentsFailed) ? (chat.shownAgents.length - chat.agentsRunning - chat.agentsQueued - chat.agentsFailed) + " done" : "",
               chat.agentsFailed ? chat.agentsFailed + " failed" : ""].filter(x => x).join(" · ")
        color: chat.hoverAgent ? ui.ink : ui.inkDim
        font.family: ui.font; font.pixelSize: ui.tXs
        font.features: { "tnum": 1 }
      }
    }
  }
  readonly property real agentTile: ui.s(28)
  property var hoverAgent: null

  // workspace tabs (Beck, 2026-12-03): click to switch, double-click to rename, + for a new one, x twice to delete.
  // Keys in the input: Ctrl+PgUp / Ctrl+PgDn previous / next, Alt+1..9 by position, Ctrl+T new.
  // Look (2026-12-19): plain text tabs on a hairline; the active one gets a soft raised fill, a 2 px accent underline
  // and its x; unread is a small dot after the name.
  Rectangle {                                   // the strip's hairline, full width
    x: chat.pad
    y: wsStrip.y + wsStrip.height - 1
    width: parent.width - 2 * chat.pad
    height: 1
    color: ui.hairline
  }
  Flickable {
    id: wsStrip
    x: chat.pad
    y: chat.pad + chat.headH + ui.sp3
    width: parent.width - 2 * chat.pad
    height: wsRow.height
    contentWidth: wsRow.width
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    Row {
      id: wsRow
      spacing: ui.sp1
      Repeater {
        model: chat.wsList
        Item {
          id: wsTab
          required property var modelData
          required property int index
          readonly property bool here: modelData.id === chat.wsCurrent
          readonly property bool editing: chat.wsEditing === modelData.id
          readonly property bool armed: chat.wsArmed === modelData.id
          readonly property bool unread: !!chat.wsUnread[modelData.id] && !here
          height: ui.s(34)
          width: (editing ? Math.max(ui.s(110), wsRename.contentWidth + ui.sp3 * 2)
                          : wsLbl.implicitWidth + ui.sp3 * 2 + (unreadDot.visible ? unreadDot.width + ui.sp2 : 0))
                 + (xBtn.visible ? xBtn.width + ui.sp2 : 0)
          Rectangle {                              // soft fill, rounded at the top only
            anchors.fill: parent
            anchors.bottomMargin: 1
            topLeftRadius: ui.rSm; topRightRadius: ui.rSm
            color: wsTab.here || wsTab.editing ? ui.fill : wsHover.containsMouse || xHover.containsMouse ? ui.alpha(ui.ink, 0.04) : "transparent"
            Behavior on color { ColorAnimation { duration: ui.quick } }
          }
          Rectangle {                              // the active underline, on the strip's hairline
            anchors.bottom: parent.bottom
            width: parent.width; height: Math.max(2, ui.s(2))
            radius: height / 2
            color: wsTab.armed ? ui.error : ui.accent
            opacity: wsTab.here || wsTab.editing ? 1 : 0
            Behavior on opacity { NumberAnimation { duration: ui.std } }
          }
          Row {
            id: wsLbl
            visible: !wsTab.editing
            x: ui.sp3; anchors.verticalCenter: parent.verticalCenter
            spacing: ui.sp1 + ui.s(2)
            Text {
              visible: wsTab.index < 9
              text: wsTab.index + 1
              color: ui.inkMute
              font.family: ui.font; font.pixelSize: ui.tSm
              font.features: { "tnum": 1 }
            }
            Text {
              text: wsTab.modelData.name || wsTab.modelData.id
              color: wsTab.here ? ui.ink : wsHover.containsMouse ? ui.ink : ui.inkDim
              font.family: ui.font; font.pixelSize: ui.tSm
              font.weight: wsTab.here ? Font.DemiBold : Font.Normal
              Behavior on color { ColorAnimation { duration: ui.quick } }
            }
          }
          Rectangle {                              // unread: a reply came in while this tab was hidden
            id: unreadDot
            visible: wsTab.unread && !wsTab.editing
            x: wsLbl.x + wsLbl.implicitWidth + ui.sp2
            anchors.verticalCenter: parent.verticalCenter
            width: ui.s(6); height: width; radius: width / 2
            color: ui.attention
          }
          TextInput {
            id: wsRename
            visible: wsTab.editing
            x: ui.sp3; anchors.verticalCenter: parent.verticalCenter
            width: parent.width - ui.sp3 * 2
            color: ui.ink; selectionColor: chat.crimsonHi
            font.family: ui.font; font.pixelSize: ui.tSm
            maximumLength: 40
            onVisibleChanged: if (visible) { text = wsTab.modelData.name || ""; selectAll(); forceActiveFocus() }
            Keys.onReturnPressed: chat.renameWs(wsTab.modelData.id, text)
            Keys.onEnterPressed: chat.renameWs(wsTab.modelData.id, text)
            Keys.onEscapePressed: { chat.wsEditing = ""; input.forceActiveFocus() }
            onActiveFocusChanged: if (!activeFocus && wsTab.editing) chat.wsEditing = ""
          }
          MouseArea {
            id: wsHover
            anchors.fill: parent
            anchors.rightMargin: xBtn.visible ? xBtn.width + ui.sp2 : 0
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            enabled: !wsTab.editing
            onClicked: chat.switchWs(wsTab.modelData.id)
            onDoubleClicked: chat.wsEditing = wsTab.modelData.id
          }
          Text {
            id: xBtn
            visible: wsTab.modelData.id !== "main" && !wsTab.editing && (wsTab.here || wsHover.containsMouse || xHover.containsMouse || wsTab.armed)
            anchors.right: parent.right; anchors.rightMargin: ui.sp3
            anchors.verticalCenter: parent.verticalCenter
            text: wsTab.armed ? "Delete?" : "×"
            color: xHover.containsMouse || wsTab.armed ? ui.error : ui.inkMute
            font.family: ui.font; font.pixelSize: wsTab.armed ? ui.tXs : ui.tMd
            font.weight: wsTab.armed ? Font.DemiBold : Font.Normal
            MouseArea { id: xHover; anchors.fill: parent; anchors.margins: -ui.s(4); hoverEnabled: true
              cursorShape: Qt.PointingHandCursor; onClicked: chat.deleteWs(wsTab.modelData.id) }
          }
        }
      }
      Item {                                       // + : name a new workspace
        height: ui.s(34)
        width: chat.wsEditing === "+" ? Math.max(ui.s(130), wsNew.contentWidth + ui.sp3 * 2) : height
        Rectangle {
          anchors.fill: parent
          anchors.margins: chat.wsEditing === "+" ? 0 : ui.s(4)
          anchors.bottomMargin: chat.wsEditing === "+" ? 1 : ui.s(4)
          radius: chat.wsEditing === "+" ? 0 : ui.rSm
          topLeftRadius: ui.rSm; topRightRadius: ui.rSm
          color: chat.wsEditing === "+" ? ui.fill : plusHover.containsMouse ? ui.fillHover : "transparent"
          Behavior on color { ColorAnimation { duration: ui.quick } }
        }
        Rectangle {
          visible: chat.wsEditing === "+"
          anchors.bottom: parent.bottom
          width: parent.width; height: Math.max(2, ui.s(2)); radius: height / 2
          color: ui.accent
        }
        Text {
          visible: chat.wsEditing !== "+"
          anchors.centerIn: parent
          text: "+"; color: plusHover.containsMouse ? ui.ink : ui.inkMute
          font.family: ui.font; font.pixelSize: ui.tLg; font.weight: Font.Light
        }
        TextInput {
          id: wsNew
          visible: chat.wsEditing === "+"
          x: ui.sp3; anchors.verticalCenter: parent.verticalCenter
          width: parent.width - ui.sp3 * 2
          color: ui.ink; selectionColor: chat.crimsonHi
          font.family: ui.font; font.pixelSize: ui.tSm
          maximumLength: 40
          Text { visible: !parent.text; text: "Name"; color: ui.inkMute; font: parent.font }
          onVisibleChanged: if (visible) { text = ""; forceActiveFocus() }
          Keys.onReturnPressed: chat.newWs(text)
          Keys.onEnterPressed: chat.newWs(text)
          Keys.onEscapePressed: { chat.wsEditing = ""; input.forceActiveFocus() }
          onActiveFocusChanged: if (!activeFocus && chat.wsEditing === "+") chat.wsEditing = ""
        }
        MouseArea { id: plusHover; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
          enabled: chat.wsEditing !== "+"; onClicked: chat.wsEditing = "+" }
      }
    }
  }

  Item {                                        // invisible spacer: where the header ends and the log begins
    id: divider
    y: wsStrip.y + wsStrip.height + ui.s(8)
    width: parent.width; height: 1
  }

  // where the log ends: above the attachments, else the input; it starts under the open agent's card, if any
  readonly property real dockTop: attachRow.visible ? attachRow.y : inputBar.y
  readonly property real logBottom: dockTop - ui.s(12)

  // conversation
  readonly property real qGutter: ui.s(26)           // Q's replies: the accent "Q" sits in this gutter, text beside it
  ListView {
    id: log
    x: chat.pad
    y: tray.visible ? tray.y + tray.height + ui.sp3 : divider.y + ui.sp2
    width: parent.width - 2 * chat.pad
    height: chat.logBottom - y
    clip: true
    spacing: ui.sp4
    model: messages
    boundsBehavior: Flickable.StopAtBounds
    onMovementEnded: chat.follow = atYEnd
    onContentHeightChanged: if (chat.follow) Qt.callLater(positionViewAtEnd)   // bubbles size in after the jump; streaming replies grow
    onHeightChanged: if (chat.follow) Qt.callLater(positionViewAtEnd)          // the agents tray or attachments grew under it

    delegate: Item {
      id: row
      required property string role
      required property string text
      required property string speaker
      required property bool pending
      required property int hl
      required property int spoken      // chars of text in the spoken heading (q_voice.py spoken_cut); -1 = all of it
      // Always RichText (escaped): switching textFormat back to PlainText after reading made the TextEdit show its own
      // generated HTML. The word being read aloud (hl) gets <i> in gold.
      // Spoken heading (Beck, 2026-11-10): the one or two sentences the voice reads (SpeakGate's rule, sent by
      // q_voice.py as an offset into text, the same with voice off) stand first in normal text; the rest of the
      // reply sits underneath in the muted secondary tone. cut = that offset in `shown`.
      readonly property int cut: {
        if (row.role !== "q" || row.spoken <= 0 || row.spoken >= row.text.length) return -1
        let c = chat.shownOf(row.text.slice(0, row.spoken)).replace(/\s+$/, "").length
        return c > 0 && c < row.shown.length ? c : -1
      }
      // Equations (chat.eqParts) show as typeset pictures on their own line ($$, \[) or in the line ($, \(); they
      // aren't spoken, so they don't count as words for hl.
      function richText() {
        let out = "", n = -1, off = 0, dim = false, eatNl = false
        let esc = s => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
        for (let eq of chat.eqParts(row.shown)) {
          if (eq.tex !== undefined) {
            if (row.cut >= 0 && !dim && off >= row.cut) { dim = true; out += "<span style=\"color:" + chat.inkDim + "\">" }
            off += eq.text.length
            let img = chat.eqHtml(eq, body.width)
            if (!img) { out += esc(eq.text); continue }
            if (eq.display) {                // its own indented block, which takes the place of the line breaks around it
              out = out.replace(/<br>$/, "") + "<p style=\"margin: 0 0 0 " + ui.s(18) + "px\">" + img + "</p>"
              eatNl = true
            } else out += img
            continue
          }
          for (let part of eq.text.split(/(\s+)/)) {
            if (part === "") continue
            if (eatNl) {                     // the block already ends the line after a display equation
              eatNl = false
              if (/^\s*\n/.test(part)) {
                let rest = part.replace(/^[^\n]*\n/, "")
                off += part.length - rest.length
                part = rest
                if (part === "") continue
              }
            }
            if (row.cut >= 0 && !dim && off >= row.cut && !/^\s+$/.test(part)) {
              dim = true
              out += "<span style=\"color:" + chat.inkDim + "\">"
            }
            off += part.length
            if (/^\s+$/.test(part)) { out += part.replace(/\n/g, "<br>"); continue }
            n++
            let e = Md.mathScripts(esc(part), h => h)   // v_e, x^2 as sub/superscripts, same as the markdown path
            out += n === row.hl ? "<i><span style=\"color:" + chat.gold + "\">" + e + "</span></i>" : e
          }
        }
        if (dim) out += "</span>"
        return out + (row.pending ? " ▍" : "")
      }
      required property string imgs
      readonly property bool mine: role === "user"
      readonly property bool blip: role === "blip"        // progress blip: Q's bubble, greyed out
      // Q's replies carry files as "MEDIA:<path>" lines: images show inline under the text, other files as
      // chips; the lines themselves are hidden (and never spoken, see q_voice.py _MD)
      readonly property var media: mine ? [] : (text.match(/^[ \t]*MEDIA:\S.*$/gm) || []).map(l => l.trim().slice(6).trim())
      readonly property string head: mine ? "" : chat.splitHead(text)[0]
      readonly property string shown: mine ? text : chat.shownOf(text).replace(/\s+$/, "")
      readonly property var pics: (imgs ? imgs.split("\n") : []).concat(media.filter(p => chat.isImage(p)))
      // Q's replies render as markdown, except while a word is being read aloud (the gold hl needs the plain path)
      readonly property bool md: row.role === "q" && row.hl < 0
      readonly property int mdCut: (row.md && row.cut >= 0) ? Md.safeCut(row.shown, Math.min(row.cut, row.shown.length)) : -1
      readonly property string mdMain: row.md ? (row.mdCut >= 0 ? row.shown.slice(0, row.mdCut) : row.shown) : ""
      readonly property string mdDim: row.mdCut >= 0 ? row.shown.slice(row.mdCut) : ""
      readonly property var mainR: row.md ? Md.render(row.mdMain, { c: chat.mdColors, px: ui.s(15), pending: row.pending && row.mdDim.trim() === "" })
                                          : ({ blocks: [], plain: "", wide: false })
      readonly property var dimR: row.mdDim.trim() !== "" ? Md.render(row.mdDim, { c: chat.mdColors, px: ui.s(15), pending: row.pending })
                                                         : ({ blocks: [], plain: "", wide: false })
      readonly property var files: media.filter(p => !chat.isImage(p))
      readonly property real maxW: (log.width - chat.gutter) * (mine ? 0.8 : 0.94)
      width: log.width - chat.gutter
      height: (who.visible ? who.height : 0) + (picRow.visible ? picRow.height + ui.s(6) : 0)
              + (bubble.visible ? bubble.height : 0) + (fileRow.visible ? fileRow.height + ui.s(6) : 0)

      // your pictures sit above your text; Q's below its text. Click any picture to enlarge it.
      Flow {
        id: picRow
        visible: row.pics.length > 0
        y: row.mine ? (who.visible ? who.height : 0) : (bubble.visible ? bubble.y + bubble.height + ui.s(6) : 0)
        x: row.mine ? 0 : chat.qGutter
        anchors.right: row.mine ? parent.right : undefined
        width: row.maxW - (row.mine ? 0 : chat.qGutter)
        layoutDirection: row.mine ? Qt.RightToLeft : Qt.LeftToRight
        spacing: ui.s(6)
        Repeater {
          model: row.pics
          ClippingRectangle {                      // rounded frame that clips the picture to its corners
            id: pic
            required property string modelData
            height: row.mine ? ui.s(120) : ui.s(180)
            width: Math.max(height * 0.5, Math.min(picImg.implicitWidth * (height - 2) / Math.max(1, picImg.implicitHeight) + 2, row.maxW))
            radius: ui.rMd
            color: ui.well
            border.width: 1
            border.color: picHover.containsMouse ? ui.accentLine : ui.hairline
            Image {
              id: picImg
              anchors.fill: parent
              source: "file://" + pic.modelData
              fillMode: Image.PreserveAspectCrop
              asynchronous: true
              sourceSize.height: pic.height * 2
            }
            Rectangle {                            // enlarge hint
              visible: !row.mine
              anchors.right: parent.right; anchors.bottom: parent.bottom; anchors.margins: ui.s(8)
              width: ui.s(26); height: width; radius: ui.rSm
              color: Qt.rgba(0, 0, 0, 0.5)
              Text { anchors.centerIn: parent; text: "󰁌"; color: ui.ink; font.pixelSize: ui.tSm; font.family: ui.icons }
            }
            MouseArea { id: picHover; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                        onClicked: chat.preview = pic.modelData }
          }
        }
      }
      Flow {                       // non-image files from Q: chips that open in their default app
        id: fileRow
        visible: row.files.length > 0
        y: (picRow.visible ? picRow.y + picRow.height : bubble.y + bubble.height) + ui.s(6)
        x: row.mine ? 0 : chat.qGutter
        width: row.maxW - (row.mine ? 0 : chat.qGutter)
        spacing: ui.s(6)
        Repeater {
          model: row.files
          Rectangle {
            required property string modelData
            width: fchip.implicitWidth + ui.sp3 * 2; height: ui.s(30)
            radius: ui.rSm
            color: fhover.containsMouse ? ui.fillHover : ui.fill
            Behavior on color { ColorAnimation { duration: ui.quick } }
            Row {
              id: fchip
              anchors.centerIn: parent
              spacing: ui.sp2
              Text { anchors.verticalCenter: parent.verticalCenter; text: /\.pdf$/i.test(parent.parent.modelData) ? "󰈦" : "󰈔"
                     color: ui.accent; font.family: ui.icons; font.pixelSize: ui.icon }
              Text { anchors.verticalCenter: parent.verticalCenter; text: parent.parent.modelData.replace(/^.*\//, "")
                     color: ui.ink; font.family: ui.font; font.pixelSize: ui.tSm }
            }
            MouseArea { id: fhover; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                        onClicked: Quickshell.execDetached(["xdg-open", parent.modelData]) }
          }
        }
      }

      Text {
        id: who
        visible: row.mine && row.speaker !== "" && row.speaker.toLowerCase() !== chat.owner
        anchors.right: parent.right
        text: row.speaker.charAt(0).toUpperCase() + row.speaker.slice(1)
        color: ui.inkMute
        font.pixelSize: ui.tXs
        font.family: ui.font
        bottomPadding: ui.sp1
      }
      TextMetrics { id: tm; font: body.font; text: row.shown + (row.pending ? " ▍" : "") }
      HoverHandler { id: rowHover }
      Rectangle {                  // your messages: pencil on hover, sends the text back to the box for editing
        visible: row.mine && row.text !== "" && (rowHover.hovered || editHover.containsMouse)
        anchors.right: bubble.left; anchors.rightMargin: ui.s(6)
        anchors.verticalCenter: bubble.verticalCenter
        width: ui.s(26); height: width; radius: ui.rSm
        color: editHover.containsMouse ? ui.fillHover : "transparent"
        Text { anchors.centerIn: parent; text: "󰏫"; color: editHover.containsMouse ? ui.accent : ui.inkMute; font.pixelSize: ui.tSm; font.family: ui.icons }
        MouseArea { id: editHover; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                    onClicked: chat.editMessage(row.text) }
      }
      // Q: no bubble, an accent "Q" in the left gutter and the text beside it; you: a filled bubble in the wallpaper's
      // second tone; errors: a red "!" and red text; the agents' progress box: a soft card in the muted tone
      Rectangle {
        id: bubble
        visible: row.shown !== ""
        readonly property real glyphX: row.blip ? ui.sp3 : 0
        readonly property real padL: row.mine ? ui.s(14) : glyphX + chat.qGutter
        readonly property real padR: row.mine ? ui.s(14) : row.blip ? ui.sp3 : 0
        readonly property real padV: row.mine || row.blip ? ui.s(9) : ui.s(1)
        y: (who.visible ? who.height : 0) + (row.mine && picRow.visible ? picRow.height + ui.s(6) : 0)
        anchors.right: row.mine ? parent.right : undefined
        anchors.left: row.mine ? undefined : parent.left
        readonly property real headH: row.head !== "" ? headText.implicitHeight + ui.s(4) : 0
        width: (row.md && (row.mainR.wide || row.dimR.wide)) ? row.maxW : Math.min(Math.max(tm.advanceWidth, row.head !== "" ? htm.advanceWidth : 0) + padL + padR + ui.s(2), row.maxW)
        height: (row.md ? mdCol.implicitHeight : body.implicitHeight) + 2 * padV + headH
        radius: ui.rMd
        color: row.mine ? ui.bubble : row.blip ? ui.fill : "transparent"
        opacity: row.mine && row.pending ? 0.75 : 1
        border.width: 0
        Text {                     // the gutter glyph, on the first line
          visible: !row.mine
          x: bubble.glyphX
          y: bubble.padV + bubble.headH
          text: row.role === "error" ? "!" : row.blip ? "󰚩" : "Q"
          color: row.role === "error" ? ui.error : row.blip ? ui.inkMute : ui.accent
          font.family: row.blip ? ui.icons : ui.font
          font.pixelSize: ui.tMd
          font.weight: Font.Bold
        }
        TextMetrics { id: htm; font: headText.font; text: headText.text }
        Text {                     // agent header: which agent this reply is about
          id: headText
          visible: row.head !== ""
          x: bubble.padL
          y: bubble.padV
          width: parent.width - bubble.padL - bubble.padR
          text: row.head
          textFormat: Text.PlainText
          elide: Text.ElideRight
          color: row.blip ? ui.inkMute : ui.accent
          font.pixelSize: ui.tXs
          font.family: ui.font
          font.weight: Font.DemiBold
        }
        Column {
          id: mdCol
          visible: row.md
          x: bubble.padL
          y: bubble.padV + bubble.headH
          width: parent.width - bubble.padL - bubble.padR
          spacing: row.dimR.blocks.length > 0 ? ui.sp2 + ui.s(2) : ui.sp1   // the gap under the spoken heading
          QMdView {
            visible: row.mainR.blocks.length > 0 || (row.pending && row.mdDim.trim() === "")
            width: parent.width
            blocks: row.mainR.blocks
            pending: row.pending && row.mdDim.trim() === ""
            textColor: chat.ink
            fontPx: ui.tMd
            fontFamily: ui.font
            cardColor: ui.well
            cardBorder: ui.hairline
            cardHead: ui.alpha(ui.ink, 0.06)
          }
          QMdView {
            visible: row.dimR.blocks.length > 0
            width: parent.width
            blocks: row.dimR.blocks
            pending: row.pending
            textColor: chat.inkDim
            fontPx: ui.tMd
            fontFamily: ui.font
            cardColor: ui.well
            cardBorder: ui.hairline
            cardHead: ui.alpha(ui.ink, 0.06)
          }
        }
        TextEdit {
          id: body
          visible: !row.md
          x: bubble.padL
          y: bubble.padV + bubble.headH
          width: parent.width - bubble.padL - bubble.padR
          text: row.md ? "" : row.richText()
          readOnly: true
          selectByMouse: true
          wrapMode: TextEdit.Wrap
          textFormat: TextEdit.RichText
          color: row.role === "error" ? ui.error : row.mine ? "#ffffff" : row.blip ? ui.inkDim : ui.ink
          selectionColor: row.mine ? Qt.rgba(1, 1, 1, 0.28) : chat.crimsonHi
          selectedTextColor: "#ffffff"
          font.pixelSize: ui.tMd
          font.family: ui.font
        }
      }
    }

    // the one progress box (makeBlip): always under the newest message, the same delegate as a Q reply
    footer: Column {
      width: log.width
      topPadding: blipModel.count ? log.spacing : 0
      Repeater { model: blipModel; delegate: log.delegate }
    }

    Row {
      anchors.centerIn: parent
      visible: messages.count === 0 && blipModel.count === 0
      spacing: ui.sp1
      Text { text: "Type below, or press"; color: ui.inkMute; font.pixelSize: ui.tSm; font.family: ui.font; anchors.verticalCenter: parent.verticalCenter }
      Text { text: "󰍬"; color: ui.inkMute; font.pixelSize: ui.tSm; font.family: ui.icons; anchors.verticalCenter: parent.verticalCenter }
      Text { text: "(or SUPER+T) to talk."; color: ui.inkMute; font.pixelSize: ui.tSm; font.family: ui.font; anchors.verticalCenter: parent.verticalCenter }
    }
  }

  // log scrollbar: drag the handle or click the track to jump; hidden when everything fits
  Item {
    id: scrollTrack
    visible: log.contentHeight > log.height + 1
    x: log.x + log.width - width
    y: log.y
    width: ui.s(4)
    height: log.height
    Rectangle { anchors.fill: parent; radius: width / 2; color: Qt.rgba(1, 1, 1, 0.04) }
    Rectangle {
      id: handle
      width: parent.width
      radius: width / 2
      height: Math.max(ui.s(28), log.visibleArea.heightRatio * scrollTrack.height)
      y: Math.min(scrollTrack.height - height, Math.max(0, log.visibleArea.yPosition * scrollTrack.height))
      color: dragArea.pressed || dragArea.containsMouse ? ui.alpha(ui.ink, 0.40) : ui.alpha(ui.ink, 0.18)
      Behavior on color { ColorAnimation { duration: ui.quick } }
    }
    MouseArea {
      id: dragArea
      anchors.fill: parent
      anchors.leftMargin: -ui.s(6)                     // easier to grab
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      property real grab: 0
      function scrollTo(my) {
        let span = scrollTrack.height - handle.height
        let f = span > 0 ? Math.min(1, Math.max(0, (my - grab) / span)) : 0
        log.contentY = log.originY + f * Math.max(0, log.contentHeight - log.height)
        chat.follow = f >= 0.999
      }
      onPressed: mouse => {
        let onHandle = mouse.y >= handle.y && mouse.y <= handle.y + handle.height
        grab = onHandle ? mouse.y - handle.y : handle.height / 2
        scrollTo(mouse.y)
      }
      onPositionChanged: mouse => { if (pressed) scrollTo(mouse.y) }
    }
  }

  // jump back to the latest message when scrolled up
  Rectangle {
    visible: scrollTrack.visible && !log.atYEnd
    width: ui.s(32); height: width; radius: width / 2
    x: log.x + log.width - chat.gutter - width - qm.spacingSmall
    y: log.y + log.height - height - qm.spacingSmall
    color: jumpHover.containsMouse ? Qt.rgba(0.16, 0.16, 0.21, 0.96) : Qt.rgba(0.11, 0.11, 0.15, 0.92)
    border.width: 1
    border.color: ui.hairline
    Text { anchors.centerIn: parent; text: "󰁅"; color: jumpHover.containsMouse ? ui.ink : ui.inkDim; font.pixelSize: ui.icon; font.family: ui.icons }
    MouseArea { id: jumpHover; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: chat.scrollDown(true) }
  }

  // the agent picked in the header: its card (task, live progress, result, cancel) sits under the header and
  // pushes the conversation down. Click its title line or its icon again to close it.
  readonly property var openAgentData: shownAgents.find(a => a.id === openAgent) || null
  Column {
    id: tray
    visible: chat.openAgentData !== null
    x: chat.pad
    width: parent.width - chat.pad * 2
    y: divider.y + ui.s(6)
    spacing: ui.s(8)

    Flickable {
      width: parent.width
      height: Math.min(agentList.implicitHeight, chat.height * 0.3)
      contentHeight: agentList.implicitHeight
      clip: true
      boundsBehavior: Flickable.StopAtBounds
      Column {
        id: agentList
        width: parent.width
        spacing: ui.s(6)
        Repeater {
          model: chat.openAgentData ? [chat.openAgentData] : []
          Rectangle {
            id: arow
            required property var modelData
            readonly property bool open: true
            readonly property bool live: modelData.status === "running"
            readonly property color tint: chat.agentTint(modelData)
            readonly property int run: modelData.run || 1
            readonly property var earlier: modelData.runs || []
            width: agentList.width
            height: arowCol.implicitHeight + ui.sp3 * 2
            radius: ui.rMd
            color: ui.fill
            border.width: 1
            border.color: ui.hairline
            Column {
              id: arowCol
              x: ui.sp4; y: ui.sp3
              width: parent.width - ui.sp4 * 2
              spacing: ui.sp2
              Item {
                width: parent.width
                height: ui.s(22)
                Text {
                  id: aicon
                  width: ui.s(18)
                  anchors.verticalCenter: parent.verticalCenter
                  visible: !arow.live
                  text: arow.modelData.status === "queued" ? "󰔟" : arow.modelData.status === "done" ? "󰄬" : "󰅖"
                  color: arow.tint
                  font.pixelSize: ui.icon
                  font.family: ui.icons
                }
                QBusyRing {                // running: the panel's one busy ring, dimmed when it hasn't done anything for a minute
                  x: (aicon.width - width) / 2
                  anchors.verticalCenter: parent.verticalCenter
                  width: ui.s(14); height: width
                  stroke: Math.max(1.5, ui.s(2))
                  running: arow.live
                  opacity: chat.now - (arow.modelData.lastEventAt || chat.now) < 60000 ? 1 : 0.45
                  color: ui.accent
                  animate: chat.isOpen
                }
                Text {
                  id: alabel
                  x: aicon.width + qm.spacingSmall
                  anchors.verticalCenter: parent.verticalCenter
                  width: Math.min(implicitWidth, parent.width - x - awhen.width - (akill.visible ? akill.width + qm.spacingSmall : 0) - abadges.width - qm.spacingNormal * 2)
                  elide: Text.ElideRight
                  text: arow.modelData.label
                  color: ui.ink
                  font.pixelSize: ui.tSm
                  font.weight: Font.DemiBold
                  font.family: ui.font
                }
                Row {                      // resumed agents: which run this is, and follow-ups waiting behind it
                  id: abadges
                  x: alabel.x + alabel.width + qm.spacingSmall
                  anchors.verticalCenter: parent.verticalCenter
                  spacing: ui.s(4)
                  Repeater {
                    model: [arow.run > 1 ? "↻ run " + arow.run : "",
                            arow.modelData.pending ? "+" + arow.modelData.pending + " queued" : ""].filter(x => x)
                    Rectangle {
                      required property string modelData
                      width: abadge.implicitWidth + ui.sp2 * 2
                      height: abadge.implicitHeight + ui.s(4)
                      radius: ui.rSm
                      color: ui.fillHover
                      Text {
                        id: abadge
                        anchors.centerIn: parent
                        text: parent.modelData
                        color: parent.modelData.startsWith("+") ? ui.attention : ui.inkDim
                        font.pixelSize: ui.tXs
                        font.family: ui.font
                      }
                    }
                  }
                }
                MouseArea {                // title line toggles the details; the text below stays selectable
                  anchors.fill: parent
                  cursorShape: Qt.PointingHandCursor
                  onClicked: chat.openAgent = ""
                }
                Rectangle {               // cancel: click once to arm (turns red), again to cancel
                  id: akill
                  readonly property bool live: chat.agentActive(arow.modelData) && !chat.cancelling[arow.modelData.id]
                  readonly property bool armed: chat.armedCancel === arow.modelData.id
                  visible: live
                  anchors.right: parent.right
                  anchors.verticalCenter: parent.verticalCenter
                  width: armed ? akillText.implicitWidth + ui.sp3 * 2 : ui.s(24)
                  height: ui.s(24)
                  radius: ui.rSm
                  color: armed ? ui.error : killHover.containsMouse ? ui.errorFill : "transparent"
                  Behavior on color { ColorAnimation { duration: ui.quick } }
                  Text {
                    id: akillText
                    anchors.centerIn: parent
                    text: akill.armed ? "Cancel?" : "󰅖"
                    color: akill.armed ? ui.accentInk : killHover.containsMouse ? ui.error : ui.inkMute
                    font.pixelSize: akill.armed ? ui.tXs : ui.icon
                    font.weight: akill.armed ? Font.DemiBold : Font.Normal
                    font.family: akill.armed ? ui.font : ui.icons
                  }
                  MouseArea {
                    id: killHover
                    anchors.fill: parent; hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: chat.cancelAgent(arow.modelData)
                  }
                }
                Text {
                  id: awhen
                  anchors.right: akill.visible ? akill.left : parent.right
                  anchors.rightMargin: akill.visible ? qm.spacingSmall : 0
                  anchors.verticalCenter: parent.verticalCenter
                  readonly property string err: chat.agentActive(arow.modelData) ? (chat.cancelErr[arow.modelData.id] || "") : ""
                  text: err ? "cancel failed: " + err
                        : chat.cancelling[arow.modelData.id] && chat.agentActive(arow.modelData) ? "cancelling…"
                        : chat.agentWhen(arow.modelData)
                  color: err ? ui.error : ui.inkMute
                  elide: Text.ElideRight
                  width: Math.min(implicitWidth, ui.s(260))
                  font.pixelSize: ui.tXs
                  font.family: ui.font
                  font.features: { "tnum": 1 }
                }
              }
              Column {                     // live progress: the latest note and the step count (the ring above shows it works)
                visible: arow.live
                x: aicon.width + qm.spacingSmall
                width: parent.width - x
                spacing: ui.s(4)
                Item {
                  width: parent.width
                  height: asteps.implicitHeight
                  Text {
                    visible: !arow.open
                    anchors.left: parent.left
                    anchors.right: asteps.left; anchors.rightMargin: qm.spacingNormal
                    elide: Text.ElideRight
                    text: chat.agentLatest(arow.modelData)
                    color: ui.inkDim
                    font.pixelSize: ui.tXs
                    font.family: ui.font
                  }
                  Text {
                    id: asteps
                    anchors.right: parent.right
                    width: Math.min(implicitWidth, parent.width * 0.6)
                    elide: Text.ElideLeft
                    text: (arow.modelData.tools || 0) + " steps"
                          + (arow.modelData.lastTool ? " · " + arow.modelData.lastTool : "")
                          + (arow.modelData.lastEventAt ? " · " + chat.fmtDur(chat.now - arow.modelData.lastEventAt) + " ago" : "")
                    color: ui.inkMute
                    font.pixelSize: ui.tXs
                    font.family: ui.font
                  }
                }
              }
              TextEdit {
                visible: arow.open && arow.modelData.task !== ""
                width: parent.width
                text: "Task: " + arow.modelData.task
                readOnly: true; selectByMouse: true
                wrapMode: TextEdit.Wrap
                color: ui.inkMute
                selectionColor: chat.crimsonHi
                font.pixelSize: ui.tXs
                font.family: ui.font
              }
              TextEdit {                   // what this run was asked (a resumed agent's follow-up message)
                visible: arow.open && !!arow.modelData.followup
                width: parent.width
                text: "Follow-up (run " + arow.run + "): " + (arow.modelData.followup || "")
                readOnly: true; selectByMouse: true
                wrapMode: TextEdit.Wrap
                color: ui.inkMute
                selectionColor: chat.crimsonHi
                font.pixelSize: ui.tXs
                font.family: ui.font
              }
              TextEdit {
                visible: arow.open
                width: parent.width
                text: arow.modelData.result ? (arow.run > 1 ? "Run " + arow.run + ": " : "") + arow.modelData.result
                      : arow.modelData.status === "running" ? (arow.run > 1 ? "Run " + arow.run + " still working…" : "Still working…")
                      : arow.modelData.status === "queued" ? "Follow-up accepted, run " + arow.run + " hasn't started yet."
                      : "(no result text)"
                readOnly: true; selectByMouse: true
                wrapMode: TextEdit.Wrap
                color: ui.inkDim
                selectionColor: chat.crimsonHi
                font.pixelSize: ui.tSm
                font.family: ui.font
              }
              Text {                       // earlier runs of a resumed agent, collapsed so they don't read as the current one
                visible: arow.open && arow.earlier.length > 0
                text: (chat.openRuns === arow.modelData.id ? "󰅀 " : "󰅂 ") + "Earlier runs (" + arow.earlier.length + ")"
                color: ui.inkMute
                font.pixelSize: ui.tXs
                font.family: ui.font
                MouseArea {
                  anchors.fill: parent
                  cursorShape: Qt.PointingHandCursor
                  onClicked: chat.openRuns = chat.openRuns === arow.modelData.id ? "" : arow.modelData.id
                }
              }
              Repeater {
                model: arow.open && chat.openRuns === arow.modelData.id ? arow.earlier.slice().reverse() : []
                TextEdit {
                  required property var modelData
                  width: arowCol.width
                  leftPadding: ui.s(10)
                  text: "Run " + modelData.run + " · " + modelData.status
                        + (modelData.endedAt && modelData.startedAt ? " · took " + chat.fmtDur(modelData.endedAt - modelData.startedAt) : "")
                        + (modelData.endedAt ? " · " + chat.fmtDur(chat.now - modelData.endedAt) + " ago" : "")
                        + (modelData.task ? "\nFollow-up: " + modelData.task : "")
                        + "\n" + (modelData.result || "(no result text)")
                  readOnly: true; selectByMouse: true
                  wrapMode: TextEdit.Wrap
                  color: ui.inkMute
                  selectionColor: chat.crimsonHi
                  font.pixelSize: ui.tXs
                  font.family: ui.font
                }
              }
            }
          }
        }
      }
    }
  }

  // pending attachments (Ctrl+V / drop / paperclip): thumbnails with a remove button, sent with the next message
  Row {
    id: attachRow
    visible: chat.attachments.length > 0
    x: chat.pad
    y: inputBar.y - height - ui.sp2
    spacing: ui.sp2
    Repeater {
      model: chat.attachments
      Rectangle {
        required property string modelData
        required property int index
        width: ui.s(64); height: ui.s(64)
        radius: ui.rMd
        color: ui.fill
        border.width: 1
        border.color: ui.hairline
        clip: true
        Image {
          visible: chat.isImage(parent.modelData)
          anchors.fill: parent; anchors.margins: ui.s(3)
          source: visible ? "file://" + parent.modelData : ""
          fillMode: Image.PreserveAspectCrop
          sourceSize.height: ui.s(128)
          asynchronous: true
        }
        Column {                                   // any other file: icon and name
          visible: !chat.isImage(parent.modelData)
          anchors.centerIn: parent
          width: parent.width - ui.s(6)
          spacing: ui.s(2)
          Text {
            anchors.horizontalCenter: parent.horizontalCenter
            text: /\.pdf$/i.test(parent.parent.modelData) ? "󰈦" : "󰈔"
            color: ui.accent
            font.pixelSize: ui.s(20); font.family: ui.icons
          }
          Text {
            width: parent.width
            horizontalAlignment: Text.AlignHCenter
            text: parent.parent.modelData.replace(/^.*\//, "")
            elide: Text.ElideMiddle
            color: ui.inkDim
            font.pixelSize: ui.tXs; font.family: ui.font
          }
        }
        Rectangle {
          anchors.right: parent.right; anchors.top: parent.top; anchors.margins: ui.s(2)
          width: ui.s(18); height: width; radius: width / 2
          color: Qt.rgba(0.05, 0.05, 0.08, 0.85)
          Text { anchors.centerIn: parent; text: "󰅖"; color: ui.ink; font.pixelSize: ui.tXs; font.family: ui.icons }
          MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: chat.unattach(parent.parent.index) }
        }
      }
    }
  }

  // paperclip / Ctrl+O: browse for files to attach; covers the log and the tray while open
  QFilePicker {
    id: filePicker
    objectName: "filePicker"
    x: chat.pad
    y: divider.y + ui.s(12)
    width: parent.width - chat.pad * 2
    height: chat.dockTop - y - ui.s(12)
    z: 10
    radius: ui.rMd
    color: Qt.rgba(0.07, 0.07, 0.10, 0.97)
    border.color: ui.hairline
    insetColor: ui.fill
    accentColor: ui.accent
    onAccentColor: ui.accentInk
    textColor: chat.ink
    subTextColor: chat.inkDim
    mutedColor: chat.inkMute
    onPicked: path => chat.attach(path)
    onClosed: input.forceActiveFocus()
  }

  // input (2026-12-19): one rounded well with the paperclip on the left, the text, then the mic and the square
  // send/stop button in the accent on the right; hairline separators between, a hairline edge that takes the
  // accent while typing
  Rectangle {
    id: inputBar
    x: chat.pad
    width: parent.width - chat.pad * 2
    // grows with the typed text (Beck, 2026-11-24): long messages wrap into a paragraph instead of one scrolling line
    height: Math.max(ui.s(52), input.height + ui.s(28))
    y: parent.height - height - chat.pad
    radius: ui.rMd
    color: ui.well
    border.width: 1
    border.color: input.activeFocus ? ui.accentLine : ui.hairline
    Behavior on border.color { ColorAnimation { duration: ui.std } }


    QInputButton {
      id: clipBtn
      x: ui.s(8)
      glyph: "󰏢"
      tint: filePicker.visible ? ui.accent : ui.inkDim
      lit: filePicker.visible
      onClicked: filePicker.visible ? filePicker.close() : filePicker.open()
    }
    Rectangle {
      anchors.bottom: parent.bottom
      anchors.bottomMargin: ui.s(8) + ui.s(10)
      width: 1; height: ui.s(16)
      color: ui.hairline
      id: clipRule
      x: clipBtn.x + clipBtn.width + ui.s(6)
    }

    Text {
      x: input.x
      anchors.verticalCenter: parent.verticalCenter
      text: chat.busy && chat.mode === "text" ? "Q is answering…" : "Message Q"
      color: ui.inkMute
      font.pixelSize: ui.tMd
      font.family: ui.font
      visible: !input.text
    }
    TextInput {
      id: input
      x: clipRule.x + ui.sp3
      width: buttons.x - x - ui.sp2
      height: Math.min(contentHeight, ui.s(190))   // about nine lines, then it scrolls inside the box
      anchors.verticalCenter: parent.verticalCenter
      wrapMode: TextInput.WrapAtWordBoundaryOrAnywhere
      color: ui.ink
      selectionColor: chat.crimsonHi
      selectedTextColor: "#ffffff"
      font.pixelSize: ui.tMd
      font.family: ui.font
      clip: true
      focus: true
      Keys.onPressed: event => {
        if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
          chat.send(); event.accepted = true
        } else if (event.key === Qt.Key_Escape) {
          if (chat.preview) chat.preview = ""; else if (chat.busy) chat.stop(); else bar.state = "normal"
          event.accepted = true
        } else if (event.key === Qt.Key_V && (event.modifiers & Qt.ControlModifier)) {
          chat.pasteImage(); event.accepted = true      // image if the clipboard has one, else plain text
        } else if (event.key === Qt.Key_Up && input.text === "") {
          input.text = chat.lastTyped; event.accepted = true
        } else if (event.key === Qt.Key_O && (event.modifiers & Qt.ControlModifier)) {
          filePicker.open(); event.accepted = true
        } else if (event.key === Qt.Key_Space && (event.modifiers & Qt.ControlModifier)) {
          chat.micPressed(); event.accepted = true
        } else if (event.key === Qt.Key_PageDown && (event.modifiers & Qt.ControlModifier)) {
          chat.switchBy(1); event.accepted = true
        } else if (event.key === Qt.Key_PageUp && (event.modifiers & Qt.ControlModifier)) {
          chat.switchBy(-1); event.accepted = true
        } else if (event.key === Qt.Key_T && (event.modifiers & Qt.ControlModifier)) {
          chat.wsEditing = "+"; event.accepted = true
        } else if (event.key >= Qt.Key_1 && event.key <= Qt.Key_9 && (event.modifiers & Qt.AltModifier)) {
          let w = chat.wsList[event.key - Qt.Key_1]
          if (w) chat.switchWs(w.id)
          event.accepted = true
        }
      }
    }

    Row {
      id: buttons
      anchors.right: parent.right
      anchors.rightMargin: ui.s(8)
      anchors.bottom: parent.bottom                     // stays on the last line as the box grows
      height: parent.height
      spacing: ui.s(6)

      QInputButton {
        id: micBtn
        glyph: "󰍬"
        tint: ui.accent
        lit: chat.mode === "voice"
        opacity: chat.busy && chat.mode === "text" ? 0.4 : 1
        onClicked: chat.micPressed()
      }
      Rectangle {
        anchors.bottom: parent.bottom
        anchors.bottomMargin: ui.s(8) + ui.s(10)
        width: 1; height: ui.s(16)
        color: ui.hairline
      }
      QInputButton {
        id: actBtn
        glyph: chat.busy ? "󰓛" : "󰒊"
        filled: true
        onClicked: chat.busy ? chat.stop() : chat.send()
      }
    }
  }

  // enlarged picture: click anywhere or press Esc to close, the button opens it in the image viewer
  Rectangle {
    visible: chat.preview !== ""
    anchors.fill: parent
    z: 50
    radius: chat.radius
    color: Qt.rgba(0.04, 0.04, 0.06, 0.94)
    border.width: 1
    border.color: ui.hairline
    MouseArea { anchors.fill: parent; onClicked: chat.preview = "" }
    Image {
      anchors.fill: parent
      anchors.margins: chat.pad * 2
      source: chat.preview ? "file://" + chat.preview : ""
      fillMode: Image.PreserveAspectFit
      asynchronous: true
      smooth: true; mipmap: true
    }
    Row {
      anchors.right: parent.right; anchors.top: parent.top; anchors.margins: chat.pad
      spacing: qm.spacingSmall
      Repeater {
        model: [["󰏌", "open"], ["󰅖", "close"]]
        Rectangle {
          required property var modelData
          width: ui.s(36); height: width; radius: ui.rSm
          color: pvHover.containsMouse ? ui.fillHover : ui.fill
          Behavior on color { ColorAnimation { duration: ui.quick } }
          Text { anchors.centerIn: parent; text: parent.modelData[0]; font.pixelSize: ui.icon + ui.s(2); font.family: ui.icons
                 color: pvHover.containsMouse ? ui.ink : ui.inkDim }
          MouseArea { id: pvHover; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                      onClicked: { if (parent.modelData[1] === "open") Quickshell.execDetached(["xdg-open", chat.preview]); chat.preview = "" } }
        }
      }
    }
  }
}
