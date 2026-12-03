import QtQuick
import Quickshell
import Quickshell.Io

// Snag's state, once for all bars: the downloads (from `snag list --watch`),
// the settings and the link on the clipboard.
//
//   settings   ~/.config/omarchy/omarchy-snag.json   (shared with bin/snag)
//   downloads  ~/.local/state/omarchy-snag/jobs/      (written by bin/snag)
Item {
  id: root

  property var shell: null
  property var manifest: null
  property var barWidgetRegistry: null
  property var pluginRegistry: null

  readonly property string home: String(Quickshell.env("HOME") || "")
  readonly property string bin: decodeURIComponent(String(Qt.resolvedUrl("bin/snag")).replace(/^file:\/\//, ""))
  readonly property string settingsPath: home + "/.config/omarchy/omarchy-snag.json"

  // ---- Settings (keep in sync with DEFAULTS in bin/snag) -------------------
  readonly property var defaults: ({
    folder: "", perSite: false, saveAs: "video", quality: "1080", format: "compatible",
    gifWidth: 480, gifFps: 15, clipboard: "suggest", afterDownload: "nothing",
    notify: true, cookies: "off", filename: "%(title).80B [%(id)s].%(ext)s", keep: 50,
    maxMinutes: 5, maxSizeMb: 1024, minFreeGb: 2, parallel: 2
  })
  property var settings: defaults
  property string defaultFolder: home + "/Downloads"
  readonly property string folder: settings.folder ? settings.folder : defaultFolder

  function setting(name) {
    var v = settings[name]
    return v === undefined || v === null ? defaults[name] : v
  }

  function validateSettings(raw) {
    var next = {}
    for (var k in defaults) next[k] = (raw && raw[k] !== undefined && raw[k] !== null) ? raw[k] : defaults[k]
    function pick(key, allowed) {
      if (allowed.indexOf(next[key]) < 0) next[key] = defaults[key]
    }
    pick("saveAs", ["video", "gif", "audio"])
    pick("quality", ["best", "2160", "1440", "1080", "720", "480"])
    pick("format", ["compatible", "original"])
    pick("clipboard", ["off", "suggest", "auto"])
    pick("afterDownload", ["nothing", "copy-file", "copy-path", "open", "reveal"])
    pick("cookies", ["off", "chromium", "brave", "chrome", "firefox", "vivaldi", "edge", "opera"])
    var ranges = {
      gifWidth: [120, 1280], gifFps: [5, 30], keep: [5, 500], maxMinutes: [1, 240],
      maxSizeMb: [50, 32768], minFreeGb: [1, 100], parallel: [1, 4]
    }
    for (var rk in ranges) {
      var n = parseInt(next[rk], 10)
      next[rk] = isNaN(n) ? defaults[rk] : Math.max(ranges[rk][0], Math.min(ranges[rk][1], n))
    }
    next.perSite = typeof next.perSite === "boolean" ? next.perSite : defaults.perSite
    next.notify = typeof next.notify === "boolean" ? next.notify : defaults.notify
    if (typeof next.folder !== "string") next.folder = ""
    if (typeof next.filename !== "string" || next.filename.indexOf("%(ext)s") < 0
        || next.filename.indexOf("/") >= 0 || next.filename.length > 200)
      next.filename = defaults.filename
    return next
  }

  function setSetting(name, value) {
    if (!(name in defaults)) return
    var next = {}
    for (var k in defaults) next[k] = setting(k)
    next[name] = value
    next = validateSettings(next)
    settings = next
    settingsFile.setText(JSON.stringify(next, null, 2) + "\n")
  }

  function loadSettings(text) {
    var raw = {}
    try { raw = JSON.parse(text) } catch (e) { raw = {} }
    settings = validateSettings(raw && typeof raw === "object" ? raw : {})
  }

  // ---- Downloads -------------------------------------------------------------
  property var jobs: []
  readonly property var activeJobs: jobs.filter(function(j) { return j.state === "queued" || j.state === "downloading" || j.state === "converting" })
  readonly property int activeCount: activeJobs.length
  readonly property real progress: {
    if (activeCount === 0) return 0
    var sum = 0
    for (var i = 0; i < activeJobs.length; i++) sum += Number(activeJobs[i].percent) || 0
    return sum / activeCount / 100
  }
  // Briefly true after a download finishes or fails, for the pill.
  property string flash: ""   // "" | "done" | "error"
  property var seenStates: ({})

  function onListing(line) {
    var data
    try { data = JSON.parse(line) } catch (e) { return }
    if (!data || !Array.isArray(data.jobs)) return
    var next = {}
    for (var i = 0; i < data.jobs.length; i++) {
      var j = data.jobs[i]
      var before = seenStates[j.id]
      if (before !== undefined && before !== j.state && (j.state === "done" || j.state === "error")) {
        flash = j.state
        flashTimer.restart()
      }
      next[j.id] = j.state
    }
    seenStates = next
    jobs = data.jobs
  }

  function hasDownloaded(url, saveAs) {
    var target = saveAs || setting("saveAs")
    for (var i = 0; i < jobs.length; i++)
      if (jobs[i].url === url && (!target || jobs[i].as === target) && jobs[i].state === "done" && jobs[i].exists) return true
    return false
  }

  // ---- The clipboard ---------------------------------------------------------
  readonly property var noLink: ({ url: "", site: "", kind: "none", known: false })
  property var clipLink: noLink
  property bool clipPrimed: false
  property string dismissedUrl: ""
  property var autoTimes: []
  readonly property int autoPerMinute: 5
  readonly property string clipboardMode: setting("clipboard")
  // A post link on the clipboard that hasn't been snagged yet.
  readonly property bool hasSuggestion: clipboardMode === "suggest" && clipLink.known && clipLink.url !== dismissedUrl
                                       && !hasDownloaded(clipLink.url, setting("saveAs"))
                                       && !isActive(clipLink.url, setting("saveAs"))

  function isActive(url, saveAs) {
    for (var i = 0; i < activeJobs.length; i++)
      if (activeJobs[i].url === url && (!saveAs || activeJobs[i].as === saveAs)) return true
    return false
  }

  function onClipboard(line) {
    var info
    try { info = JSON.parse(line) } catch (e) { return }
    if (!info || typeof info.url !== "string") return
    var first = !clipPrimed
    clipPrimed = true
    primeClip.stop()
    if (info.url === clipLink.url) return
    clipLink = info
    // The link already there when the shell started is not a new copy.
    // A link that is downloading or already saved is left alone, and auto mode starts at
    // most autoPerMinute downloads a minute, however fast links are copied.
    if (!first && clipboardMode === "auto" && info.known && info.auto
        && !isActive(info.url, setting("saveAs")) && !hasDownloaded(info.url, setting("saveAs"))) {
      var now = Date.now()
      autoTimes = autoTimes.filter(function(t) { return now - t < 60000 })
      if (autoTimes.length >= autoPerMinute) return
      autoTimes = autoTimes.concat([now])
      grab(info.url, "")
    }
  }

  // ---- Actions ---------------------------------------------------------------
  function run(args) { Quickshell.execDetached([root.bin].concat(args)) }

  function grab(url, saveAs) {
    // Explicit subcommand and "--": the text is a link, never a snag command or option.
    var args = ["get"]
    if (saveAs) args.push("--as", saveAs)
    if (url) args.push("--", url)
    run(args)
    if (url && url === clipLink.url) dismissedUrl = url
  }
  function grabClipboard(saveAs) { grab("", saveAs) }
  function dismissSuggestion() { dismissedUrl = clipLink.url }
  function cancel(id) { run(["cancel", id]) }
  function retry(id) { run(["retry", id]) }
  function remove(id, deleteFile) { run(deleteFile ? ["remove", id, "--delete"] : ["remove", id]) }
  function openFile(id) { run(["open", id]) }
  function reveal(id) { run(["reveal", id]) }
  function copyFile(id) { run(["copy", id]) }
  function copyPath(id) { run(["copy", id, "--path"]) }
  function openFolder() { run(["reveal", "--folder"]) }
  function clearFinished() { run(["clear"]) }

  // ---- Processes -------------------------------------------------------------
  property string ytdlpVersion: ""

  FileView {
    id: settingsFile
    path: root.settingsPath
    printErrors: false
    atomicWrites: true
    watchChanges: true
    onLoaded: root.loadSettings(text())
    onLoadFailed: root.loadSettings("")
    onFileChanged: reload()
  }

  Process {
    id: listProc
    command: [root.bin, "list", "--watch"]
    running: root.home !== ""
    stdout: SplitParser { onRead: function(line) { root.onListing(line) } }
    onExited: restartList.start()
  }
  Timer { id: restartList; interval: 2000; onTriggered: listProc.running = true }

  Process {
    id: clipProc
    command: ["wl-paste", "--type", "text", "--watch", root.bin, "detect", "--stdin"]
    running: root.clipboardMode !== "off"
    stdout: SplitParser { onRead: function(line) { root.onClipboard(line) } }
    onRunningChanged: {
      if (running) primeClip.restart()
      else { primeClip.stop(); root.clipPrimed = false; root.clipLink = root.noLink }
    }
    onExited: if (root.clipboardMode !== "off") restartClip.start()
  }
  // When the clipboard is empty or non-text at startup, wl-paste emits nothing until the
  // user actually copies text; prime after a moment so that first copy is not ignored.
  Timer { id: primeClip; interval: 800; running: clipProc.running; onTriggered: root.clipPrimed = true }
  Timer { id: restartClip; interval: 3000; onTriggered: clipProc.running = root.clipboardMode !== "off" }

  Process {
    id: folderProc
    command: ["xdg-user-dir", "DOWNLOAD"]
    running: true
    stdout: StdioCollector {
      onStreamFinished: {
        var d = String(text).trim()
        if (d !== "" && d !== root.home) root.defaultFolder = d
      }
    }
  }

  Process {
    id: versionProc
    command: [root.bin, "version"]
    running: true
    stdout: StdioCollector {
      onStreamFinished: {
        try { root.ytdlpVersion = JSON.parse(text).ytdlp || "" } catch (e) { root.ytdlpVersion = "" }
      }
    }
  }

  Timer { id: flashTimer; interval: 2500; onTriggered: root.flash = "" }

  // The panel opens on Settings, where the limits are (from the "stopped at a limit" notification).
  signal limitsRequested()

  // omarchy-shell jvdp.snag <method> [args]
  IpcHandler {
    target: "jvdp.snag"

    function grab(url: string): void { root.grab(url, "") }
    function grabAs(url: string, saveAs: string): void { root.grab(url, saveAs) }
    function grabClipboard(): void { root.grabClipboard("") }
    function openFolder(): void { root.openFolder() }
    function showLimits(): void { root.limitsRequested() }
    function status(): string {
      return JSON.stringify({ active: root.activeCount, progress: root.progress, clipboard: root.clipLink, folder: root.folder })
    }
  }
}
