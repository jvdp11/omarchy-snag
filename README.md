# ![Snag for Omarchy](assets/readme-banner.svg)

**Copy a link. Press a key. The video is in your Downloads.**

Snag is an [Omarchy](https://omarchy.org) bar plugin that saves the video or
GIF from a link to a post: a clip on X, a YouTube video, an Instagram reel, a
TikTok, a Reddit or Bluesky post, or a plain `.mp4` / `.gif` link. No browser
extensions, no sketchy download sites, no right-click-save-as that gives you a
`.webp`.

[Install](#install) · [Shortcuts](#using-it) · [Settings](#settings) · [Command line](#command-line)

<p align="center">
  <img src="preview.png" alt="The Snag panel: a link field, Video / GIF / Audio, and recent downloads with thumbnails" width="420">
</p>

## Features

- **One shortcut.** `Super + Alt + D` downloads the link on your clipboard. A
  notification says when it's done, with *Open*, *Show in folder* and *Copy*.
- **Knows what you copied.** In *Suggest* mode, a dot appears on the bar icon
  when the clipboard holds a link to a post you haven't saved yet. Open the
  panel and the detected link is filled in.
- **Video, GIF or audio.** Turn any clip into a proper looping GIF (sized and
  timed the way you like) or keep only the sound as MP3.
- **Plays everywhere.** By default you get H.264 MP4, so the file plays on any
  device and uploads to any chat. Prefer the original quality? One switch.
- **Straight into a chat.** Optionally put the file on the clipboard when it's
  done: paste it into Slack, Teams, Signal or a mail.
- **No duplicates.** Snag the same post twice and you get the file you already
  have.
- **Recent downloads** with thumbnails and progress: play, show in folder,
  copy, cancel, retry.
- **Posts behind a login** work with your browser's login (opt-in).
- **Looks like Omarchy.** Your theme's colours and font, keyboard friendly.

Works with everything [yt-dlp](https://github.com/yt-dlp/yt-dlp) supports:
X / Twitter, YouTube, Instagram, TikTok, Reddit, Bluesky, Threads, Facebook,
Vimeo, Twitch clips, Streamable, Imgur, Giphy, Tenor, LinkedIn, Tumblr and
[many more](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md).

## Requirements

| Needs | Ships with Omarchy |
|---|---|
| Current `yt-dlp`, `ffmpeg` (with `ffprobe`) | yes |
| `wl-clipboard` (`wl-paste`, `wl-copy`) | yes |
| `python3` | yes |
| `xdg-user-dir` (finds your Downloads folder), `xdg-open` | yes |
| `notify-send`, `gdbus` (notifications, *Show in folder*) | yes |
| `zenity` (the *Browse* button for the download folder) | no: install the `zenity` package |

## Install

```bash
omarchy plugin add https://github.com/jvdp11/omarchy-snag --enable
```

Its icon, a clipboard with an arrow, shows up on the right of your bar. Then add
the shortcuts to `~/.config/hypr/bindings.lua`:

```lua
o.bind("SUPER + ALT + D", "Snag clipboard video", os.getenv("HOME") .. "/.config/omarchy/plugins/jvdp.snag/bin/snag")
o.bind("SUPER + SHIFT + ALT + D", "Snag panel", "omarchy-shell shell toggle jvdp.snag")
```

## Using it

| | |
|---|---|
| `Super + Alt + D` | Download the link on the clipboard |
| `Super + Shift + Alt + D` | Open the panel |
| Left click on the icon | Open the panel: paste a link, pick Video / GIF / Audio, press *Snag* or Enter |
| Right click | Download the link on the clipboard |
| Middle click | Open the download folder |

While a download runs, the icon fills up and shows the percentage.

## Settings

In the panel's *Settings* tab, stored in `~/.config/omarchy/omarchy-snag.json`:

| Setting | |
|---|---|
| Save to | The download folder; empty is your Downloads folder. *Browse* to pick one |
| A folder per site | `X/`, `YouTube/`… inside it |
| Save as | What the shortcut saves: video, GIF or audio |
| Quality | Highest resolution: best, 4K, 1440, 1080 (default), 720, 480 |
| Format | *MP4* (H.264 + AAC, plays everywhere) or *Original* (VP9, AV1… whatever is best) |
| GIF width / frames | Size and frame rate of the GIFs |
| Then | After a download (`afterDownload`): nothing, copy the file, copy its path, open it, or show it in the folder |
| Copied links | *Ignore* stops monitoring and filling the panel; the explicit clipboard shortcut still works. *Suggest* shows a dot. *Snag right away* queues recognized HTTPS links on supported hosts after the first observed clipboard event. |
| Browser login | Use the login of Chromium, Brave, Chrome, Firefox, Vivaldi, Edge or Opera for posts you only see when logged in |
| Notifications | When a download starts, finishes or fails (a download stopped at a limit is always reported) |
| Limits: Stop after (`maxMinutes`) | 2, 5 (default), 15, 30 or 60 minutes per download (1 to 240 from the command line) |
| Limits: Stop at (`maxSizeMb`) | 250 MB, 500 MB, 1 GB (default), 2 GB or 4 GB per download (50 MB to 32 GB) |
| Limits: Keep free on disk (`minFreeGb`) | 1, 2 (default), 5 or 10 GB (1 to 100) |
| Limits: At the same time (`parallel`) | 1 to 4 downloads at once (default 2) |

Two settings are not in the panel, only in the JSON file or `snag settings set`:

| Key | Default | |
|---|---|---|
| `filename` | `%(title).80B [%(id)s].%(ext)s` | A yt-dlp output template; it must contain `%(ext)s` and no `/` |
| `keep` | `50` | How many downloads the list remembers (5 to 500) |

## Command line

Everything the panel does, `bin/snag` does too. The examples use `snag` as if it
were on your `PATH`; to make it so:
`ln -s ~/.config/omarchy/plugins/jvdp.snag/bin/snag ~/.local/bin/snag`.

```bash
snag                              # the link on the clipboard
snag https://x.com/…/status/…     # a link
snag --as gif URL                 # video | gif | audio
snag --force URL                  # download again even if you already have it
snag detect "text with a link"    # what kind of link it is, as JSON
snag list [--watch]               # downloads, as JSON
snag cancel | retry | open | reveal | copy ID
snag copy --path ID               # copy the file's path instead of the file
snag reveal --folder              # open the download folder
snag remove [--delete] ID         # forget a download; --delete removes the file too
snag clear                        # forget finished downloads (files stay)
snag settings [get [KEY] | set KEY VALUE]
snag settings set quality 720
snag version
```

Through the bar (`omarchy-shell jvdp.snag <method>`):

| Method | |
|---|---|
| `grab URL` | Download a link |
| `grabAs URL KIND` | Same, as `video`, `gif` or `audio` |
| `grabClipboard` | Download the link on the clipboard |
| `openFolder` | Open the download folder |
| `status` | Active download count and progress, as JSON |

`snag remove --delete` deletes a saved file only if it still matches the file
Snag published. Jobs recorded by versions without file identity tracking can
still be forgotten, but their files must be deleted manually.

## When a download fails

Snag tells you why in plain words: no video in the post, deleted, needs a login,
rate limited. Sites change often, and the fix is usually a newer yt-dlp:
`omarchy update`. For posts that need a login, pick your browser under
*Settings → Browser login*.

## How it works

`snag URL` writes a small job file to `~/.local/state/omarchy-snag/jobs/` and
starts a background process for it, which runs yt-dlp (and ffmpeg for GIFs and
thumbnails) and keeps the job file up to date. The bar only watches those files,
so downloads carry on when the shell restarts.

Downloads have limits, set under *Settings → Limits*: each one stops after
5 minutes, at 1 GB, or when the disk has less than 2 GB free, and two run at a
time while up to ten more wait their turn (past that, a new link is turned
away). A download that reaches a limit is stopped, its partial file removed, and
a notification says which limit it hit, with buttons to open the settings or
retry. A GIF is made from at most the first 60 seconds of the video, and all
the GIFs from one link stay under 100 MB together. The ffmpeg runs Snag starts
itself (GIFs, thumbnails) are limited to 2 GB of memory, and everything a
download starts stops with it: a canceled or stopped download leaves no partial
files and no processes behind.

## Privacy

Copied text is checked for a link on your machine. Only URLs queued for download
are kept in history, not the surrounding clipboard text. Snag skips offers
marked sensitive by the clipboard provider. Notifications and IPC status do not
include clipboard URLs. Thumbnails are made from local media; GIF conversion and
thumbnail probing don't open network inputs themselves. Downloads still use
yt-dlp, and browser cookies are used only if you opt in to a browser login.

Snag's state and staging folders are `0700`. Settings, job files (which hold
download URLs) and thumbnails are written as `0600`. Existing history and
thumbnail permissions are tightened when the job list is loaded or a job is
created. The permission migration does not change saved media.

## Troubleshooting

- **The shortcut does nothing.** Check the bindings in
  `~/.config/hypr/bindings.lua` and that the plugin is enabled.
- **"yt-dlp is not installed".** Install the `yt-dlp` package; Omarchy normally ships it.
- **Browse does nothing.** It needs the `zenity` package installed.
- **No notifications.** They need a notification daemon and `notify-send`, and
  *Notifications* on in the settings.

## Remove

```bash
omarchy plugin remove jvdp.snag
rm -r ~/.local/state/omarchy-snag        # jobs, thumbnails, temporary files
rm ~/.config/omarchy/omarchy-snag.json   # settings
rm ~/.local/bin/snag                     # only if you made the symlink
```

Also delete the two `o.bind(...)` lines for Snag from
`~/.config/hypr/bindings.lua`. Downloaded files stay in your download folder.

## Develop

Clone the repo anywhere and run the tests from its folder. They use temporary
state and make no downloads.

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests
```

## License

MIT, see [LICENSE](LICENSE).
