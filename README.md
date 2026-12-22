# Claude Editor

A video editor for Windows whose timeline you and Claude edit together. You can both see every change as it happens, and when you both touch the same clip, your change wins.

## Install

You need Windows 10 or 11 (64-bit, Intel or AMD) with the [Claude desktop app](https://claude.ai/download) installed and opened at least once. Open PowerShell and run:

```powershell
irm https://raw.githubusercontent.com/ProdByRnV/Claude-Editor/main/install.ps1 | iex
```

Then quit Claude completely (right-click its icon near the clock, then Quit), open it again, and ask: **"Open the video editor."**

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
