import QtQuick
import Quickshell
import Quickshell.Io
import "themes"
import "local.js" as Local

// Design tokens for the Q panel (QChatWidget and its parts), in one place: spacing, radii, type, surfaces and the
// accent. The accent follows the wallpaper: the saved wallpaper (scripts/wallpaper/wpsave.txt) is read once per
// change from its small selector thumbnail, its most vivid hue becomes the accent (Q's name, highlights, the active
// tab, the busy ring, the send button) and a second, distinct hue becomes your message bubbles. A wallpaper with no
// still (*.live) or no colour keeps the fallback pair. Nothing here assumes a screen size: sizes go through s() (metrics times local.js panelScale).
// The Item itself is a hidden 48x27 sampling canvas; the host puts it under its backdrop.
Item {
  id: ui
  width: sampleW; height: sampleH

  // panel scale (local.js panelScale, default 1; the laptop uses 1.5): every panel size goes through s()
  readonly property real k: (typeof Local.panelScale === "number") ? Local.panelScale : 1
  function s(px) { return Math.round(metrics.s(px) * k) }

  // ---- spacing scale (4-based) and radii
  readonly property real sp1: ui.s(4)
  readonly property real sp2: ui.s(8)
  readonly property real sp3: ui.s(12)
  readonly property real sp4: ui.s(16)
  readonly property real sp5: ui.s(24)
  readonly property real rSm: ui.s(8)      // buttons, chips, the active tab, code cards
  readonly property real rMd: ui.s(12)     // bubbles, input, cards, pictures
  readonly property real rLg: ui.s(16)     // the panel itself

  // ---- type: one family, four sizes
  readonly property string font: "Adwaita Sans"            // Inter-based, the closest installed match to the picture
  readonly property string mono: Theme.fonts.mono          // code only
  readonly property string icons: "Symbols Nerd Font"
  readonly property real tXs: ui.s(12)     // captions, usage, timestamps
  readonly property real tSm: ui.s(13)     // header controls, tabs, labels
  readonly property real tMd: ui.s(15)     // message text, input
  readonly property real tLg: ui.s(18)     // Q's name
  readonly property real icon: ui.s(16)    // every UI icon

  // ---- surfaces and text (on the darkened glass)
  readonly property color ink: "#eef0f6"
  readonly property color inkDim: "#b6bacb"
  readonly property color inkMute: "#878ca1"
  readonly property color scrim: Qt.rgba(0.035, 0.035, 0.06, hasWall ? 0.62 : 0.94)   // over the blurred wallpaper
  readonly property color flat: Theme.colors.panel                                    // no wallpaper still: plain
  readonly property color hairline: Qt.rgba(1, 1, 1, 0.11)
  readonly property color fill: Qt.rgba(1, 1, 1, 0.06)      // soft raised areas: cards, chips, the active tab
  readonly property color fillHover: Qt.rgba(1, 1, 1, 0.10)
  readonly property color well: Qt.rgba(0, 0, 0, 0.26)      // sunk areas: the input, code
  readonly property color error: "#ff8d9c"
  readonly property color errorFill: Qt.rgba(1, 0.42, 0.5, 0.14)
  readonly property color ok: "#8fd6a3"
  readonly property color attention: "#f6b552"             // unread dot, queued

  // ---- motion
  readonly property int quick: 140
  readonly property int std: 180
  readonly property int tone: 400               // the palette easing over after a wallpaper change

  // ---- accent pair (wallpaper)
  readonly property color fallbackAccent: "#e2b765"
  readonly property color fallbackBubble: "#34407a"
  property color accent: fallbackAccent
  property color bubble: fallbackBubble
  Behavior on accent { ColorAnimation { duration: ui.tone } }
  Behavior on bubble { ColorAnimation { duration: ui.tone } }
  readonly property color accentInk: "#15131c"   // glyphs on an accent fill
  readonly property color accentSoft: Qt.rgba(accent.r, accent.g, accent.b, 0.16)
  readonly property color accentLine: Qt.rgba(accent.r, accent.g, accent.b, 0.55)
  function alpha(c, a) { return Qt.rgba(c.r, c.g, c.b, a) }

  // ---- the wallpaper and its thumbnail
  property string wallpaper: ""
  readonly property string runtimeDir: Quickshell.env("XDG_RUNTIME_DIR") || ""
  property string thumb: ""                     // what the backdrop and the sampler show ("" = none)
  readonly property bool hasWall: thumb !== ""
  FileView {
    path: Quickshell.env("HOME") + "/.config/scripts/wallpaper/wpsave.txt"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: ui.wallpaper = text().replace(/[\r\n]+/g, "").trim()
  }
  onWallpaperChanged: pickThumb()
  function pickThumb() {
    let w = wallpaper, stem = w.replace(/^.*\//, "").replace(/\.[^.]*$/, "")
    if (!w || !stem || /\.live$/i.test(w)) { thumb = ""; return }
    if (!runtimeDir) { useOriginal(); return }
    probe.source = "file://" + runtimeDir + "/wallpaper_select/thumbs/" + stem + ".png"
  }
  function useOriginal() { thumb = "file://" + wallpaper }
  Image {                                       // is the small copy there? else the original (decoded at 512 px)
    id: probe
    visible: false
    asynchronous: true
    sourceSize.height: 64
    onStatusChanged: {
      if (status === Image.Ready) ui.thumb = source.toString()
      else if (status === Image.Error) ui.useOriginal()
    }
  }

  // ---- sampling: draw the thumbnail at 48x27 once per change and read its colours
  readonly property int sampleW: 48
  readonly property int sampleH: 27
  onThumbChanged: {
    if (!thumb) { accent = fallbackAccent; bubble = fallbackBubble; return }
    if (sampler.isImageLoaded(thumb)) sampler.requestPaint()
    else sampler.loadImage(thumb)
  }
  Canvas {
    id: sampler
    anchors.fill: parent
    renderStrategy: Canvas.Immediate
    onImageLoaded: requestPaint()
    onPaint: {
      let ctx = getContext("2d")
      ctx.reset()
      if (!ui.thumb || !isImageLoaded(ui.thumb)) return
      ctx.drawImage(ui.thumb, 0, 0, ui.sampleW, ui.sampleH)
      ui.applyPalette(ui.wallHues(ctx.getImageData(0, 0, ui.sampleW, ui.sampleH).data))
    }
  }
  function applyPalette(p) {
    if (!p) { accent = fallbackAccent; bubble = fallbackBubble; console.info("q-panel: no colour in the wallpaper, fallback tones"); return }
    accent = Qt.hsla(p[0], 0.80, 0.68, 1)
    bubble = Qt.hsla(p[1], 0.62, 0.38, 1)
    console.info("q-panel: wallpaper tones, accent hue " + Math.round(p[0] * 360) + ", bubble hue " + Math.round(p[1] * 360))
  }
  // [accent hue, bubble hue] in 0..1, or null for a colourless picture. Hue bins weighted two ways: vivid (bright and
  // saturated: the accent) and mass (how much of the picture: the bubbles), the bubble hue at least 60 degrees away;
  // a warm bubble hue swaps with a cool accent.
  function wallHues(d) {
    const N = 24
    let vivid = new Array(N).fill(0), mass = new Array(N).fill(0), hx = new Array(N).fill(0), hy = new Array(N).fill(0)
    let total = 0
    for (let i = 0; i + 3 < d.length; i += 4) {
      let r = d[i] / 255, g = d[i + 1] / 255, b = d[i + 2] / 255
      let mx = Math.max(r, g, b), mn = Math.min(r, g, b), c = mx - mn
      if (mx < 0.12 || c < 0.06) continue
      let s = c / mx, h
      if (mx === r) h = ((g - b) / c + 6) % 6
      else if (mx === g) h = (b - r) / c + 2
      else h = (r - g) / c + 4
      h /= 6
      let k = Math.floor(h * N) % N
      let w = s * mx
      vivid[k] += s * s * mx * mx * mx
      mass[k] += w
      hx[k] += Math.cos(h * 2 * Math.PI) * w
      hy[k] += Math.sin(h * 2 * Math.PI) * w
      total += w
    }
    if (total < 1.5) return null
    let sm = a => a.map((v, k) => v + 0.5 * (a[(k + N - 1) % N] + a[(k + 1) % N]))
    let v = sm(vivid), m = sm(mass)
    let ka = 0
    for (let k = 1; k < N; k++) if (v[k] > v[ka]) ka = k
    let kb = -1
    for (let k = 0; k < N; k++) {
      let dist = Math.min(Math.abs(k - ka), N - Math.abs(k - ka))
      if (dist >= 4 && m[k] > 0.08 * total && (kb < 0 || m[k] > m[kb])) kb = k
    }
    let hue = k => {
      let x = 0, y = 0
      for (let j = -1; j <= 1; j++) { let q = (k + j + N) % N; x += hx[q]; y += hy[q] }
      let a = Math.atan2(y, x) / (2 * Math.PI)
      return a < 0 ? a + 1 : a
    }
    let ha = hue(ka), hb = kb >= 0 ? hue(kb) : (ha + 0.55) % 1
    let warm = h => h >= 0.03 && h <= 0.2          // orange and yellow make a good accent but muddy bubbles
    return warm(hb) && !warm(ha) ? [hb, ha] : [ha, hb]
  }
}
