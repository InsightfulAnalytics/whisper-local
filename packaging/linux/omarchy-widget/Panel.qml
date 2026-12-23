// Panel.qml
// Whisper Local's bar widget for Omarchy. A microphone icon opens a panel with
// the last few dictations at the top (C or Enter copies the one under the
// cursor) and the app's own tray menu below, shown in full rather than in the
// tray's narrow popup. While this widget is in the bar it stands in for the
// app's tray icon. Right-click on the icon copies the newest dictation.

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import Quickshell.Services.SystemTray
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Model.js" as Model

Panel {
  id: root
  moduleName: "whisper-local"
  ipcTarget: "whisper-local"
  manageIpc: false

  // ---- Appearance ------------------------------------------------------------

  readonly property color foreground: bar ? bar.foreground : Commons.Color.foreground
  readonly property color dim: Qt.darker(foreground, 1.55)
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family
  readonly property int menuRowHeight: Style.space(30)

  // ---- The app ---------------------------------------------------------------

  // The app's tray item. Its menu is the panel's lower half, and whether it is
  // there says whether the app is running.
  readonly property var trayItem: {
    if (!SystemTray.items || !SystemTray.items.values) return null
    var values = SystemTray.items.values
    for (var i = 0; i < values.length; i++) {
      if (values[i] && String(values[i].id) === "whisper-local") return values[i]
    }
    return null
  }
  readonly property bool running: trayItem !== null
  onTrayItemChanged: resetMenu()

  // ---- Recent dictations -----------------------------------------------------

  readonly property int recentCount: Math.max(1, Math.min(10, Number(setting("recentCount", 3)) || 3))
  readonly property string journalPath:
    (Quickshell.env("XDG_CONFIG_HOME") || (Quickshell.env("HOME") + "/.config")) + "/whisperkey/transcripts.jsonl"
  property var recent: []
  property double nowMs: Date.now()

  // The app appends a line after every dictation it delivers; read the newest
  // few again whenever the file changes. Read from the file, not the app, so
  // copying still works while the app is down or restarting.
  FileView {
    id: journal
    path: root.journalPath
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: root.recent = Model.newestEntries(text(), root.recentCount)
    onLoadFailed: root.recent = []
  }
  onRecentCountChanged: journal.reload()

  // Puts a dictation on the clipboard, says so briefly, and closes the panel
  // so the next thing to do is paste.
  function copyDictation(index) {
    var entry = recent[index]
    if (!entry || !entry.text) return
    Quickshell.execDetached(["wl-copy", "--", entry.text])
    Quickshell.execDetached(["notify-send", "--app-name=Whisper Local", "--expire-time=2000",
                             "--", "Copied", Model.notificationPreview(entry.text, 80)])
    root.close()
  }

  // ---- Menu levels -----------------------------------------------------------
  // A submenu is drawn inside this panel rather than as a platform menu, which
  // the shell cannot show. Each level keeps its own live opener: a child entry
  // belongs to its parent opener's model, so dropping the parent would empty
  // the level on screen. Same approach as Omarchy's tray.

  QsMenuOpener {
    id: rootMenu
    menu: root.trayItem ? root.trayItem.menu : null
  }

  Component {
    id: submenuOpenerComponent
    QsMenuOpener {}
  }

  property var submenuStack: []
  readonly property int submenuDepth: submenuStack.length
  readonly property string submenuTitle: submenuDepth > 0 ? submenuStack[submenuDepth - 1].title : ""
  readonly property var levelEntries: {
    var model = submenuDepth > 0 ? submenuStack[submenuDepth - 1].opener.children : rootMenu.children
    return model && model.values ? model.values : []
  }

  function enterSubmenu(entry) {
    var opener = submenuOpenerComponent.createObject(root, { menu: entry })
    if (!opener) return
    // Remember where the cursor was, so backing out lands on this entry again.
    submenuStack = submenuStack.concat([{ opener: opener, title: String(entry.text || ""), returnIndex: rowIndex }])
    rowIndex = 1  // the first entry, just past the back row
    panelFlick.contentY = 0
  }

  function leaveSubmenu() {
    if (submenuDepth === 0) return
    var stack = submenuStack.slice()
    var top = stack.pop()
    submenuStack = stack
    if (top && top.opener) top.opener.destroy()
    rowIndex = Math.max(0, Math.min(Math.max(0, stops.length - 1), top ? top.returnIndex : 0))
    panelFlick.contentY = 0
    scrollCursorIntoView()
  }

  // Clears the reactive stack before destroying anything, deepest first, so no
  // binding reads an opener that is half torn down.
  function resetMenu() {
    var openers = submenuStack
    submenuStack = []
    for (var i = openers.length - 1; i >= 0; i--) {
      if (openers[i] && openers[i].opener) openers[i].opener.destroy()
    }
    rowIndex = 0
  }

  function activateEntry(entry) {
    if (!entry || !entry.enabled || entry.isSeparator) return
    if (entry.hasChildren) {
      enterSubmenu(entry)
    } else {
      entry.triggered()
      root.close()
    }
  }

  // ---- Keyboard cursor -------------------------------------------------------
  // The rows the cursor stops on, top to bottom: on the main level the recent
  // dictations then the menu entries; in a submenu the back row then its entries.

  property int rowIndex: 0
  property bool cursorActive: false

  readonly property var stops: {
    var list = []
    if (submenuDepth === 0) {
      for (var i = 0; i < recent.length; i++) list.push({ kind: "recent", index: i })
      if (!running) list.push({ kind: "start" })
    } else {
      list.push({ kind: "back" })
    }
    for (var j = 0; j < levelEntries.length; j++) {
      var entry = levelEntries[j]
      if (entry && !entry.isSeparator && entry.enabled) list.push({ kind: "menu", entry: entry })
    }
    return list
  }
  onStopsChanged: {
    if (stops.length === 0) rowIndex = 0
    else if (rowIndex >= stops.length) rowIndex = stops.length - 1
  }
  readonly property var currentStop: cursorActive && stops.length > 0 ? stops[Math.min(rowIndex, stops.length - 1)] : null

  function cursorIsOn(kind, value) {
    var stop = currentStop
    if (!stop || stop.kind !== kind) return false
    if (kind === "recent") return stop.index === value
    if (kind === "menu") return stop.entry === value
    return true
  }

  // Hovering a row puts the cursor there, so keys and pointer never disagree.
  function setCursorOn(kind, value) {
    for (var i = 0; i < stops.length; i++) {
      var stop = stops[i]
      if (stop.kind !== kind) continue
      if ((kind === "recent" && stop.index !== value) || (kind === "menu" && stop.entry !== value)) continue
      cursorActive = true
      rowIndex = i
      return
    }
  }

  function moveCursor(dx, dy) {
    if (dx < 0 && submenuDepth > 0) { leaveSubmenu(); return }
    var stop = currentStop
    if (dx > 0 && stop && stop.kind === "menu" && stop.entry.hasChildren) { enterSubmenu(stop.entry); return }
    if (dy === 0 || stops.length === 0) return
    rowIndex = Math.max(0, Math.min(stops.length - 1, rowIndex + dy))
    scrollCursorIntoView()
  }

  function activateCursor() {
    var stop = currentStop
    if (!stop) return
    if (stop.kind === "recent") copyDictation(stop.index)
    else if (stop.kind === "back") leaveSubmenu()
    else if (stop.kind === "start") startApp()
    else activateEntry(stop.entry)
  }

  // C copies the dictation under the cursor, or the newest one when the cursor
  // is elsewhere.
  function copyFromKey() {
    var stop = currentStop
    copyDictation(stop && stop.kind === "recent" ? stop.index : 0)
  }

  function scrollCursorIntoView() {
    Qt.callLater(function() {
      var item = null
      for (var i = 0; i < cursorRows.length && !item; i++) {
        if (cursorRows[i] && cursorRows[i].hasCursor) item = cursorRows[i]
      }
      if (!item) return
      var margin = Style.space(6)
      var top = item.mapToItem(panelFlick.contentItem, 0, 0).y
      var bottom = top + item.height
      var maxY = Math.max(0, panelFlick.contentHeight - panelFlick.height)
      if (top < panelFlick.contentY + margin) panelFlick.contentY = Math.max(0, top - margin)
      else if (bottom > panelFlick.contentY + panelFlick.height - margin)
        panelFlick.contentY = Math.min(maxY, bottom + margin - panelFlick.height)
    })
  }
  // Every row that can hold the cursor registers here, for scrolling to it.
  property var cursorRows: []

  function startApp() {
    Quickshell.execDetached(["systemctl", "--user", "start", "whisper-local.service"])
    root.close()
  }

  // ---- Opening and closing ---------------------------------------------------

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  onOpenedChanged: {
    if (opened) {
      resetMenu()
      cursorActive = false
      rowIndex = 0
      nowMs = Date.now()
      panelFlick.contentY = 0
      journal.reload()
      Qt.callLater(function() { keyCatcher.forceActiveFocus() })
    } else {
      resetMenu()
    }
  }

  // Keeps "5m ago" honest while the panel stays open.
  Timer {
    interval: 30000
    repeat: true
    running: root.opened
    onTriggered: root.nowMs = Date.now()
  }

  // omarchy-shell whisper-local open|close|toggle, handy for a keybinding.
  IpcHandler {
    target: root.ipcTarget
    function open(): void { root.open() }
    function close(): void { root.close() }
    function toggle(): void { root.toggle() }
  }

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: "\u{f036c}"  // nf-md-microphone
    dimmed: !root.running

    onPressed: function(buttonCode) {
      if (buttonCode === Qt.RightButton) root.copyDictation(0)
      else root.toggle()
    }
  }

  KeyboardPanel {
    id: panel
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: keyCatcher
    // Wide enough for whole menu labels and two lines of each dictation; tall
    // enough for the whole menu, up to the screen's height.
    contentWidth: panel.fittedContentWidth(Style.space(460))
    contentHeight: panel.fittedContentHeight(column.implicitHeight)

    PanelKeyCatcher {
      id: keyCatcher
      anchors.fill: parent
      onMoveRequested: function(dx, dy) {
        if (!root.cursorActive) { root.cursorActive = true; return }
        root.moveCursor(dx, dy)
      }
      onActivateRequested: if (root.cursorActive) root.activateCursor()
      onCloseRequested: {
        if (root.submenuDepth > 0) root.leaveSubmenu()
        else root.close()
      }
      onTabRequested: function(direction) { root.switchPanel(direction) }
      onTextKey: function(t) {
        if (t.toLowerCase() === "c") root.copyFromKey()
      }

      Flickable {
        id: panelFlick
        anchors.fill: parent
        contentWidth: width
        contentHeight: column.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        flickableDirection: Flickable.VerticalFlick
        interactive: contentHeight > height
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

        Column {
          id: column
          x: Style.space(2)
          width: panelFlick.width - Style.space(4)
          spacing: Style.space(4)

          // ---- Main level: recent dictations --------------------------------

          RowLayout {
            visible: root.submenuDepth === 0
            width: parent.width
            spacing: Style.space(8)

            Text {
              Layout.leftMargin: Style.space(10)
              Layout.fillWidth: true
              textFormat: Text.PlainText
              text: "Recent"
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              font.bold: true
            }

            Text {
              Layout.rightMargin: Style.space(10)
              textFormat: Text.PlainText
              text: "C copy"
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }
          }

          Text {
            visible: root.submenuDepth === 0 && root.recent.length === 0
            x: Style.space(10)
            width: parent.width - Style.space(20)
            textFormat: Text.PlainText
            text: "No dictations yet"
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.body
          }

          Repeater {
            model: root.submenuDepth === 0 ? root.recent : []
            RecentRow {
              required property var modelData
              required property int index
              width: column.width
              entry: modelData
              entryIndex: index
            }
          }

          PanelSeparator {
            visible: root.submenuDepth === 0
            width: parent.width
            foreground: root.foreground
          }

          // ---- Not running --------------------------------------------------

          ActionRow {
            visible: root.submenuDepth === 0 && !root.running
            width: column.width
            kind: "start"
            label: "Whisper Local is not running. Start it"
          }

          // ---- Submenu header -----------------------------------------------

          ActionRow {
            visible: root.submenuDepth > 0
            width: column.width
            kind: "back"
            glyph: Commons.I18n.rightToLeft ? "›" : "‹"
            label: root.submenuTitle
            bold: true
          }

          // ---- The app's menu -----------------------------------------------

          Repeater {
            model: root.levelEntries
            MenuRow {
              required property var modelData
              width: column.width
              entry: modelData
            }
          }
        }
      }
    }
  }

  // ---- Rows --------------------------------------------------------------------

  // One recent dictation: up to two lines of its text, then when and where.
  component RecentRow: CursorSurface {
    id: recentRow
    property var entry: null
    property int entryIndex: 0

    hasCursor: root.cursorIsOn("recent", entryIndex)
    foreground: root.foreground
    implicitHeight: recentContent.implicitHeight + Style.spacing.rowPaddingX * 2
    Component.onCompleted: root.cursorRows = root.cursorRows.concat([recentRow])
    Component.onDestruction: root.cursorRows = root.cursorRows.filter(function(row) { return row !== recentRow })

    MouseArea {
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onEntered: root.setCursorOn("recent", recentRow.entryIndex)
      onClicked: root.copyDictation(recentRow.entryIndex)
    }

    ColumnLayout {
      id: recentContent
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      anchors.leftMargin: Style.space(10)
      anchors.rightMargin: Style.space(10)
      spacing: Style.space(2)

      Text {
        Layout.fillWidth: true
        textFormat: Text.PlainText
        text: recentRow.entry ? recentRow.entry.text : ""
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.body
        wrapMode: Text.WordWrap
        maximumLineCount: 2
        elide: Text.ElideRight
      }

      RowLayout {
        Layout.fillWidth: true
        spacing: Style.space(8)

        Text {
          Layout.fillWidth: true
          textFormat: Text.PlainText
          text: recentRow.entry ? Model.caption(recentRow.entry, root.nowMs) : ""
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          elide: Text.ElideRight
        }

        Text {
          textFormat: Text.PlainText
          text: "C copy"
          opacity: recentRow.hasCursor ? 1 : 0
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          font.bold: true
        }
      }
    }
  }

  // An entry of the app's own menu: a check mark when it is ticked, its whole
  // label, and a chevron when it opens a submenu. Separators draw as a line.
  component MenuRow: CursorSurface {
    id: menuRow
    property var entry: null
    readonly property bool separator: !!entry && entry.isSeparator

    hasCursor: !separator && root.cursorIsOn("menu", entry)
    foreground: root.foreground
    implicitHeight: separator ? Style.space(9) : root.menuRowHeight
    opacity: separator || (entry && entry.enabled) ? 1 : 0.45
    Component.onCompleted: root.cursorRows = root.cursorRows.concat([menuRow])
    Component.onDestruction: root.cursorRows = root.cursorRows.filter(function(row) { return row !== menuRow })

    Rectangle {
      visible: menuRow.separator
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.leftMargin: Style.space(10)
      anchors.rightMargin: Style.space(10)
      anchors.verticalCenter: parent.verticalCenter
      height: 1
      color: Commons.Color.popups.border
      opacity: 0.45
    }

    MouseArea {
      anchors.fill: parent
      enabled: !menuRow.separator && !!menuRow.entry && menuRow.entry.enabled
      hoverEnabled: true
      cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
      onEntered: root.setCursorOn("menu", menuRow.entry)
      onClicked: root.activateEntry(menuRow.entry)
    }

    RowLayout {
      visible: !menuRow.separator
      anchors.fill: parent
      anchors.leftMargin: Style.space(4)
      anchors.rightMargin: Style.space(10)
      spacing: Style.space(4)

      Text {
        Layout.preferredWidth: Style.space(20)
        horizontalAlignment: Text.AlignHCenter
        textFormat: Text.PlainText
        text: menuRow.entry && menuRow.entry.checkState === Qt.Checked ? "" : ""
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
      }

      Text {
        Layout.fillWidth: true
        textFormat: Text.PlainText
        text: menuRow.entry ? String(menuRow.entry.text || "") : ""
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.body
        elide: Text.ElideRight
      }

      Text {
        visible: !!menuRow.entry && menuRow.entry.hasChildren
        textFormat: Text.PlainText
        text: Commons.I18n.rightToLeft ? "‹" : "›"
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.body
      }
    }
  }

  // A row that does one thing: back out of a submenu, or start the app.
  component ActionRow: CursorSurface {
    id: actionRow
    property string kind: ""
    property string glyph: ""
    property string label: ""
    property bool bold: false

    hasCursor: root.cursorIsOn(kind, null)
    foreground: root.foreground
    implicitHeight: root.menuRowHeight
    Component.onCompleted: root.cursorRows = root.cursorRows.concat([actionRow])
    Component.onDestruction: root.cursorRows = root.cursorRows.filter(function(row) { return row !== actionRow })

    MouseArea {
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onEntered: root.setCursorOn(actionRow.kind, null)
      onClicked: {
        if (actionRow.kind === "back") root.leaveSubmenu()
        else if (actionRow.kind === "start") root.startApp()
      }
    }

    RowLayout {
      anchors.fill: parent
      anchors.leftMargin: Style.space(4)
      anchors.rightMargin: Style.space(10)
      spacing: Style.space(4)

      Text {
        Layout.preferredWidth: Style.space(20)
        horizontalAlignment: Text.AlignHCenter
        textFormat: Text.PlainText
        text: actionRow.glyph
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.body
      }

      Text {
        Layout.fillWidth: true
        textFormat: Text.PlainText
        text: actionRow.label
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.body
        font.bold: actionRow.bold
        elide: Text.ElideRight
      }
    }
  }
}
