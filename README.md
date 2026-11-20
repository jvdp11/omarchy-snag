# Snag

**Copy a link. Press a key. The video is in your Downloads.**

Snag is an [Omarchy](https://omarchy.org) bar plugin that saves the video or
GIF from a link to a post: a clip on X, a YouTube video, an Instagram reel, a
TikTok, a Reddit or Bluesky post, or a plain `.mp4` / `.gif` link. No browser
extensions, no sketchy download sites, no right-click-save-as that gives you a
`.webp`.

<p align="center">
  <img src="assets/panel.png" alt="The Snag panel: a link field, Video / GIF / Audio, and recent downloads with thumbnails" width="420">
</p>

## What it does

- **One shortcut.** `Super + Alt + D` downloads the link on your clipboard. A
  notification says when it's done, with *Open*, *Show in folder* and *Copy*.
- **Knows what you copied.** A dot appears on the bar icon when the clipboard
  holds a link to a post you haven't saved yet. Open the panel and the link is
  already filled in.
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

## Install

Needs `yt-dlp`, `ffmpeg` and `wl-clipboard` (all part of Omarchy) and `zenity`
for picking a folder (`omarchy pkg add zenity`).

```bash
git clone https://github.com/jvdp11/omarchy-snag.git ~/.config/omarchy/plugins/jvdp.snag
omarchy plugin enable jvdp.snag
```

Its icon, a clipboard with an arrow, shows up on the right of your bar. Then add the shortcuts to
`~/.config/hypr/bindings.lua`:

```lua
o.bind("SUPER + ALT + D", "Snag clipboard video", os.getenv("HOME") .. "/.config/omarchy/plugins/jvdp.snag/bin/snag")
o.bind("SUPER + SHIFT + ALT + D", "Snag panel", "omarchy-shell shell toggle jvdp.snag")
```

## Using it

| | |
|---|---|
| `Super + Alt + D` | Download the link on the clipboard |
| `Super + Shift + Alt + D` | Open the panel |
| Left click on the arrow | Open the panel: paste a link, pick Video / GIF / Audio, press *Snag* or Enter |
| Right click | Download the link on the clipboard |
| Middle click | Open the download folder |

While a download runs, the arrow fills up and shows the percentage.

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
| Then | After a download: nothing, copy the file, copy its path, or show it in the folder |
| Copied links | *Ignore*, *Suggest* (the dot), or *Snag right away*: every post link you copy is downloaded |
| Browser login | Use Chromium's, Brave's, Chrome's, Firefox's or Vivaldi's login for posts you only see when logged in |
| Notifications | When a download starts, finishes or fails |

## Command line

Everything the panel does, `bin/snag` does too. Link it into your `PATH` if you
like: `ln -s ~/.config/omarchy/plugins/jvdp.snag/bin/snag ~/.local/bin/snag`.

```bash
snag                              # the link on the clipboard
snag https://x.com/…/status/…     # a link
snag --as gif URL                 # video | gif | audio
snag list                         # downloads, as JSON
snag cancel | retry | open | reveal | copy ID
snag settings set quality 720
omarchy-shell jvdp.snag grab URL  # through the bar
```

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

**Privacy:** copied text is checked for a link on your machine and never stored.
Thumbnails are made from the downloaded file, so the panel loads nothing from the
internet. Browser logins are only read when you turn that on, by yt-dlp, locally.

## License

MIT

### Private download history

Snag's state, jobs, thumbnail and temporary directories use mode `0700`; job JSON files containing download URLs use `0600`. Existing state permissions are tightened when the job list is loaded or a job is written. This does not change permissions on media saved in your download folder.

Offline regression checks: `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests`. Tests use temporary state and make no downloads.
