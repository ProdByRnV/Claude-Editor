# Claude Editor

A video editor for Windows whose timeline you and Claude edit together. You can both see every change as it happens, and when you both touch the same clip, your change wins.

## Install

You need Windows 10 or 11 (64-bit, Intel or AMD). To use it from the Claude app, first have the [Claude desktop app](https://claude.ai/download) installed and opened once. Open PowerShell and run:

```powershell
irm https://raw.githubusercontent.com/ProdByRnV/Claude-Editor/main/install.ps1 | iex
```

You can chat with Claude inside the editor: open **Start Editor** and follow the panel on the right.

To use the Claude app as well, quit it completely (right-click its icon near the clock, then Quit), open it again and ask: **"Open the video editor."**

The command:

1. finds Python 3.10 or newer, or installs Python 3.13 for your account with winget
2. creates a `Claude Editor` folder on your Desktop
3. downloads FFmpeg and checks its fingerprint
4. adds the editor to the Claude app's settings, and to Claude Code if you have it. Your other settings are kept, and a backup is saved next to the file.

Run the same command again to update. Your footage and projects are kept.

## Use

| Folder | What goes in it |
|---|---|
| `Source` | Video, audio and images to edit |
| `References` | Things Claude should look at but never put in the video |
| `Output` | Finished videos |

Open the editor with **Start Editor** in that folder, or ask Claude to open it. Keep its small black window open while you work.

Your clips are marked yellow and Claude's orange, and each of you has a separate undo. Lock a clip to stop Claude changing it.

| Key | Action |
|---|---|
| Space | Play or pause |
| S | Split at the playhead |
| Delete, Shift+Delete | Delete, or delete and close the gap |
| C | Add a caption |
| Ctrl+Z, Ctrl+Y | Undo or redo your edits |
| Ctrl+Alt+Z, Ctrl+Alt+Y | Undo or redo Claude's edits |
| Left, Right (with Shift) | Move one frame (one second) |

Automatic captions are optional. Turn them on in the Captions tab, which downloads roughly 1 GB.

## What Claude can do with your footage

- **Finish shots:** match colour between clips, steady handheld footage, smooth slow motion, slow zooms.
- **Choose shots:** every video is scored for sharpness and camera movement, so blurry moments are left out.
- **Design:** animated titles, frames, panels and end cards made for each video. They sit on the timeline like clips. Fill in **Brand** once and they use your name, colours and logo.
- **Cut to music** you add to `Source`. Claude never makes music.
- **Check its work:** it looks at the finished frames and reviews the edit for weak spots before calling it done.

Finishing runs in the background and takes a few minutes for a 20-second video. The first start downloads the picture tools (about 60 MB: NumPy and OpenCV). Designs are drawn in a sealed browser window with no internet or file access.

Fonts in `App/fonts` are open source; their licences are in the same folder.

## Chat in the editor

The panel on the right lets you talk to Claude without the Claude app open. It runs [Claude Code](https://claude.com/claude-code), made by Anthropic, in the background. The panel offers to install it and sign you in the first time. You need a paid Claude plan or an Anthropic API account, and chatting counts towards your own usage.

Claude knows which clips are selected and where the playhead is. In this panel it can only use the editor: it can't open other files, run commands or browse the web. Each project keeps its own conversation. **Stop** ends what Claude is doing and leaves finished edits in place.

This project is independent and isn't made or endorsed by Anthropic.

## Instagram reels as references

Paste a link to a public reel in the **References** tab, or give it to Claude in the chat. The editor plays the reel once, silently, in a hidden Edge or Chrome window, signed out, using Instagram's own embed page. It keeps up to 40 small stills plus notes on cuts, shot lengths and rhythm, usually 1 to 2 MB or less. The video itself is never saved.

Private reels, and reels whose owner has turned off embedding, can't be watched. Instagram may limit automated viewing, so use this for the occasional reference, and follow [Instagram's terms](https://help.instagram.com/581066165581870). References are for style only: don't reuse someone else's footage or music.

## Privacy

The editor runs on your computer and only answers to your computer. Footage isn't uploaded by the editor. When Claude looks at your project, it receives the frames, transcripts and file names it asks for.

## If Claude can't see the editor

- Quit Claude from the icon near the clock. Closing its window isn't enough.
- Run the install command again.
- Check that `claude-editor` is listed under Settings > Developer in the Claude app.

## Remove

```powershell
py -3 "$([Environment]::GetFolderPath('Desktop'))\Claude Editor\App\connect.py" --remove
```

Then delete the `Claude Editor` folder. That deletes your projects and anything in `Source`, `References` and `Output` too, so move what you want to keep first.
