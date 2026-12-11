import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Model.js" as Model

BarWidget {
  id: root
  moduleName: "hobodave.pkg-journal"

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  property bool popupOpen: false
  property bool refreshing: false
  property string lastError: ""
  property var summary: null

  // Override properties for `omarchy agent look plugin --set ...` visual checks.
  property int previewStaleCount: -1
  property bool previewAlert: false

  readonly property string pluginDir: String(Qt.resolvedUrl(".")).replace(/^file:\/\//, "").replace(/\/$/, "")
  readonly property string cliPath: pluginDir + "/bin/pkg-journal"
  readonly property string installScriptPath: pluginDir + "/scripts/install"
  readonly property int staleDays: Model.clampInt(setting("staleDays", 30), 30, 7, 365)
  readonly property int minSizeMb: Model.clampInt(setting("minSizeMb", 10), 10, 0, 500)
  readonly property int alertCount: Model.clampInt(setting("alertCount", 5), 5, 1, 100)
  readonly property int refreshIntervalMin: Model.clampInt(setting("refreshIntervalMin", 15), 15, 1, 240)
  readonly property bool showCount: setting("showCount", true) !== false

  readonly property color popupText: Commons.Color.popups.text
  readonly property color popupDim: Qt.alpha(popupText, 0.65)
  readonly property color popupUrgent: bar ? bar.urgent : Commons.Color.urgent
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family

  readonly property var effectiveSummary: {
    if (previewStaleCount >= 0) {
      var base = summary ? summary : {
        daemonActive: true,
        trackingDays: 42,
        staleDays: staleDays,
        mature: true,
        totalApps: 194,
        activeCount: 48,
        staleCount: previewStaleCount,
        unseenCount: 12,
        unseenHeavyCount: 4,
        pinnedCount: 6,
        staleSizeText: "1.4 GiB",
        unseenHeavySizeText: "820.0 MiB",
        candidateChurnSizeText: "6.2 GiB",
        items: [
          { name: "oh-my-pi", status: "stale", sizeText: "307.8 MiB", upgrades90d: 7, lastSeenText: "42d ago", churnText90d: "2.1 GiB" },
          { name: "cursor-cli", status: "stale", sizeText: "153.8 MiB", upgrades90d: 11, lastSeenText: "38d ago", churnText90d: "1.7 GiB" },
          { name: "kimi-code", status: "unseen", sizeText: "120.4 MiB", upgrades90d: 5, lastSeenText: "unseen", churnText90d: "602.0 MiB" }
        ]
      }
      return Object.assign({}, base, { staleCount: previewStaleCount })
    }
    return summary
  }

  readonly property bool isAlert: previewAlert || (effectiveSummary !== null && effectiveSummary.staleCount >= alertCount)
  readonly property string barLabel: Model.buildBarLabel(
    effectiveSummary,
    showCount,
    function(n) { return Commons.I18n.formatNumber(n) }
  )
  readonly property string barTooltip: Model.buildTooltip(
    effectiveSummary,
    lastError,
    function(k) { return strings.t(k) },
    function(k, n) { return strings.tn(k, n) },
    function(n) { return Commons.I18n.formatNumber(n) }
  )

  function close() {
    popupOpen = false
  }

  function refresh() {
    if (summaryProcess.running) return
    refreshing = true
    summaryProcess.command = [
      cliPath,
      "summary",
      "--json",
      "--stale-days", String(staleDays),
      "--min-size-mb", String(minSizeMb),
      "--limit", "6"
    ]
    summaryProcess.running = true
  }

  function openTui() {
    close()
    Quickshell.execDetached(["omarchy-launch-tui", "--title=pkg-journal", cliPath, "tui"])
  }

  function runSetup() {
    close()
    var cmd = "'" + installScriptPath.replace(/'/g, "'\\''") + "'"
    Quickshell.execDetached(["omarchy-launch-floating-terminal-with-presentation", cmd])
  }

  Commons.Translations {
    id: strings
    directory: Qt.resolvedUrl("i18n")
  }

  onPopupOpenChanged: {
    if (popupOpen) refresh()
  }

  Timer {
    id: pollTimer
    interval: root.refreshIntervalMin * 60 * 1000
    repeat: true
    running: true
    triggeredOnStart: true
    onTriggered: root.refresh()
  }

  Process {
    id: summaryProcess
    running: false
    command: []
    stdout: StdioCollector { id: summaryStdout; waitForEnd: true }
    stderr: StdioCollector { id: summaryStderr; waitForEnd: true }
    onExited: function(exitCode) {
      root.refreshing = false
      if (exitCode !== 0) {
        var err = Model.sanitizePlain(summaryStderr.text, 100)
        root.lastError = err !== "" ? err : strings.t("error.helper")
        return
      }
      var parsed = Model.parseSummary(summaryStdout.text)
      if (!parsed) {
        root.lastError = strings.t("error.parse")
        return
      }
      root.summary = parsed
      root.lastError = ""
    }
  }

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: root.barLabel
    fontSize: root.barLabel.length > 2 ? Style.font.bodySmall : Style.bar.iconFont
    active: root.isAlert
    dimmed: root.effectiveSummary === null && root.lastError === ""
    tooltipText: root.barTooltip
    onPressed: function(mouseButton) {
      if (mouseButton === Qt.RightButton) root.refresh()
      else if (mouseButton === Qt.MiddleButton) root.openTui()
      else root.popupOpen = !root.popupOpen
    }
  }

  PopupCard {
    id: popup
    anchorItem: root
    bar: root.bar
    owner: root
    open: root.popupOpen
    contentWidth: popup.fittedContentWidth(Style.space(340))
    contentHeight: popup.fittedContentHeight(column.implicitHeight, Style.space(480))

    Column {
      id: column
      width: parent.width
      spacing: Style.space(10)

      // Header
      RowLayout {
        width: parent.width
        spacing: Style.space(8)

        PlainText {
          text: "\u{F03D6}"
          color: root.isAlert ? root.popupUrgent : root.popupText
          font.family: root.fontFamily
          font.pixelSize: Style.font.heading
          Layout.alignment: Qt.AlignVCenter
        }

        Column {
          Layout.fillWidth: true
          spacing: Style.space(1)

          PlainText {
            width: parent.width
            text: strings.t("title")
            color: root.popupText
            font.family: root.fontFamily
            font.pixelSize: Style.font.subtitle
            font.bold: true
            elide: Text.ElideRight
          }

          PlainText {
            width: parent.width
            text: root.effectiveSummary
              ? strings.t("meta.tracking")
                  .arg(strings.tn("meta.days", root.effectiveSummary.trackingDays).arg(Commons.I18n.formatNumber(root.effectiveSummary.trackingDays)))
                  .arg(strings.tn("meta.apps", root.effectiveSummary.totalApps).arg(Commons.I18n.formatNumber(root.effectiveSummary.totalApps)))
              : strings.t("empty.loading")
            color: root.popupDim
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            elide: Text.ElideRight
          }
        }
      }

      // Error banner if any
      PlainText {
        visible: root.lastError !== ""
        width: parent.width
        text: root.lastError
        color: root.popupUrgent
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        wrapMode: Text.WordWrap
      }

      // First-run notice if the background tracker daemon isn't enabled yet
      RowLayout {
        visible: root.effectiveSummary !== null && !root.effectiveSummary.daemonActive && root.lastError === ""
        width: parent.width
        spacing: Style.space(8)

        PlainText {
          Layout.fillWidth: true
          text: strings.t("daemon.inactive")
          color: root.popupDim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          wrapMode: Text.WordWrap
        }

        Button {
          text: strings.t("action.setupTracker")
          bordered: true
          foreground: root.popupText
          fontFamily: root.fontFamily
          fontSize: Style.font.caption
          onClicked: root.runSetup()
        }
      }

      // Summary metrics row
      RowLayout {
        visible: root.effectiveSummary !== null
        width: parent.width
        spacing: Style.space(8)

        StatCell {
          Layout.fillWidth: true
          label: strings.t("stat.active")
          value: root.effectiveSummary ? Commons.I18n.formatNumber(root.effectiveSummary.activeCount) : "0"
        }
        StatCell {
          Layout.fillWidth: true
          label: strings.t("stat.stale")
          value: root.effectiveSummary ? Commons.I18n.formatNumber(root.effectiveSummary.staleCount) : "0"
          urgent: root.isAlert
        }
        StatCell {
          Layout.fillWidth: true
          label: strings.t("stat.unseen")
          value: root.effectiveSummary ? Commons.I18n.formatNumber(root.effectiveSummary.unseenCount) : "0"
        }
        StatCell {
          Layout.fillWidth: true
          label: strings.t("stat.churn90")
          value: root.effectiveSummary ? root.effectiveSummary.candidateChurnSizeText : "0 B"
        }
      }

      PanelSeparator {
        foreground: root.popupText
      }

      // Candidates section
      Column {
        width: parent.width
        spacing: Style.space(6)

        PanelSectionHeader {
          text: strings.t("section.candidates")
          foreground: root.popupText
          fontFamily: root.fontFamily
        }

        PlainText {
          visible: root.effectiveSummary !== null && root.effectiveSummary.items.length === 0
          width: parent.width
          text: strings.t("empty.candidates")
          color: root.popupDim
          font.family: root.fontFamily
          font.pixelSize: Style.font.bodySmall
          wrapMode: Text.WordWrap
        }

        Repeater {
          model: root.effectiveSummary ? root.effectiveSummary.items : []

          RowLayout {
            required property var modelData
            width: column.width
            spacing: Style.space(8)

            Column {
              Layout.fillWidth: true
              spacing: Style.space(1)

              PlainText {
                width: parent.width
                text: modelData.name
                color: root.popupText
                font.family: root.fontFamily
                font.pixelSize: Style.font.bodySmall
                font.bold: modelData.status === "stale"
                elide: Text.ElideRight
              }

              PlainText {
                width: parent.width
                text: strings.t("row.meta.upgrades")
                  .arg(modelData.sizeText)
                  .arg(modelData.upgrades90d > 0
                    ? strings.tn("row.upgrades", modelData.upgrades90d).arg(Commons.I18n.formatNumber(modelData.upgrades90d))
                    : strings.t("row.noUpgrades"))
                color: root.popupDim
                font.family: root.fontFamily
                font.pixelSize: Style.font.caption
                elide: Text.ElideRight
              }
            }

            PlainText {
              text: modelData.lastSeenText === "unseen" ? strings.t("row.unseen") : modelData.lastSeenText
              color: modelData.status === "stale" ? root.popupUrgent : root.popupDim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              Layout.alignment: Qt.AlignVCenter
            }
          }
        }
      }

      PanelSeparator {
        foreground: root.popupText
      }

      // Actions
      RowLayout {
        width: parent.width
        spacing: Style.space(6)

        Button {
          Layout.fillWidth: true
          text: strings.t("action.openTui")
          bordered: true
          foreground: root.popupText
          fontFamily: root.fontFamily
          fontSize: Style.font.bodySmall
          onClicked: root.openTui()
        }

        Button {
          Layout.fillWidth: true
          text: root.refreshing ? strings.t("action.refreshing") : strings.t("action.refresh")
          enabled: !root.refreshing
          opacity: enabled ? 1.0 : 0.5
          bordered: true
          foreground: root.popupText
          fontFamily: root.fontFamily
          fontSize: Style.font.bodySmall
          onClicked: root.refresh()
        }
      }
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
      color: parent.urgent ? root.popupUrgent : root.popupText
      font.family: root.fontFamily
      font.pixelSize: Style.font.body
      font.bold: true
      elide: Text.ElideRight
    }
    PlainText {
      width: parent.width
      text: parent.label
      color: root.popupDim
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      elide: Text.ElideRight
    }
  }
}
