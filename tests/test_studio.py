"""Finishing, designs, shots, beats and review, through the tools Claude uses: python tests/test_studio.py "path to Claude Editor" """
import json
import os
import subprocess
import sys
import time
from pathlib import Path

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root / "App"))
import mcp_server as m  # noqa: E402

exe = root / "App" / "bin" / "ffmpeg.exe"
ff = str(exe) if exe.exists() else "ffmpeg"
for a in (["-f", "lavfi", "-i", "mandelbrot=s=900x1500:r=30:end_scale=0.05", "-t", "4", "-vf", "crop=720:1280:90+40*sin(9*t):110+40*cos(7*t),colorchannelmixer=bb=1.2:rr=.85", "-pix_fmt", "yuv420p", "Source/shaky.mp4"],
          ["-f", "lavfi", "-i", "aevalsrc='0.6*sin(880*PI*t)*exp(-30*mod(t,0.6))':s=48000:d=20", "Source/click 100bpm.wav"]):
    subprocess.run([ff, "-v", "error", "-y", *a], cwd=root, check=True)
os.environ["BROWSER"] = "none"


def use(name, **a):
    r = m.run_tool({"name": name, "arguments": a})
    return json.loads(r["content"][0]["text"]), r


print(use("open_editor")[0])
for _ in range(200):
    s = use("get_timeline")[0]
    if s.get("studio", {}).get("setup") == "error":
        raise SystemExit(s["studio"]["note"])
    x = [i for i in s.get("media", []) if i["name"] in ("shaky.mp4", "click 100bpm.wav") and i["status"] == "ready"]
    if s.get("studio", {}).get("setup") == "ready" and len(x) == 2:
        break
    time.sleep(1)
print("tools:", s["studio"], round(_), "s")
M = {i["name"]: i["id"] for i in s["media"]}
use("edit_timeline", note="clear", ops=[{"op": "delete", "ids": list(s["clips"])}] if s["clips"] else [])
r = use("find_good_shots", media=M["shaky.mp4"])[0]
assert r["best"] and r["every_half_second"], r
r = use("find_beats", media=M["click 100bpm.wav"])[0]
assert abs(r["bpm"] - 100) < 1.5 and all(min(b[0] % .6, .6 - b[0] % .6) < .04 for b in r["beats"][1:-1]), r
print("bpm", r["bpm"])

good = "<div id=a style=\"position:absolute;top:600px;width:1080px;text-align:center;font:120px 'Playfair Display';color:#fff\">Hello</div><script>function draw(t,d){a.style.opacity=seg(t,0,.5)}</script>"
sealed = """<div id=a style="position:absolute;top:600px;left:100px;font:80px Jost;color:#fff">x</div><script>let R=[];const ready=Promise.all(['https://example.com/','http://127.0.0.1:8790/api/ping','file:///C:/Windows/win.ini','file:///etc/passwd'].map(u=>fetch(u,{mode:'no-cors'}).then(()=>R.push('LEAK '+u),()=>R.push('ok'))));
async function draw(t){await ready;if(R.some(x=>x!=='ok')||R.length!==4)throw new Error('LEAK '+R);a.style.left=100+t*50+'px'}</script>"""
base = {"op": "add", "media": M["shaky.mp4"], "in": .5}
r = use("edit_timeline", note="Build", ops=[
    {"op": "settings", "width": 1080, "height": 1920},
    {**base, "id": "one", "start": 0, "dur": 2, "props": {"fit": "cover", "speed": .5, "steady": 1, "look": "natural", "push": [1, 1.08]}},
    {**base, "id": "two", "track": "V2", "start": 1, "dur": 1, "props": {"box": [0, .5, 1, .5], "fit": "cover", "enter": {"from": "left", "dur": .4}, "look": "rich"}},
    {**base, "id": "raw", "start": 2, "dur": 1, "props": {"speed": 2, "volume": 0}},
    {"op": "design", "id": "d", "name": "Hello", "start": 0, "dur": 1, "html": good}])[0]
assert r["ok"], r
t0 = time.time()
r, full = use("look_at_edit", times=[0, .9, 1.1, 1.9, 2.5])
assert r["ok"] and len(full["content"]) == 2, r
print("five looks after", round(time.time() - t0), "s")
r = use("review_edit")[0]
print(json.dumps(r)[:900])
said = " ".join(p["problem"] for p in r["problems"])
assert "No colour matching" in said and "silent" in " ".join(r["notes"])

for name, html, want in (("broken", "<script>function draw(t){nope()}</script>", "nope"), ("sealed", sealed, None),
                         ("cut off", "<div id=a style='position:absolute;top:900px;left:900px;white-space:nowrap;font:90px Jost;color:#fff'>Runs off the side</div><script>function draw(t){a.style.top=900+t+'px'}</script>", None)):
    use("get_timeline")
    r = use("edit_timeline", note=name, ops=[{"op": "design", "id": "d", "name": name, "html": html}])[0]
    assert r["ok"], r
    r = use("look_at_edit", times=[.5])[0]
    print(name, "->", r.get("error", "fine")[:160])
    assert (want in r.get("error", "")) if want else r["ok"], r
assert "runs off the frame" in json.dumps(use("review_edit")[0])
use("get_timeline")
r = use("edit_timeline", note="x", ops=[{"op": "set", "ids": ["one"], "props": {"speed": 9, "look": "neon"}}])[0]
assert not r["ok"] and "Looks are" in r["error"], r
r = use("edit_timeline", note="split", ops=[{"op": "design", "id": "d", "name": "Hello", "html": good}, {"op": "split", "id": "one", "at": 1, "new_id": "one2"}, {"op": "split", "id": "d", "at": .5, "new_id": "d2"}])[0]
s = use("get_timeline")[0]
assert s["clips"]["one2"]["in"] == 1.0 and s["clips"]["d2"]["skip"] == .5 and s["clips"]["one2"]["push"][0] == s["clips"]["one"]["push"][1], s["clips"]
assert use("export_video")[0]["ok"]
for _ in range(300):
    time.sleep(1)
    x = use("get_timeline")[0]["export"]
    if x["state"] != "running":
        break
print(x)
assert x["state"] == "done"
err = subprocess.run([ff, "-hide_banner", "-i", str(root / "Output" / x["file"]), "-f", "null", "-"], capture_output=True, text=True).stderr
assert "frame=   90" in err, err[-600:]
print("STUDIO OK")
