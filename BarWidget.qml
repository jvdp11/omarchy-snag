import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// Snag bar pill + panel. State lives in Service.qml.
//   left = panel · right = snag the clipboard link · middle = open the download folder
Panel {
  id: root
  moduleName: "jvdp.snag"

  readonly property var svc: bar && bar.shell && bar.shell.serviceFor ? bar.shell.serviceFor("jvdp.snag") : null
  // Panel content takes the theme's text colour; barForeground (dark over a
  // light wallpaper on a transparent bar) is only for the pill in the bar.
  readonly property color fg: bar ? bar.foreground : Commons.Color.foreground
  readonly property color accentColor: Commons.Color.accent
  readonly property color urgentColor: bar && bar.urgent ? bar.urgent : Commons.Color.urgent
  readonly property color dim: Qt.darker(fg, 1.4)
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family
  readonly property bool busy: !!svc && svc.activeCount > 0
  readonly property bool suggesting: !!svc && svc.hasSuggestion

  readonly property var glyph: ({
    download: String.fromCodePoint(0xF01DA),
    // The bar icon: a clipboard with an arrow, "grab what's on the clipboard".
    // The plain download arrow read as "updates available" next to Omarchy's own icons.
    bar: String.fromCodePoint(0xF0C56),
    folder: String.fromCodePoint(0xF024B),
    play: String.fromCodePoint(0xF040A),
    copy: String.fromCodePoint(0xF018F),
    trash: String.fromCodePoint(0xF01B4),
    broom: String.fromCodePoint(0xF00E2),
    close: String.fromCodePoint(0xF0156),
    retry: String.fromCodePoint(0xF0450),
    check: String.fromCodePoint(0xF012C),
    alert: String.fromCodePoint(0xF0026),
    music: String.fromCodePoint(0xF0386),
    video: String.fromCodePoint(0xF0567),
    image: String.fromCodePoint(0xF02E9),
    paste: String.fromCodePoint(0xF0192),
    link: String.fromCodePoint(0xF0337)
  })

  readonly property var saveAsOptions: [
    { value: "video", label: "Video" },
    { value: "gif", label: "GIF" },
    { value: "audio", label: "Audio" }
  ]

  property string tab: "snag"
  property string openTab: ""  // the tab the next open lands on, instead of Snag
  property string saveAs: "video"
  property string fieldUrl: ""
  property var fieldInfo: ({ url: "", site: "", kind: "none", known: false })
  property string detectedFor: ""
  property bool detectAgain: false
  property string prefilled: ""

  function kindLabel(info) {
    if (!info || !info.url) return ""
    var site = info.site || ""
    if (svc && svc.isActive(info.url, root.saveAs)) return site + " · downloading now"
    if (svc && svc.hasDownloaded(info.url, root.saveAs)) return site + " · already snagged"
    switch (info.kind) {
    case "post": return site + (["YouTube", "Vimeo", "Twitch", "Dailymotion", "Kick", "Streamable"].indexOf(site) >= 0 ? " video" : " post")
    case "gif": return "GIF file · " + site
    case "file": return "Media file · " + site
    case "page": return site + " · no post found in the link, will try anyway"
    }
    return ""
  }

  function tooltip() {
    if (!svc) return "Snag"
    if (busy) return "Snagging " + svc.activeCount + (svc.activeCount === 1 ? " download" : " downloads") + " · " + Math.round(svc.progress * 100) + "%"
    if (suggesting) return "Right-click to snag the link on the clipboard"
    return "Snag a video from a link · right-click: the link on the clipboard"
  }

  function snagField() {
    if (!svc) return
    // The field itself, not the debounced detect result, which can lag a fresh paste.
    var url = fieldUrl.trim()
    if (!url) return
    svc.grab(url, saveAs)
    fieldUrl = ""
    fieldInfo = ({ url: "", site: "", kind: "none", known: false })
    detectedFor = ""
    detectAgain = false
    prefilled = ""
  }

  // On open: the clipboard link goes in the field, unless you typed something.
  onOpenedChanged: {
    if (!opened || !svc) return
    saveAs = svc.setting("saveAs")
    tab = openTab || "snag"
    openTab = ""
    if (fieldUrl === "" || fieldUrl === prefilled) {
      prefilled = svc.clipboardMode !== "off" && svc.clipLink.known ? svc.clipLink.url : ""
      fieldUrl = prefilled
    }
  }

  onFieldUrlChanged: detectTimer.restart()

  Connections {
    target: root.svc
    function onLimitsRequested() {
      if (root.opened) { root.tab = "settings"; return }
      root.openTab = "settings"
      root.open()
    }
    function onClipboardModeChanged() {
      if (root.svc.clipboardMode === "off" && root.prefilled && root.fieldUrl === root.prefilled) {
        root.prefilled = ""
        root.fieldUrl = ""
      }
    }
  }

  Timer {
    id: detectTimer
    interval: 120
    onTriggered: {
      if (root.fieldUrl.trim() === "") {
        root.detectAgain = false
        root.detectedFor = ""
        root.fieldInfo = ({ url: "", site: "", kind: "none", known: false })
        return
      }
      if (detectProc.running) { root.detectAgain = true; return }
      root.detectedFor = root.fieldUrl
      detectProc.command = [root.svc ? root.svc.bin : "snag", "detect", "--", root.fieldUrl]
      detectProc.running = true
    }
  }
  Process {
    id: detectProc
    stdout: StdioCollector {
      onStreamFinished: {
        if (root.fieldUrl !== root.detectedFor) return
        try { root.fieldInfo = JSON.parse(text) } catch (e) {}
      }
    }
    onExited: if (root.detectAgain) { root.detectAgain = false; detectTimer.restart() }
  }
  Process {
    id: browseProc
    stdout: StdioCollector {
      onStreamFinished: {
        var d = String(text).trim()
        if (d !== "" && root.svc) root.svc.setSetting("folder", d)
      }
    }
  }

  function browseFolder() {
    if (!svc) return
    browseProc.command = ["zenity", "--file-selection", "--directory", "--title=Snag: save downloads to", "--filename=" + svc.folder + "/"]
    browseProc.running = true
  }

  function prettyPath(p) {
    p = typeof p === "string" ? p : ""
    var h = svc ? svc.home : ""
    return h && (p === h || p.indexOf(h + "/") === 0) ? "~" + p.slice(h.length) : p
  }

  function humanSize(n) {
    n = Number(n) || 0
    if (n < 1024 * 1024) return Math.max(1, Math.round(n / 1024)) + " KB"
    if (n < 1024 * 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + " MB"
    return (n / 1024 / 1024 / 1024).toFixed(2) + " GB"
  }

  function ago(t) {
    var s = Math.max(0, Date.now() / 1000 - (Number(t) || 0))
    if (s < 60) return "just now"
    if (s < 3600) return Math.floor(s / 60) + "m ago"
    if (s < 86400) return Math.floor(s / 3600) + "h ago"
    return Math.floor(s / 86400) + "d ago"
  }

  function jobMeta(j) {
    switch (j.state) {
    case "queued": return "Waiting…"
    case "downloading": {
      var parts = [Math.round(j.percent) + "%"]
      if (j.speed) parts.push(j.speed)
      if (j.eta) parts.push(j.eta + " left")
      return parts.join(" · ")
    }
    case "converting": return "Making the GIF…"
    case "error": return j.error || "Failed"
    case "canceled": return "Canceled"
    }
    var bits = []
    if (j.site) bits.push(j.site)
    bits.push(j.as === "gif" ? "GIF" : (j.as === "audio" ? "Audio" : "Video"))
    if (j.size) bits.push(humanSize(j.size))
    if (!j.exists) bits.push("file moved, changed or deleted")
    else bits.push(ago(j.finished))
    return bits.join(" · ")
  }

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: ""
    hasVisualContent: true
    active: root.busy || root.suggesting
    tooltipText: root.opened ? "" : root.tooltip()
    fixedWidth: vertical ? -1 : pill.implicitWidth + Style.spaceReal(horizontalMargin) * 2
    horizontalMargin: 7

    onPressed: function(b) {
      if (!root.svc) return
      if (b === Qt.RightButton) root.svc.grabClipboard("")
      else if (b === Qt.MiddleButton) root.svc.openFolder()
      else root.toggle()
    }

    Row {
      id: pill
      anchors.centerIn: parent
      spacing: Style.space(5)

      // Sized like Omarchy's own bar icons: OpticalGlyph scales the glyph's ink,
      // not its font box, to the bar's icon size, so no icon looks smaller for
      // the empty space inside its glyph.
      Item {
        id: iconBox
        anchors.verticalCenter: parent.verticalCenter
        width: Style.bar.iconCanvas
        height: Style.bar.iconCanvas
        readonly property string current: root.svc && root.svc.flash === "done" ? root.glyph.check
            : root.svc && root.svc.flash === "error" ? root.glyph.alert
            : root.glyph.bar

        OpticalGlyph {
          id: icon
          anchors.fill: parent
          text: iconBox.current
          fontFamily: button.fontFamily
          fontSize: Style.bar.iconFont
          paintedSize: Style.bar.iconSize
          color: root.busy || root.suggesting || (root.svc && root.svc.flash) ? root.urgentColor : root.barForeground
        }

        // Progress fills the icon from the bottom while downloading.
        Item {
          visible: root.busy
          anchors.bottom: parent.bottom
          width: parent.width
          height: parent.height * (root.svc ? root.svc.progress : 0)
          clip: true
          OpticalGlyph {
            anchors.bottom: parent.bottom
            width: iconBox.width
            height: iconBox.height
            text: root.glyph.bar
            fontFamily: button.fontFamily
            fontSize: Style.bar.iconFont
            paintedSize: Style.bar.iconSize
            color: root.accentColor
          }
        }

        // A post link on the clipboard: a small dot.
        Rectangle {
          visible: root.suggesting && !root.busy
          width: Style.space(5)
          height: width
          radius: width / 2
          color: root.urgentColor
          anchors.right: parent.right
          anchors.top: parent.top
          anchors.rightMargin: -width / 2
        }
      }

      Text {
        visible: root.busy && !button.vertical
        anchors.verticalCenter: parent.verticalCenter
        textFormat: Text.PlainText
        text: root.svc ? Math.round(root.svc.progress * 100) + "%" : ""
        color: root.urgentColor
        font.family: button.fontFamily
        font.pixelSize: button.fontSize
      }
    }
  }

  KeyboardPanel {
    id: panel
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: urlField
    contentWidth: panel.fittedContentWidth(Style.space(420))
    contentHeight: panel.fittedContentHeight(column.implicitHeight)

    PanelKeyCatcher {
      id: keyCatcher
      anchors.fill: parent
      onCloseRequested: root.close()
      onTabRequested: function(direction) { root.switchPanel(direction) }

      Column {
        id: column
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        spacing: Style.space(14)

        // ---------- Header ----------
        Item {
          width: parent.width
          implicitHeight: Math.max(titleCol.implicitHeight, tabs.implicitHeight)

          Column {
            id: titleCol
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            spacing: Style.space(2)
            Text {
              textFormat: Text.PlainText
              text: "Snag"
              color: root.fg
              font.family: root.fontFamily
              font.pixelSize: Style.font.title
              font.bold: true
            }
            Caption {
              text: root.busy ? ("SNAGGING " + root.svc.activeCount + " · " + Math.round(root.svc.progress * 100) + "%")
                              : "VIDEOS FROM LINKS"
            }
          }

          ButtonGroup {
            id: tabs
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            options: [{ value: "snag", label: "Snag" }, { value: "settings", label: "Settings" }]
            value: root.tab
            foreground: root.fg
            accent: root.accentColor
            fontFamily: root.fontFamily
            fontSize: Style.font.caption
            focusable: false
            onChanged: function(v) { root.tab = v }
          }
        }

        // =====================================================================
        // Snag
        Column {
          visible: root.tab === "snag"
          width: parent.width
          spacing: Style.space(14)

          Column {
            width: parent.width
            spacing: Style.space(6)

            TextField {
              id: urlField
              width: parent.width
              maximumLength: 8192
              placeholderText: "Paste a link to a post or video"
              text: root.fieldUrl
              foreground: root.fg
              accent: root.accentColor
              font.family: root.fontFamily
              font.pixelSize: Style.font.body
              onTextChanged: root.fieldUrl = text
              onAccepted: root.snagField()
              Keys.onEscapePressed: root.close()
            }

            Caption {
              width: parent.width
              visible: text !== ""
              elide: Text.ElideRight
              font.bold: false
              font.letterSpacing: 0
              text: root.fieldUrl.trim() === "" ? ""
                  : root.fieldInfo.url ? root.kindLabel(root.fieldInfo)
                  : "That isn't a link"
              color: root.fieldInfo.url && root.fieldInfo.known ? root.fg : root.dim
            }
          }

          Item {
            width: parent.width
            implicitHeight: Math.max(asGroup.implicitHeight, snagButton.implicitHeight)

            ButtonGroup {
              id: asGroup
              anchors.left: parent.left
              anchors.verticalCenter: parent.verticalCenter
              options: root.saveAsOptions
              value: root.saveAs
              foreground: root.fg
              accent: root.accentColor
              fontFamily: root.fontFamily
              fontSize: Style.font.bodySmall
              focusable: false
              onChanged: function(v) { root.saveAs = v }
            }

            Button {
              id: snagButton
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              iconText: root.glyph.download
              text: "Snag"
              bordered: true
              active: root.fieldInfo.url !== ""
              enabled: root.fieldInfo.url !== ""
              opacity: enabled ? 1 : 0.45
              foreground: root.fg
              accent: root.accentColor
              fontFamily: root.fontFamily
              fontSize: Style.font.body
              horizontalPadding: Style.space(16)
              tooltipText: "Enter"
              onClicked: root.snagField()
            }
          }

          PanelSeparator { foreground: root.fg }

          // ---------- Recent ----------
          Column {
            width: parent.width
            spacing: Style.space(8)

            Item {
              width: parent.width
              implicitHeight: Math.max(recentHeader.implicitHeight, recentActions.implicitHeight)

              PanelSectionHeader {
                id: recentHeader
                anchors.left: parent.left
                anchors.verticalCenter: parent.verticalCenter
                text: "RECENT"
                foreground: root.fg
                fontFamily: root.fontFamily
              }

              Row {
                id: recentActions
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                spacing: Style.space(2)
                PanelActionButton {
                  iconText: root.glyph.folder
                  tooltipText: "Open the download folder"
                  foreground: root.fg
                  fontFamily: root.fontFamily
                  onClicked: if (root.svc) root.svc.openFolder()
                }
                PanelActionButton {
                  visible: !!root.svc && root.svc.jobs.some(function(j) { return j.state !== "queued" && j.state !== "downloading" && j.state !== "converting" })
                  iconText: root.glyph.broom
                  tooltipText: "Clear the list (files stay)"
                  foreground: root.fg
                  fontFamily: root.fontFamily
                  onClicked: if (root.svc) root.svc.clearFinished()
                }
              }
            }

            Text {
              visible: !root.svc || root.svc.jobs.length === 0
              width: parent.width
              textFormat: Text.PlainText
              wrapMode: Text.WordWrap
              text: "Copy the link to a post on X, YouTube, Instagram, TikTok, Reddit, Bluesky… "
                  + "and press Snag, right-click the bar icon, or press Super + Alt + D anywhere."
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
            }

            Flickable {
              id: jobScroll
              visible: !!root.svc && root.svc.jobs.length > 0
              width: parent.width
              height: Math.min(jobList.implicitHeight, Style.space(64) * 6)
              contentWidth: width
              contentHeight: jobList.implicitHeight
              clip: true
              boundsBehavior: Flickable.StopAtBounds
              interactive: contentHeight > height

              Column {
                id: jobList
                width: jobScroll.width
                spacing: Style.space(6)
                Repeater {
                  model: root.svc ? root.svc.jobs : []
                  JobRow { required property var modelData; job: modelData; width: jobList.width }
                }
              }
            }
          }
        }

        // =====================================================================
        // Settings
        Column {
          visible: root.tab === "settings"
          width: parent.width
          spacing: Style.space(14)

          Column {
            width: parent.width
            spacing: Style.space(8)
            PanelSectionHeader { text: "SAVE TO"; foreground: root.fg; fontFamily: root.fontFamily }

            Row {
              width: parent.width
              spacing: Style.space(6)
              TextField {
                id: folderField
                width: parent.width - browseButton.width - parent.spacing
                maximumLength: 4096
                placeholderText: root.svc ? root.prettyPath(root.svc.defaultFolder) : "~/Downloads"
                text: root.svc ? root.prettyPath(root.svc.setting("folder")) : ""
                foreground: root.fg
                accent: root.accentColor
                font.family: root.fontFamily
                font.pixelSize: Style.font.bodySmall
                onEditingFinished: {
                  var t = text.trim()
                  if ((t === "~" || t.indexOf("~/") === 0) && root.svc) t = root.svc.home + t.slice(1)
                  if (root.svc && t !== root.svc.setting("folder")) root.svc.setSetting("folder", t)
                }
                Keys.onEscapePressed: root.close()
              }
              Button {
                id: browseButton
                iconText: root.glyph.folder
                text: "Browse"
                bordered: true
                foreground: root.fg
                accent: root.accentColor
                fontFamily: root.fontFamily
                fontSize: Style.font.bodySmall
                onClicked: root.browseFolder()
              }
            }

            Toggle {
              width: parent.width
              label: "A folder per site"
              description: "X, YouTube, Instagram… each in their own folder inside it"
              checked: root.svc ? root.svc.setting("perSite") : false
              foreground: root.fg
              accent: root.accentColor
              fontFamily: root.fontFamily
              onClicked: root.svc.setSetting("perSite", !root.svc.setting("perSite"))
            }
          }

          PanelSeparator { foreground: root.fg }

          Column {
            width: parent.width
            spacing: Style.space(10)
            PanelSectionHeader { text: "DOWNLOADS"; foreground: root.fg; fontFamily: root.fontFamily }

            SettingRow {
              label: "Save as"
              ButtonGroup {
                options: root.saveAsOptions
                value: root.svc ? root.svc.setting("saveAs") : "video"
                foreground: root.fg; accent: root.accentColor; fontFamily: root.fontFamily; fontSize: Style.font.caption
                focusable: false
                onChanged: function(v) { root.svc.setSetting("saveAs", v) }
              }
            }
            SettingRow {
              label: "Quality"
              ButtonGroup {
                options: [{ value: "best", label: "Best" }, { value: "2160", label: "4K" }, { value: "1440", label: "1440" },
                          { value: "1080", label: "1080" }, { value: "720", label: "720" }, { value: "480", label: "480" }]
                value: root.svc ? root.svc.setting("quality") : "1080"
                foreground: root.fg; accent: root.accentColor; fontFamily: root.fontFamily; fontSize: Style.font.caption
                focusable: false
                onChanged: function(v) { root.svc.setSetting("quality", v) }
              }
            }
            SettingRow {
              label: "Format"
              ButtonGroup {
                options: [{ value: "compatible", label: "MP4", tooltip: "H.264 MP4: plays and uploads everywhere" },
                          { value: "original", label: "Original", tooltip: "Whatever the site has best (VP9, AV1…)" }]
                value: root.svc ? root.svc.setting("format") : "compatible"
                foreground: root.fg; accent: root.accentColor; fontFamily: root.fontFamily; fontSize: Style.font.caption
                focusable: false
                onChanged: function(v) { root.svc.setSetting("format", v) }
              }
            }
            SettingRow {
              label: "GIF width"
              ButtonGroup {
                options: [{ value: "320", label: "320" }, { value: "480", label: "480" }, { value: "640", label: "640" }, { value: "800", label: "800" }]
                value: root.svc ? String(root.svc.setting("gifWidth")) : "480"
                foreground: root.fg; accent: root.accentColor; fontFamily: root.fontFamily; fontSize: Style.font.caption
                focusable: false
                onChanged: function(v) { root.svc.setSetting("gifWidth", Number(v)) }
              }
            }
            SettingRow {
              label: "GIF frames"
              ButtonGroup {
                options: [{ value: "10", label: "10 fps" }, { value: "15", label: "15" }, { value: "20", label: "20" }, { value: "25", label: "25" }]
                value: root.svc ? String(root.svc.setting("gifFps")) : "15"
                foreground: root.fg; accent: root.accentColor; fontFamily: root.fontFamily; fontSize: Style.font.caption
                focusable: false
                onChanged: function(v) { root.svc.setSetting("gifFps", Number(v)) }
              }
            }
            SettingRow {
              label: "Then"
              ButtonGroup {
                options: [{ value: "nothing", label: "Nothing" }, { value: "copy-file", label: "Copy file", tooltip: "Paste it straight into a chat or mail" },
                          { value: "copy-path", label: "Copy path" }, { value: "open", label: "Open" }, { value: "reveal", label: "Show" }]
                value: root.svc ? root.svc.setting("afterDownload") : "nothing"
                foreground: root.fg; accent: root.accentColor; fontFamily: root.fontFamily; fontSize: Style.font.caption
                focusable: false
                onChanged: function(v) { root.svc.setSetting("afterDownload", v) }
              }
            }
          }

          PanelSeparator { foreground: root.fg }

          Column {
            width: parent.width
            spacing: Style.space(10)
            PanelSectionHeader { text: "CLIPBOARD"; foreground: root.fg; fontFamily: root.fontFamily }

            SettingRow {
              label: "Copied links"
              ButtonGroup {
                options: [{ value: "off", label: "Ignore" }, { value: "suggest", label: "Suggest", tooltip: "A dot on the icon; right-click to snag" },
                          { value: "auto", label: "Snag right away" }]
                value: root.svc ? root.svc.setting("clipboard") : "suggest"
                foreground: root.fg; accent: root.accentColor; fontFamily: root.fontFamily; fontSize: Style.font.caption
                focusable: false
                onChanged: function(v) { root.svc.setSetting("clipboard", v) }
              }
            }

            SettingRow {
              label: "Browser login"
              Dropdown {
                width: Style.space(150)
                showLabel: false
                options: [{ value: "off", label: "None" }, { value: "chromium", label: "Chromium" }, { value: "brave", label: "Brave" },
                          { value: "chrome", label: "Chrome" }, { value: "firefox", label: "Firefox" }, { value: "vivaldi", label: "Vivaldi" },
                          { value: "edge", label: "Edge" }, { value: "opera", label: "Opera" }]
                value: root.svc ? root.svc.setting("cookies") : "off"
                foreground: root.fg
                accent: root.accentColor
                fontFamily: root.fontFamily
                onChanged: function(v) { root.svc.setSetting("cookies", v) }
              }
            }
            Caption {
              width: parent.width
              wrapMode: Text.WordWrap
              font.bold: false
              font.letterSpacing: 0
              text: "For posts you only see when logged in (Instagram, private or adult posts on X). Uses that browser's cookies, read on your machine."
            }

            Toggle {
              width: parent.width
              label: "Notifications"
              description: "When a download starts, finishes or fails"
              checked: root.svc ? root.svc.setting("notify") : true
              foreground: root.fg
              accent: root.accentColor
              fontFamily: root.fontFamily
              onClicked: root.svc.setSetting("notify", !root.svc.setting("notify"))
            }
          }

          PanelSeparator { foreground: root.fg }

          Column {
            width: parent.width
            spacing: Style.space(10)
            PanelSectionHeader { text: "LIMITS"; foreground: root.fg; fontFamily: root.fontFamily }

            SettingRow {
              label: "Stop after"
              ButtonGroup {
                options: [{ value: "2", label: "2 min" }, { value: "5", label: "5" }, { value: "15", label: "15" },
                          { value: "30", label: "30" }, { value: "60", label: "60" }]
                value: root.svc ? String(root.svc.setting("maxMinutes")) : "5"
                foreground: root.fg; accent: root.accentColor; fontFamily: root.fontFamily; fontSize: Style.font.caption
                focusable: false
                onChanged: function(v) { root.svc.setSetting("maxMinutes", Number(v)) }
              }
            }
            SettingRow {
              label: "Stop at"
              ButtonGroup {
                options: [{ value: "250", label: "250 MB" }, { value: "500", label: "500 MB" }, { value: "1024", label: "1 GB" },
                          { value: "2048", label: "2 GB" }, { value: "4096", label: "4 GB" }]
                value: root.svc ? String(root.svc.setting("maxSizeMb")) : "1024"
                foreground: root.fg; accent: root.accentColor; fontFamily: root.fontFamily; fontSize: Style.font.caption
                focusable: false
                onChanged: function(v) { root.svc.setSetting("maxSizeMb", Number(v)) }
              }
            }
            SettingRow {
              label: "Keep free on disk"
              ButtonGroup {
                options: [{ value: "1", label: "1 GB" }, { value: "2", label: "2 GB" }, { value: "5", label: "5 GB" }, { value: "10", label: "10 GB" }]
                value: root.svc ? String(root.svc.setting("minFreeGb")) : "2"
                foreground: root.fg; accent: root.accentColor; fontFamily: root.fontFamily; fontSize: Style.font.caption
                focusable: false
                onChanged: function(v) { root.svc.setSetting("minFreeGb", Number(v)) }
              }
            }

            SettingRow {
              label: "At the same time"
              ButtonGroup {
                options: [{ value: "1", label: "1" }, { value: "2", label: "2" }, { value: "3", label: "3" }, { value: "4", label: "4" }]
                value: root.svc ? String(root.svc.setting("parallel")) : "2"
                foreground: root.fg; accent: root.accentColor; fontFamily: root.fontFamily; fontSize: Style.font.caption
                focusable: false
                onChanged: function(v) { root.svc.setSetting("parallel", Number(v)) }
              }
            }

            Caption {
              width: parent.width
              wrapMode: Text.WordWrap
              font.bold: false
              font.letterSpacing: 0
              text: "A download that reaches a limit is stopped, its partial file removed, and you get a notification. "
                  + "Up to 10 more wait their turn; past that a new link is turned away. "
                  + "GIFs use the first 60 seconds of a video and stay under 100 MB."
            }
          }

          Caption {
            width: parent.width
            wrapMode: Text.WordWrap
            font.bold: false
            font.letterSpacing: 0
            text: (root.svc && root.svc.ytdlpVersion ? "yt-dlp " + root.svc.ytdlpVersion : "yt-dlp not found")
                + " · Super + Alt + D snags the clipboard link"
          }
        }
      }
    }
  }

  // ---------------------------------------------------------------------------

  component Caption: Text {
    textFormat: Text.PlainText
    color: root.dim
    font.family: root.fontFamily
    font.pixelSize: Style.font.caption
    font.bold: true
    font.letterSpacing: 1.2
  }

  component SettingRow: Item {
    property string label: ""
    default property alias content: holder.data
    width: parent ? parent.width : 0
    implicitHeight: Math.max(labelText.implicitHeight, holder.childrenRect.height)
    Text {
      id: labelText
      anchors.left: parent.left
      anchors.verticalCenter: parent.verticalCenter
      textFormat: Text.PlainText
      text: label
      color: root.fg
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
    }
    Item {
      id: holder
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      width: childrenRect.width
      height: childrenRect.height
    }
  }

  component JobRow: Item {
    id: row
    property var job: ({})
    readonly property bool active: job.state === "queued" || job.state === "downloading" || job.state === "converting"
    readonly property bool done: job.state === "done"
    readonly property bool failed: job.state === "error" || job.state === "canceled"
    readonly property string thumbnail: typeof job.thumbUri === "string" && job.thumbUri.indexOf("file:///") === 0 ? job.thumbUri : ""
    implicitHeight: Style.space(56)

    Rectangle {
      anchors.fill: parent
      radius: Style.cornerRadius
      color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, rowMouse.containsMouse && row.done ? 0.08 : 0.04)
    }

    MouseArea {
      id: rowMouse
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: row.done && row.job.exists ? Qt.PointingHandCursor : Qt.ArrowCursor
      onClicked: if (row.done && row.job.exists) root.svc.openFile(row.job.id)
    }

    Rectangle {
      id: thumb
      anchors.left: parent.left
      anchors.leftMargin: Style.space(6)
      anchors.verticalCenter: parent.verticalCenter
      width: Style.space(76)
      height: Style.space(44)
      radius: Math.max(0, Style.cornerRadius - 2)
      color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.08)
      clip: true

      Image {
        anchors.fill: parent
        visible: status === Image.Ready
        source: row.thumbnail
        fillMode: Image.PreserveAspectCrop
        asynchronous: true
        cache: false
        sourceSize.width: 160
        sourceSize.height: 90
      }
      Text {
        anchors.centerIn: parent
        visible: !row.thumbnail
        textFormat: Text.PlainText
        text: row.job.as === "audio" ? root.glyph.music : (row.failed ? root.glyph.alert : root.glyph.video)
        color: row.failed ? root.urgentColor : root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.icon
      }
      Rectangle {
        visible: row.job.as === "gif" && !!row.thumbnail
        anchors.left: parent.left
        anchors.bottom: parent.bottom
        anchors.margins: Style.space(3)
        width: gifLabel.implicitWidth + Style.space(6)
        height: gifLabel.implicitHeight
        radius: Style.space(2)
        color: Qt.rgba(0, 0, 0, 0.6)
        Text {
          id: gifLabel
          anchors.centerIn: parent
          textFormat: Text.PlainText
          text: "GIF"
          color: "#ffffff"
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption * 0.8
          font.bold: true
        }
      }
    }

    Column {
      anchors.left: thumb.right
      anchors.leftMargin: Style.space(10)
      anchors.right: actions.left
      anchors.rightMargin: Style.space(6)
      anchors.verticalCenter: parent.verticalCenter
      spacing: Style.space(3)

      Text {
        width: parent.width
        textFormat: Text.PlainText
        text: row.job.title || row.job.url || ""
        elide: Text.ElideRight
        maximumLineCount: 1
        color: row.done && !row.job.exists ? root.dim : root.fg
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
      }

      Item {
        visible: row.active
        width: parent.width
        height: Style.space(4)
        Rectangle { anchors.fill: parent; radius: height / 2; color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.12) }
        Rectangle {
          height: parent.height
          radius: height / 2
          color: root.accentColor
          width: Math.max(height, parent.width * Math.min(1, (Number(row.job.percent) || 0) / 100))
          Behavior on width { NumberAnimation { duration: Style.duration(250); easing.type: Easing.Bezier; easing.bezierCurve: Style.easeOut } }
        }
      }

      Text {
        width: parent.width
        textFormat: Text.PlainText
        text: root.jobMeta(row.job)
        elide: Text.ElideRight
        color: row.job.state === "error" ? root.urgentColor : root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
      }
    }

    Row {
      id: actions
      anchors.right: parent.right
      anchors.rightMargin: Style.space(4)
      anchors.verticalCenter: parent.verticalCenter
      spacing: 0

      PanelActionButton {
        visible: row.active
        iconText: root.glyph.close
        tooltipText: "Cancel"
        foreground: root.fg
        fontFamily: root.fontFamily
        onClicked: root.svc.cancel(row.job.id)
      }
      PanelActionButton {
        visible: row.done && row.job.exists
        iconText: root.glyph.folder
        tooltipText: "Show in folder"
        foreground: root.fg
        fontFamily: root.fontFamily
        onClicked: root.svc.reveal(row.job.id)
      }
      PanelActionButton {
        visible: row.done && row.job.exists
        iconText: root.glyph.copy
        tooltipText: "Copy the file (paste it in a chat)"
        foreground: root.fg
        fontFamily: root.fontFamily
        onClicked: root.svc.copyFile(row.job.id)
      }
      PanelActionButton {
        visible: row.failed || (row.done && !row.job.exists)
        iconText: root.glyph.retry
        tooltipText: "Try again"
        foreground: root.fg
        fontFamily: root.fontFamily
        onClicked: root.svc.retry(row.job.id)
      }
      PanelActionButton {
        visible: !row.active
        iconText: root.glyph.trash
        tooltipText: "Remove from the list (the file stays)"
        foreground: root.fg
        fontFamily: root.fontFamily
        onClicked: root.svc.remove(row.job.id, false)
      }
    }
  }
}
