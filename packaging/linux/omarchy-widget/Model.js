// Model.js
// Pure helpers for the Whisper Local bar widget: pick the newest dictations out
// of the transcript journal, word their age, and shorten one for a
// notification. No QML here, so node can test it (tests/model.test.js).
.pragma library

// The newest `count` dictations in the journal's text (one JSON object per
// line, oldest first), newest first. A malformed or empty line is skipped, so
// one bad write never empties the list.
function newestEntries(journalText, count) {
  var lines = String(journalText || "").split("\n")
  var entries = []
  for (var i = lines.length - 1; i >= 0 && entries.length < count; i--) {
    var line = lines[i].trim()
    if (line === "") continue
    var entry
    try {
      entry = JSON.parse(line)
    } catch (e) {
      continue
    }
    if (!entry || typeof entry.text !== "string" || entry.text.trim() === "") continue
    entries.push({
      text: entry.text,
      timestamp: typeof entry.timestamp === "string" ? entry.timestamp : "",
      app: typeof entry.app === "string" ? entry.app : ""
    })
  }
  return entries
}

// "just now", "5m ago", "3h ago", "yesterday" or "4d ago". The journal writes
// local time without an offset, which Date.parse also reads as local time.
function ago(timestamp, nowMs) {
  var then = Date.parse(timestamp)
  if (isNaN(then)) return ""
  var minutes = Math.floor((nowMs - then) / 60000)
  if (minutes < 1) return "just now"
  if (minutes < 60) return minutes + "m ago"
  var hours = Math.floor(minutes / 60)
  if (hours < 24) return hours + "h ago"
  var days = Math.floor(hours / 24)
  return days === 1 ? "yesterday" : days + "d ago"
}

// The caption under a dictation: its age and the app it went to.
function caption(entry, nowMs) {
  var parts = [ago(entry.timestamp, nowMs)]
  if (entry.app) parts.push(entry.app)
  return parts.filter(function(part) { return part !== "" }).join(" · ")
}

// The start of `text` on one line, at most `limit` characters, with the
// characters notification markup treats specially escaped: the text is what
// someone dictated, and a notification body may be read as markup.
function notificationPreview(text, limit) {
  var flat = String(text || "").replace(/\s+/g, " ").trim()
  if (flat.length > limit) flat = flat.slice(0, limit - 1).trimEnd() + "…"
  return flat.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
}
