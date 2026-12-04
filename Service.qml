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

  property bool settingsLoaded: false
  property string settingsDigest: ""
  property var pendingSettings: ({})
  function setSetting(name, value) {
    if (!Object.prototype.hasOwnProperty.call(defaults, name)) return
    pendingSettings[name] = value
    flushSettings()
  }

  function flushSettings() {
    if (settingsProc.running) return
    var keys = Object.keys(pendingSettings)
    if (!keys.length) return
    var name = keys[0]
    settingsProc.command = [root.bin, "settings", "set", name, String(pendingSettings[name])]
    delete pendingSettings[name]
    settingsProc.running = true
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
    if (!data || !Array.isArray(data.jobs) || !data.settings || typeof data.settings !== "object") return
    var digest = JSON.stringify(data.settings)
    if (!settingsLoaded || digest !== settingsDigest) {
      settingsDigest = digest
      settings = data.settings
      settingsLoaded = true
    }
    var next = {}
    var listed = []
    for (var i = 0; i < Math.min(data.jobs.length, 514); i++) {
      var j = data.jobs[i]
      if (!j || typeof j.id !== "string" || !/^[0-9]{8}-[0-9]{6}-[0-9a-f]{4}$/.test(j.id)) continue
      listed.push(j)
      var before = seenStates[j.id]
      if (before !== undefined && before !== j.state && (j.state === "done" || j.state === "error")) {
        flash = j.state
        flashTimer.restart()
      }
      next[j.id] = j.state
    }
    seenStates = next
    jobs = listed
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
    if (!settingsLoaded || clipboardMode === "off" || !info || typeof info.url !== "string"
        || info.url.length > 2048 || typeof info.known !== "boolean") return
    var first = !clipPrimed
    clipPrimed = true
    if (info.url === clipLink.url) return
    clipLink = info
    // The link already there when the shell started is not a new copy.
    // A link that is downloading or already saved is left alone, and auto mode starts at
    // most autoPerMinute downloads a minute, however fast links are copied.
    if (!first && clipboardMode === "auto" && info.known && info.auto === true
        && !isActive(info.url, setting("saveAs")) && !hasDownloaded(info.url, setting("saveAs"))) {
      var now = Date.now()
      autoTimes = autoTimes.filter(function(t) { return now - t < 60000 })
      if (autoTimes.length >= autoPerMinute) return
      autoTimes = autoTimes.concat([now])
      run(["get", "--auto", "--", info.url])
    }
  }

  // ---- Actions ---------------------------------------------------------------
  function run(args) { Quickshell.execDetached([root.bin].concat(args)) }

  function grab(url, saveAs) {
    // Explicit subcommand and "--": the text is a link, never a snag command or option.
    if (typeof url !== "string" || url.length > 8192) return
    var args = ["get"]
    if (saveAs) args.push("--as", saveAs)
    args.push("--", url)
    run(args)
    if (url && url === clipLink.url) dismissedUrl = url
  }
  function grabClipboard(saveAs) { run(saveAs ? ["get", "--as", saveAs] : ["get"]) }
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

  Process {
    id: settingsProc
    onExited: Qt.callLater(root.flushSettings)
  }

  Process {
    id: listProc
    command: [root.bin, "list", "--watch", "--with-settings"]
    running: root.home !== ""
    stdout: SplitParser { onRead: function(line) { root.onListing(line) } }
    onExited: restartList.start()
  }
  Timer { id: restartList; interval: 2000; onTriggered: listProc.running = true }

  Process {
    id: clipProc
    command: ["wl-paste", "--type", "text", "--watch", root.bin, "detect", "--watch-clipboard"]
    running: root.settingsLoaded && root.clipboardMode !== "off" && !restartClip.running
    stdout: SplitParser { onRead: function(line) { root.onClipboard(line) } }
    onRunningChanged: if (!running) {
      root.clipPrimed = false
      root.clipLink = root.noLink
    }
    onExited: if (root.settingsLoaded && root.clipboardMode !== "off") restartClip.start()
  }
  // Only an observed event establishes the baseline; a slow initial offer never auto-downloads.
  Timer { id: restartClip; interval: 3000 }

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
    function status(): string { return JSON.stringify({ active: root.activeCount, progress: root.progress }) }
  }
}
