// model.test.js
// Tests the bar widget's pure helpers (../Model.js). Model.js is QML JavaScript
// (`.pragma library`, no exports), so it is loaded into a sandbox with that line
// removed. Run: node --test packaging/linux/omarchy-widget/tests/

const { test } = require("node:test")
const assert = require("node:assert/strict")
const fs = require("node:fs")
const path = require("node:path")
const vm = require("node:vm")

const source = fs.readFileSync(path.join(__dirname, "..", "Model.js"), "utf8")
const Model = {}
vm.runInNewContext(source.replace(".pragma library", ""), Model)

const line = (fields) => JSON.stringify(fields)
// Arrays made inside the sandbox have its own Array prototype, which strict
// deep equality rejects; copy them into this realm first.
const texts = (entries) => Array.from(entries, (e) => e.text)

test("newest entries come newest first, capped at the count", () => {
  const journal = [
    line({ timestamp: "2026-11-23T10:00:00", text: "one", app: "foot" }),
    line({ timestamp: "2026-11-23T11:00:00", text: "two", app: "code" }),
    line({ timestamp: "2026-11-23T12:00:00", text: "three", app: "chrome" }),
    line({ timestamp: "2026-11-23T13:00:00", text: "four", app: "foot" }),
    ""
  ].join("\n")
  const entries = Model.newestEntries(journal, 3)
  assert.deepEqual(texts(entries), ["four", "three", "two"])
  assert.equal(entries[0].app, "foot")
  assert.equal(entries[0].timestamp, "2026-11-23T13:00:00")
})

test("malformed, empty and text-less lines are skipped", () => {
  const journal = [
    line({ timestamp: "2026-11-23T10:00:00", text: "kept" }),
    "{not json",
    line({ timestamp: "2026-11-23T11:00:00", text: "   " }),
    line({ timestamp: "2026-11-23T12:00:00" }),
    ""
  ].join("\n")
  const entries = Model.newestEntries(journal, 3)
  assert.deepEqual(texts(entries), ["kept"])
  assert.equal(entries[0].app, "")
})

test("an empty or missing journal gives no entries", () => {
  assert.equal(Model.newestEntries("", 3).length, 0)
  assert.equal(Model.newestEntries(undefined, 3).length, 0)
})

test("ages read as people say them", () => {
  const now = Date.parse("2026-11-23T13:00:00")
  assert.equal(Model.ago("2026-11-23T12:59:40", now), "just now")
  assert.equal(Model.ago("2026-11-23T12:55:00", now), "5m ago")
  assert.equal(Model.ago("2026-11-23T10:00:00", now), "3h ago")
  assert.equal(Model.ago("2026-11-22T12:00:00", now), "yesterday")
  assert.equal(Model.ago("2026-11-19T12:00:00", now), "4d ago")
  assert.equal(Model.ago("not a time", now), "")
})

test("the caption joins age and app, leaving out what is missing", () => {
  const now = Date.parse("2026-11-23T13:00:00")
  assert.equal(Model.caption({ timestamp: "2026-11-23T12:55:00", app: "foot" }, now), "5m ago · foot")
  assert.equal(Model.caption({ timestamp: "2026-11-23T12:55:00", app: "" }, now), "5m ago")
  assert.equal(Model.caption({ timestamp: "", app: "foot" }, now), "foot")
})

test("the notification preview is one line, shortened and markup-safe", () => {
  assert.equal(Model.notificationPreview("a\n  b", 80), "a b")
  assert.equal(Model.notificationPreview("x".repeat(100), 10), "x".repeat(9) + "…")
  assert.equal(Model.notificationPreview('<img src="https://example.invalid/t"> & co', 80),
    '&lt;img src="https://example.invalid/t"&gt; &amp; co')
})
