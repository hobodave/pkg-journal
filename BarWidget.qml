import QtQuick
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
    contentHeight: popup.fittedContentHeight(popupBody.implicitHeight, Style.space(480))

    PopupBody {
      id: popupBody
      width: parent.width
      strings: strings
      summary: root.effectiveSummary
      lastError: root.lastError
      isAlert: root.isAlert
      refreshing: root.refreshing
      popupText: root.popupText
      popupDim: root.popupDim
      popupUrgent: root.popupUrgent
      fontFamily: root.fontFamily
      onOpenTuiRequested: root.openTui()
      onRefreshRequested: root.refresh()
      onSetupTrackerRequested: root.runSetup()
    }
  }
}
