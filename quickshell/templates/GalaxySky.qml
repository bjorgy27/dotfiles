// Backdrop for a free-standing surface (the low-battery popup): a flat
// background fill and a thin edge (gradient and nebula glow removed 2026-11-12).
import QtQuick
import "../themes"

Item {
  id: sky
  property real radius: metrics.radiusXL
  property color borderColor: Theme.colors.hairline
  property real borderWidth: 1

  Rectangle {
    anchors.fill: parent
    radius: sky.radius
    color: Theme.colors.background
  }
  Rectangle {
    anchors.fill: parent
    radius: sky.radius
    color: "transparent"
    border.width: sky.borderWidth
    border.color: sky.borderColor
  }
}
