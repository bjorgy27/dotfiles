import QtQuick

// A square icon button on the Q panel input's last line (paperclip, mic, send/stop): a soft fill on hover, the
// accent fill for the send button. Tokens come from the panel's QPanelTheme (ui) in scope there.
Rectangle {
  id: ib
  property string glyph: ""
  property color tint: ui.inkDim
  property bool filled: false
  property bool lit: false
  signal clicked()
  anchors.bottom: parent.bottom
  anchors.bottomMargin: ui.s(8)
  width: ui.s(36); height: width
  radius: ui.rSm
  color: filled ? (ibMouse.containsMouse ? Qt.lighter(ui.accent, 1.08) : ui.accent)
       : lit ? ui.accentSoft : ibMouse.containsMouse ? ui.fillHover : "transparent"
  Behavior on color { ColorAnimation { duration: ui.quick } }
  Text {
    anchors.centerIn: parent
    text: ib.glyph
    color: ib.filled ? ui.accentInk : ib.tint
    font.pixelSize: ui.icon + ui.s(1)
    font.family: ui.icons
  }
  MouseArea { id: ibMouse; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: ib.clicked() }
}
