.pragma library

var MAX_PAYLOAD_BYTES = 65536
var MAX_ITEMS = 6
var MAX_NAME_LEN = 48
var MAX_SHORT_LEN = 32
var MAX_TOOLTIP_LEN = 180

// Neutralizes markup-like characters before passing dynamic text to any
// Omarchy-owned component whose internal Text.textFormat the plugin cannot set.
function sanitizePlain(value, maxLen) {
  var limit = maxLen && maxLen > 0 ? maxLen : MAX_TOOLTIP_LEN
  var s = String(value === undefined || value === null ? "" : value)
  s = s.replace(/[\u0000-\u001F\u007F]/g, " ")
  s = s.replace(/&/g, " and ")
  s = s.replace(/</g, "(")
  s = s.replace(/>/g, ")")
  s = s.replace(/\s+/g, " ").trim()
  if (s.length > limit) s = s.substring(0, Math.max(1, limit - 1)) + "…"
  return s
}

function clampInt(value, fallback, min, max) {
  var n = parseInt(String(value === undefined || value === null ? fallback : value), 10)
  if (!isFinite(n)) n = fallback
  return Math.max(min, Math.min(max, n))
}

function parseSummary(rawText) {
  var text = String(rawText || "").trim()
  if (text === "" || text.length > MAX_PAYLOAD_BYTES) return null
  var parsed
  try {
    parsed = JSON.parse(text)
  } catch (e) {
    return null
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null

  var rawItems = Array.isArray(parsed.items) ? parsed.items : []
  var items = []
  for (var i = 0; i < rawItems.length && items.length < MAX_ITEMS; i++) {
    var it = rawItems[i]
    if (!it || typeof it !== "object") continue
    var name = sanitizePlain(it.name, MAX_NAME_LEN)
    if (!name) continue
    items.push({
      name: name,
      status: it.status === "stale" ? "stale" : "unseen",
      sizeText: sanitizePlain(it.sizeText || "0 B", MAX_SHORT_LEN),
      upgrades90d: clampInt(it.upgrades90d, 0, 0, 9999),
      lastSeenText: sanitizePlain(it.lastSeenText || "unseen", MAX_SHORT_LEN),
      churnText90d: sanitizePlain(it.churnText90d || "0 B", MAX_SHORT_LEN)
    })
  }

  return {
    daemonActive: parsed.daemonActive !== false,
    trackingDays: clampInt(parsed.trackingDays, 0, 0, 36500),
    staleDays: clampInt(parsed.staleDays, 30, 1, 3650),
    mature: parsed.mature === true,
    totalApps: clampInt(parsed.totalApps, clampInt(parsed.totalExplicit, 0, 0, 100000), 0, 100000),
    activeCount: clampInt(parsed.activeCount, 0, 0, 100000),
    staleCount: clampInt(parsed.staleCount, 0, 0, 100000),
    unseenCount: clampInt(parsed.unseenCount, 0, 0, 100000),
    unseenHeavyCount: clampInt(parsed.unseenHeavyCount, 0, 0, 100000),
    pinnedCount: clampInt(parsed.pinnedCount, 0, 0, 100000),
    staleSizeText: sanitizePlain(parsed.staleSizeText || "0 B", MAX_SHORT_LEN),
    unseenHeavySizeText: sanitizePlain(parsed.unseenHeavySizeText || "0 B", MAX_SHORT_LEN),
    candidateChurnSizeText: sanitizePlain(parsed.candidateChurnSizeText || "0 B", MAX_SHORT_LEN),
    items: items
  }
}

function buildBarLabel(summary, showCount, formatNumber) {
  var icon = "\u{F03D6}"
  if (!summary || !showCount) return icon
  if (summary.staleCount > 0) return icon + " " + formatNumber(summary.staleCount)
  return icon
}

function buildTooltip(summary, lastError, t, tn, formatNumber) {
  if (lastError && !summary) {
    return sanitizePlain(t("tooltip.error").arg(sanitizePlain(lastError, 100)), MAX_TOOLTIP_LEN)
  }
  if (!summary) return sanitizePlain(t("tooltip.loading"), MAX_TOOLTIP_LEN)
  if (summary.staleCount > 0) {
    var stalePhrase = tn("count.stale", summary.staleCount).arg(formatNumber(summary.staleCount))
    return sanitizePlain(t("tooltip.stale").arg(stalePhrase).arg(summary.staleSizeText), MAX_TOOLTIP_LEN)
  }
  var daysPhrase = tn("meta.days", summary.trackingDays).arg(formatNumber(summary.trackingDays))
  var unseenPhrase = tn("count.unseenHeavy", summary.unseenHeavyCount).arg(formatNumber(summary.unseenHeavyCount))
  return sanitizePlain(t("tooltip.tracking").arg(daysPhrase).arg(unseenPhrase), MAX_TOOLTIP_LEN)
}
