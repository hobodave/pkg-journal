import QtQuick
import QtQuick.Layouts
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// Popup card body for Package Journal, shared between BarWidget's PopupCard
// and preview rendering.
Column {
  id: body

  required property var strings
  property var summary: null
  property string lastError: ""
  property bool isAlert: false
  property bool refreshing: false
  property color popupText: Commons.Color.popups.text
  property color popupDim: Qt.alpha(popupText, 0.65)
  property color popupUrgent: Commons.Color.urgent
  property string fontFamily: Style.font.family

  signal openTuiRequested()
  signal refreshRequested()
  signal setupTrackerRequested()

  spacing: Style.space(10)

  // Header
  RowLayout {
    width: parent.width
    spacing: Style.space(8)

    PlainText {
      text: "\u{F03D6}"
      color: body.isAlert ? body.popupUrgent : body.popupText
      font.family: body.fontFamily
      font.pixelSize: Style.font.heading
      Layout.alignment: Qt.AlignVCenter
    }

    Column {
      Layout.fillWidth: true
      spacing: Style.space(1)

      PlainText {
        width: parent.width
        text: body.strings.t("title")
        color: body.popupText
        font.family: body.fontFamily
        font.pixelSize: Style.font.subtitle
        font.bold: true
        elide: Text.ElideRight
      }

      PlainText {
        width: parent.width
        text: body.summary
          ? body.strings.t("meta.tracking")
              .arg(body.strings.tn("meta.days", body.summary.trackingDays).arg(Commons.I18n.formatNumber(body.summary.trackingDays)))
              .arg(body.strings.tn("meta.apps", body.summary.totalApps).arg(Commons.I18n.formatNumber(body.summary.totalApps)))
          : body.strings.t("empty.loading")
        color: body.popupDim
        font.family: body.fontFamily
        font.pixelSize: Style.font.caption
        elide: Text.ElideRight
      }
    }
  }

  // Error banner if any
  PlainText {
    visible: body.lastError !== ""
    width: parent.width
    text: body.lastError
    color: body.popupUrgent
    font.family: body.fontFamily
    font.pixelSize: Style.font.caption
    wrapMode: Text.WordWrap
  }

  // First-run notice if the background tracker daemon isn't enabled yet
  RowLayout {
    visible: body.summary !== null && !body.summary.daemonActive && body.lastError === ""
    width: parent.width
    spacing: Style.space(8)

    PlainText {
      Layout.fillWidth: true
      text: body.strings.t("daemon.inactive")
      color: body.popupDim
      font.family: body.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }

    Button {
      text: body.strings.t("action.setupTracker")
      bordered: true
      foreground: body.popupText
      fontFamily: body.fontFamily
      fontSize: Style.font.caption
      onClicked: body.setupTrackerRequested()
    }
  }

  // Summary metrics row
  Row {
    id: statsRow
    visible: body.summary !== null
    width: parent.width
    spacing: Style.space(8)
    readonly property real cellWidth: Math.floor((width - spacing * 3) / 4)

    StatCell {
      width: statsRow.cellWidth
      label: body.strings.t("stat.active")
      value: body.summary ? Commons.I18n.formatNumber(body.summary.activeCount) : "0"
    }
    StatCell {
      width: statsRow.cellWidth
      label: body.strings.t("stat.stale")
      value: body.summary ? Commons.I18n.formatNumber(body.summary.staleCount) : "0"
      urgent: body.isAlert
    }
    StatCell {
      width: statsRow.cellWidth
      label: body.strings.t("stat.unseen")
      value: body.summary ? Commons.I18n.formatNumber(body.summary.unseenCount) : "0"
    }
    StatCell {
      width: statsRow.cellWidth
      label: body.strings.t("stat.churn90")
      value: body.summary ? body.summary.candidateChurnSizeText : "0 B"
    }
  }

  PanelSeparator {
    foreground: body.popupText
  }

  // Candidates section
  Column {
    width: parent.width
    spacing: Style.space(6)

    PanelSectionHeader {
      text: body.strings.t("section.candidates")
      foreground: body.popupText
      fontFamily: body.fontFamily
    }

    PlainText {
      visible: body.summary !== null && body.summary.items.length === 0
      width: parent.width
      text: body.strings.t("empty.candidates")
      color: body.popupDim
      font.family: body.fontFamily
      font.pixelSize: Style.font.bodySmall
      wrapMode: Text.WordWrap
    }

    Repeater {
      model: body.summary ? body.summary.items : []

      RowLayout {
        required property var modelData
        width: body.width
        spacing: Style.space(8)

        Column {
          Layout.fillWidth: true
          spacing: Style.space(1)

          PlainText {
            width: parent.width
            text: modelData.name
            color: body.popupText
            font.family: body.fontFamily
            font.pixelSize: Style.font.bodySmall
            font.bold: modelData.status === "stale"
            elide: Text.ElideRight
          }

          PlainText {
            width: parent.width
            text: body.strings.t("row.meta.upgrades")
              .arg(modelData.sizeText)
              .arg(modelData.upgrades90d > 0
                ? body.strings.tn("row.upgrades", modelData.upgrades90d).arg(Commons.I18n.formatNumber(modelData.upgrades90d))
                : body.strings.t("row.noUpgrades"))
            color: body.popupDim
            font.family: body.fontFamily
            font.pixelSize: Style.font.caption
            elide: Text.ElideRight
          }
        }

        PlainText {
          text: modelData.lastSeenText === "unseen" ? body.strings.t("row.unseen") : modelData.lastSeenText
          color: modelData.status === "stale" ? body.popupUrgent : body.popupDim
          font.family: body.fontFamily
          font.pixelSize: Style.font.caption
          Layout.alignment: Qt.AlignVCenter
        }
      }
    }
  }

  PanelSeparator {
    foreground: body.popupText
  }

  // Actions
  Row {
    id: actionsRow
    width: parent.width
    spacing: Style.space(6)
    readonly property real btnWidth: Math.floor((width - spacing) / 2)

    Button {
      width: actionsRow.btnWidth
      text: body.strings.t("action.openTui")
      bordered: true
      foreground: body.popupText
      fontFamily: body.fontFamily
      fontSize: Style.font.bodySmall
      onClicked: body.openTuiRequested()
    }

    Button {
      width: actionsRow.btnWidth
      text: body.refreshing ? body.strings.t("action.refreshing") : body.strings.t("action.refresh")
      enabled: !body.refreshing
      opacity: enabled ? 1.0 : 0.5
      bordered: true
      foreground: body.popupText
      fontFamily: body.fontFamily
      fontSize: Style.font.bodySmall
      onClicked: body.refreshRequested()
    }
  }

  component StatCell: Column {
    property string label: ""
    property string value: ""
    property bool urgent: false
    spacing: Style.space(1)

    PlainText {
      width: parent.width
      text: parent.value
      color: parent.urgent ? body.popupUrgent : body.popupText
      font.family: body.fontFamily
      font.pixelSize: Style.font.body
      font.bold: true
      elide: Text.ElideRight
    }
    PlainText {
      width: parent.width
      text: parent.label
      color: body.popupDim
      font.family: body.fontFamily
      font.pixelSize: Style.font.caption
      elide: Text.ElideRight
    }
  }
}
