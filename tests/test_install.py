"""Checks an installed copy the way Claude uses it: python tests/test_install.py "path to Claude Editor" """
import json
import os
import subprocess
import sys
import time
from pathlib import Path

root = Path(sys.argv[1]).resolve()
app = root / "App"
exe = app / "bin" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
ff = str(exe) if exe.exists() else "ffmpeg"
for args in (["-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=6", "-f", "lavfi", "-i", "sine=440:d=6", "-pix_fmt", "yuv420p", "Source/it's a clip.mp4"],
             ["-f", "lavfi", "-i", "color=red:s=640x640", "-frames:v", "1", "References/look.png"]):
    subprocess.run([ff, "-v", "error", "-y", *args], cwd=root, check=True)

if len(sys.argv) > 2:       # start exactly what the Claude settings file says
    s = json.loads(Path(sys.argv[2]).read_text(encoding="utf8"))["mcpServers"]["claude-editor"]
    cmd = [s["command"], *s["args"]]
else:
    cmd = [sys.executable, str(app / "mcp_server.py")]
p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env={**os.environ, "BROWSER": "none"}, cwd=Path.home())
n = 0


def rpc(method, params=None):
    global n
    n += 1
    p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": n, "method": method, "params": params or {}}).encode() + b"\n")
    p.stdin.flush()
    r = json.loads(p.stdout.readline())
    assert r["id"] == n, r
    return r


def use(name, **a):
    r = rpc("tools/call", {"name": name, "arguments": a})["result"]
    return json.loads(r["content"][0]["text"]), r


assert rpc("server/discover")["error"]["code"] == -32601
r = rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})["result"]
assert r["protocolVersion"] == "2025-06-18" and "cut_range" in r["instructions"]
assert len(rpc("tools/list")["result"]["tools"]) == 16
assert "isn't open" in use("get_timeline")[0]["error"]
print("open:", use("open_editor")[0])
assert "first" in use("edit_timeline", note="x", ops=[])[0]["error"]
for _ in range(60):
    s, _r = use("get_timeline")
    if len(s["media"]) == 2 and all(m["status"] in ("ready", "error") for m in s["media"]):
        break
    time.sleep(1)
print("media:", [(m["name"], m["status"], m.get("error")) for m in s["media"]])
m = {x["folder"]: x["id"] for x in s["media"]}
d, _r = use("edit_timeline", note="Test cut", ops=[{"op": "add", "media": m["Source"], "id": "a"}, {"op": "cut_range", "start": 2, "end": 4},
                                                 {"op": "caption", "text": "It's working", "start": 0, "dur": 2}])
assert d["ok"] and d["length"] == 4, d
assert "Source folder" in use("edit_timeline", note="x", ops=[{"op": "add", "media": m["References"]}])[0]["error"]
for name, a in (("look_at_edit", {"times": [1]}), ("look_at_media", {"media": m["Source"]}), ("look_at_media", {"media": m["References"]})):
    d, r = use(name, **a)
    assert d["ok"] and r["content"][1]["type"] == "image" and len(r["content"][1]["data"]) > 2000, d
d, _r = use("export_video")
assert d["ok"], d
for _ in range(120):
    time.sleep(1)
    x = use("get_timeline")[0]["export"]
    if x["state"] != "running":
        break
print("export:", x)
assert x["state"] == "done"
err = subprocess.run([ff, "-hide_banner", "-i", str(root / "Output" / x["file"]), "-f", "null", "-"], capture_output=True, text=True).stderr
assert "frame=  120" in err and "Audio: aac" in err, err
p.stdin.close()
p.wait(20)
print("ALL OK")
