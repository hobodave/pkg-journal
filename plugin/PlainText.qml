import QtQuick
import qs.Commons
import qs.Commons as Commons

// Always renders plain text so untrusted package/command strings cannot be
// interpreted as Qt rich text or load remote resources.
Text {
  textFormat: Text.PlainText
  color: Commons.Color.popups.text
  font.family: Style.font.family
  font.pixelSize: Style.font.body
}
