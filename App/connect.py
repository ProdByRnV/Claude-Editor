"""Adds Claude Editor to the Claude app (and Claude Code, if present) on this computer.
python connect.py            connect
python connect.py --remove   disconnect"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

NAME = "claude-editor"
SERVER = {"command": sys.executable, "args": [str(Path(__file__).resolve().parent / "mcp_server.py")]}


def app_folders():
    """The Claude app keeps its settings in a different place depending on how it was installed."""
    found = []
    if os.name == "nt":
        packages = Path(os.environ["LOCALAPPDATA"]) / "Packages"
        if packages.is_dir():
            for p in sorted(packages.iterdir()):
                if p.name.startswith(("Claude_", "Anthropic.Claude")) and p.is_dir():
                    found.append(p / "LocalCache" / "Roaming" / "Claude")
        normal = Path(os.environ["APPDATA"]) / "Claude"
    elif sys.platform == "darwin":
        normal = Path.home() / "Library" / "Application Support" / "Claude"
    else:
        normal = Path.home() / ".config" / "Claude"
    if normal.is_dir():
        found.append(normal)
    return found


def update(folder, remove):
    path = folder / "claude_desktop_config.json"
    data = {}
    if path.exists() and path.stat().st_size:
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except ValueError:
            data = None
        if not isinstance(data, dict) or not isinstance(data.get("mcpServers", {}), dict):
            print(f"  Left alone, because its settings file isn't valid JSON: {path}")
            return False
    servers = data.setdefault("mcpServers", {})
    if servers.get(NAME) == (None if remove else SERVER):
        return True
    if remove:
        servers.pop(NAME)
    else:
        servers[NAME] = SERVER
    folder.mkdir(parents=True, exist_ok=True)
    if path.exists():
        shutil.copy2(path, str(path) + ".before-claude-editor")
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf8")
    os.replace(tmp, path)
    return True


def claude_code(remove):
    exe = shutil.which("claude")
    if not exe or "windowsapps" in exe.lower():     # that one opens the desktop app, not Claude Code
        return False
    try:
        quiet = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "timeout": 60}
        r = subprocess.run([exe, "mcp", "remove", "--scope", "user", NAME], **quiet)
        if not remove:
            r = subprocess.run([exe, "mcp", "add", "--transport", "stdio", "--scope", "user", NAME, "--", SERVER["command"], *SERVER["args"]], **quiet)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def main():
    remove = "--remove" in sys.argv
    word = "Disconnected from" if remove else "Connected to"
    done = [update(f, remove) for f in app_folders()]
    code = claude_code(remove)
    if any(done):
        print(f"  {word} the Claude app.")
    if code:
        print(f"  {word} Claude Code.")
    if not any(done) and not code and not remove:
        print("  The Claude app wasn't found. Install it, open it once, then run the same command again.")
        sys.exit(3)


if __name__ == "__main__":
    main()
