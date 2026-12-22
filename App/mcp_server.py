"""Lets the Claude app on this computer use the editor (a local MCP server, standard library only)."""
import base64
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

from claude import LinkError, ask

APP = Path(__file__).resolve().parent
ROOT = APP.parent
KNOWN = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
seen = {"project": None, "base": None}      # what this chat last saw, so later changes by the person are protected
out_lock = threading.Lock()

NUM, STR, OBJ = {"type": "number"}, {"type": "string"}, {"type": "object"}
MEDIA = {"media": {**STR, "description": "Media id from get_timeline"}}
LOOK = {"readOnlyHint": True}


def tool(name, title, text, props=None, required=(), hints=None):
    return {"name": name, "title": title, "description": text, "annotations": {"title": title, "openWorldHint": False, **(hints or {})},
            "inputSchema": {"type": "object", "properties": props or {}, "required": list(required)}}


TOOLS = [
    tool("open_editor", "Open the editor", "Open Claude Editor on this computer if it isn't already running.", hints={"destructiveHint": False}),
    tool("get_timeline", "Read the timeline", "Read the project: files in Source and References, clips, locks, canvas, export progress, and what the person "
         "changed since you last looked. Always call this before editing, and again after any refused edit.", hints=LOOK),
    tool("edit_timeline", "Edit the timeline", "Apply edits in order; the person sees each one appear. Stops at the first edit that fails. "
         "Edits to clips the person changed, is dragging or has locked are refused.",
         {"note": {**STR, "description": "A few words shown to the person, such as 'Tightening the intro'"},
          "ops": {"type": "array", "items": OBJ, "description": "List of edits, as described in the server instructions"}}, ["note", "ops"], {"destructiveHint": False}),
    tool("look_at_media", "Look at a file", "Contact sheet of a video or image, from Source or References.",
         {**MEDIA, "start": NUM, "end": NUM, "count": {**NUM, "description": "Pictures, up to 40"}}, ["media"], LOOK),
    tool("find_good_shots", "Find good shots", "Scores a video for sharpness and camera movement. `best` lists the sharpest, calmest moments (start and dur in seconds of the file; sharp and move out of 100). "
         "every_half_second is [time, sharpness, movement, brightness].", MEDIA, ["media"], LOOK),
    tool("look_at_edit", "Look at the edit", "The finished picture at one or more moments on the timeline, exactly as it will export. One time gives a full-size frame; several (up to 20) give a sheet for "
         "comparing shots and checking movement. Waits while shots are being finished.", {"times": {"type": "array", "items": NUM, "description": "Timeline seconds"}}, ["times"], LOOK),
    tool("review_edit", "Review the edit", "Finds weak spots: blurry or shaky shots, soft enlargements, repeats, gaps, text that is cut off or too small, cuts off the beat. Use it before saying an edit is done.", hints=LOOK),
    tool("get_design", "Read a design", "The HTML of a design on the timeline, so you can revise it.", {"id": STR}, ["id"], LOOK),
    tool("find_beats", "Find the beat", "Tempo and beat times, with strengths, of music or sound in Source.", MEDIA, ["media"], LOOK),
    tool("watch_reel", "Watch a reel", "Watch a public Instagram reel from its link, as a style reference. Plays it once in a hidden browser, so it takes about as long as the "
         "reel, then returns stills in order plus cut times, shot lengths and rhythm. Use only links the person gives you. Reel footage and music never go in the video.",
         {"url": STR}, ["url"], {"readOnlyHint": True, "openWorldHint": True}),
    tool("look_at_reel", "Look at a reel again", "Stills and timing notes of a reel already watched. Reels are listed in get_timeline.", {"id": STR}, ["id"], LOOK),
    tool("find_silences", "Find silences", "Silent stretches in a file, in seconds of that file.",
         {**MEDIA, "level": {**NUM, "description": "dB, default -35"}, "minimum": {**NUM, "description": "Seconds, default 0.4"}}, ["media"], LOOK),
    tool("transcribe", "Transcribe a file", "Start speech-to-text on this computer. The person must first turn on automatic captions in the Captions tab. "
         "Check speech in get_timeline until it is idle, then call get_words.", MEDIA, ["media"], {"destructiveHint": False}),
    tool("get_words", "Read a transcript", "Timed words from a transcribed file.", MEDIA, ["media"], LOOK),
    tool("make_captions", "Make captions", "Replace all captions with ones made from transcripts, following the cuts.",
         {"words_per_caption": NUM}, hints={"destructiveHint": True}),
    tool("export_video", "Export the video", "Render the finished video into the Output folder. Progress appears in get_timeline.",
         {"web_loudness": {"type": "boolean", "description": "Set to -14 LUFS, default true"}}, hints={"destructiveHint": False}),
]


def running():
    for port in range(8790, 8800):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=.5) as r:
                root = json.load(r).get("root")
                if root and Path(root).resolve() == ROOT:
                    return True
        except (OSError, ValueError):
            pass
    return False


def open_editor():
    if running():
        return {"ok": True, "note": "The editor is already open."}
    args = [sys.executable, str(APP / "server.py")]
    env = {**os.environ, "PYTHONUTF8": "1"}
    if os.name == "nt":
        for flags in (0x01000010, 0x10):        # own window, outside Claude's process group where Windows allows it
            try:
                subprocess.Popen(args, cwd=APP, env=env, creationflags=flags)
                break
            except OSError:
                continue
    else:
        subprocess.Popen(args, cwd=APP, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(40):
        time.sleep(.5)
        if running():
            time.sleep(1)
            return {"ok": True, "note": "The editor is open in the person's browser."}
    raise LinkError("The editor didn't start. Ask the person to double-click Start Editor and tell you what the window says.")


def call(name, a):
    if name == "open_editor":
        return open_editor()
    if not running():
        raise LinkError("The editor isn't open. Use open_editor first.")
    req = {"base": seen["base"], "project": seen["project"]}
    if name == "get_timeline":
        r = ask({**req, "type": "state"})
        if r.get("ok"):
            if seen["project"] != r["name"]:
                r["you_changed"] = []
            seen.update(project=r["name"], base=r["rev"])
        return r
    if name in ("edit_timeline", "make_captions") and seen["base"] is None:
        raise LinkError("Call get_timeline first.")
    if name == "edit_timeline":
        return ask({**req, "type": "do", "ops": a["ops"], "note": a["note"]})
    if name == "look_at_media":
        return ask({"type": "sheet", **{k: a.get(k) for k in ("media", "start", "end", "count")}})
    if name == "look_at_edit":
        return ask({"type": "frame", "t": a["times"]}, 900)
    if name == "review_edit":
        return ask({"type": "review"}, 900)
    if name in ("find_good_shots", "find_beats"):
        return ask({"type": {"find_good_shots": "shots", "find_beats": "beats"}[name], "media": a["media"]})
    if name == "get_design":
        return ask({"type": "design", "id": a["id"]})
    if name == "watch_reel":
        r = ask({"type": "watch_reel", "url": a["url"]})
        for _ in range(100):
            if not r.get("ok"):
                return r
            n = ask({"type": "reel", "id": r["id"]})
            if n.get("status") == "ready":
                return n
            if n.get("status") == "error":
                return {"ok": False, "error": n["note"]}
            time.sleep(1)
        return {"ok": True, "note": f"Still watching. Call look_at_reel with id {r['id']} in a minute."}
    if name == "look_at_reel":
        return ask({"type": "reel", "id": a["id"]})
    if name == "find_silences":
        return ask({"type": "silences", "media": a["media"], "level": a.get("level", -35), "minimum": a.get("minimum", .4)})
    if name == "transcribe":
        return ask({"type": "transcribe", "media": a["media"]})
    if name == "get_words":
        return ask({"type": "words", "media": a["media"]})
    if name == "make_captions":
        return ask({**req, "type": "auto_captions", "per": a.get("words_per_caption", 4)})
    if name == "export_video":
        return ask({"type": "export", "loud": a.get("web_loudness", True)})
    raise LinkError(f"Unknown tool: {name}")


def run_tool(p):
    try:
        r = call(p.get("name"), p.get("arguments") or {})
    except LinkError as e:
        r = {"ok": False, "error": str(e)}
    except KeyError as e:
        r = {"ok": False, "error": f"Missing value: {e}"}
    content = []
    if r.get("ok") and r.get("file", "").startswith("App/link/frames/"):
        pic = APP / "link" / "frames" / Path(r.pop("file")).name
        content.append({"type": "image", "mimeType": "image/jpeg", "data": base64.b64encode(pic.read_bytes()).decode()})
    if r.get("folder") == "App/data/reels" and r.get("status") == "ready":
        for i in range(len(r["sheets"])):
            pic = APP / "data" / "reels" / r["id"] / f"{i}.jpg"
            content.append({"type": "image", "mimeType": "image/jpeg", "data": base64.b64encode(pic.read_bytes()).decode()})
    content.insert(0, {"type": "text", "text": json.dumps(r, ensure_ascii=False)})
    return {"content": content, "isError": not r.get("ok")}


def guide():
    return ("Claude Editor is a video editor on this computer whose timeline the person and you edit together. Start with get_timeline "
            "(open_editor first if it isn't open), look at footage and References, edit, then check with look_at_edit and review_edit.\n\n"
            + (APP / "HOW CLAUDE EDITS.md").read_text(encoding="utf8").split("<!-- guide -->")[1])


def send(m):
    with out_lock:
        sys.stdout.buffer.write(json.dumps(m, ensure_ascii=True).encode() + b"\n")
        sys.stdout.buffer.flush()


def answer(m):
    method, p = m.get("method"), m.get("params") or {}
    try:
        if method == "initialize":
            v = p.get("protocolVersion")
            r = {"protocolVersion": v if v in KNOWN else KNOWN[0], "capabilities": {"tools": {}},
                 "serverInfo": {"name": "claude-editor", "title": "Claude Editor", "version": "1.0.0"}, "instructions": guide()}
        elif method == "ping":
            r = {}
        elif method == "tools/list":
            r = {"tools": TOOLS}
        elif method == "tools/call":
            r = run_tool(p)
        else:
            return send({"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32601, "message": f"Unknown method: {method}"}})
        send({"jsonrpc": "2.0", "id": m["id"], "result": r})
    except Exception as e:
        send({"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32603, "message": str(e)[:300]}})


def main():
    work = threading.Lock()                     # one tool at a time, while pings still get answers

    def tool_call(m):
        with work:
            answer(m)
    pending = []
    for line in sys.stdin.buffer:
        try:
            m = json.loads(line)
        except ValueError:
            send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Not valid JSON"}})
            continue
        if not isinstance(m, dict) or "id" not in m or "method" not in m:
            continue
        if m["method"] == "tools/call":
            t = threading.Thread(target=tool_call, args=(m,), daemon=True)
            t.start()
            pending = [x for x in pending if x.is_alive()] + [t]
        else:
            answer(m)
    for t in pending:
        t.join(5)


if __name__ == "__main__":
    main()
