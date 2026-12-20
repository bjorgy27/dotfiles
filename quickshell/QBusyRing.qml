import QtQuick
import QtQuick.Shapes

// The Q panel's one busy indicator (thinking, decoding, a working agent): a thin arc on a faint track. The arc is a
// static shape turned by a RotationAnimator on the render thread, so it costs no JavaScript per frame; it stops when
// `running` is false, the ring is faded out, or the host clears `animate` (its window hidden). `spinning: false`
// draws the full ring still, so states differ by tone, never by a different gadget.
Item {
  id: ring
  property bool running: true            // shown at all
  property bool spinning: true           // arc turning (busy) or a still, closed ring
  property bool animate: true            // the host can pause the turn while its window is hidden
  property color color: "#e2b765"
  property color trackColor: Qt.rgba(1, 1, 1, 0.10)
  property real stroke: 2
  property real span: 0.30               // share of the circle the arc covers while spinning
  property int period: 1100              // ms per turn
  implicitWidth: 16
  implicitHeight: 16

  visible: running && opacity > 0
  readonly property real r: Math.max(1, Math.min(width, height) / 2 - stroke / 2)

  Shape {
    id: track
    anchors.fill: parent
    preferredRendererType: Shape.CurveRenderer
    ShapePath {
      strokeColor: ring.spinning ? ring.trackColor : ring.color
      strokeWidth: ring.stroke
      fillColor: "transparent"
      PathAngleArc { centerX: ring.width / 2; centerY: ring.height / 2; radiusX: ring.r; radiusY: ring.r; startAngle: 0; sweepAngle: 360 }
    }
  }

  Shape {
    id: arc
    anchors.fill: parent
    visible: ring.spinning
    preferredRendererType: Shape.CurveRenderer
    ShapePath {
      strokeColor: ring.color
      strokeWidth: ring.stroke
      fillColor: "transparent"
      capStyle: ShapePath.RoundCap
      PathAngleArc { centerX: ring.width / 2; centerY: ring.height / 2; radiusX: ring.r; radiusY: ring.r; startAngle: -90; sweepAngle: 360 * ring.span }
    }
    RotationAnimator on rotation {
      running: ring.running && ring.spinning && ring.animate && ring.opacity > 0
      from: 0; to: 360; duration: ring.period; loops: Animation.Infinite
    }
  }
}
