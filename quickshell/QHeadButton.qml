import QtQuick

// A quiet text button in the Q panel's header (voice switch, model and its choices): label and optional icons, a
// soft fill on hover or while on. Tokens come from the panel's QPanelTheme (ui) both in scope there.
Rectangle {
  id: hb
  property string icon: ""
  property string label: ""
  property color tint: ui.inkDim
  property bool active: false
  property string trail: ""               // a small trailing icon (the model's chevron)
  signal clicked()
  height: ui.s(28)
  width: hbRow.implicitWidth + ui.sp2 * 2
  radius: ui.rSm
  color: hbMouse.containsMouse || active ? ui.fillHover : "transparent"
  Behavior on color { ColorAnimation { duration: ui.quick } }
  Row {
    id: hbRow
    anchors.centerIn: parent
    spacing: ui.sp1 + ui.s(2)
    Text {
      visible: hb.icon !== ""
      anchors.verticalCenter: parent.verticalCenter
      text: hb.icon
      color: hb.tint
      font.family: ui.icons; font.pixelSize: ui.icon
    }
    Text {
      visible: hb.label !== ""
      anchors.verticalCenter: parent.verticalCenter
      text: hb.label
      color: hbMouse.containsMouse ? ui.ink : hb.tint
      font.family: ui.font; font.pixelSize: ui.tSm; font.weight: Font.Medium
      Behavior on color { ColorAnimation { duration: ui.quick } }
    }
    Text {
      visible: hb.trail !== ""
      anchors.verticalCenter: parent.verticalCenter
      text: hb.trail
      color: ui.inkMute
      font.family: ui.icons; font.pixelSize: ui.tXs
    }
  }
  MouseArea { id: hbMouse; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: hb.clicked() }
}
