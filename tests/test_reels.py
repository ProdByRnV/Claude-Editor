"""Reel watcher test: python tests/test_reels.py "path to Claude Editor" [real link]"""
import http.server
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

root = Path(sys.argv[1]).resolve()
site = Path(tempfile.mkdtemp())
os.environ["EDITOR_REEL_BASE"] = "" if len(sys.argv) > 2 else "http://127.0.0.1:8899/{}.html"
sys.path.insert(0, str(root / "App"))
from media import Media  # noqa: E402
from reels import LINK, Reels  # noqa: E402

for u, good in {"https://www.instagram.com/reel/DhQj9plu5-B/?igsh=x": 1, "instagram.com/someone/reel/DhQj9plu5-B": 1, "https://www.instagram.com/reels/DhQj9plu5-B/": 1,
                "https://evil.com/instagram.com/reel/DhQj9plu5-B/": 0, "https://www.instagram.com/instagram/": 0, "https://www.instagram.com/reel/../x": 0}.items():
    assert bool(LINK.match(u)) == bool(good), u
data = tempfile.mkdtemp()
m = Media(site, data, lambda: None)
r = Reels(data, m, lambda: None)
threading.Thread(target=r.worker, daemon=True).start()


def watch(link):
    t = time.time()
    i = r.add(link)["id"]
    while r.items[i]["status"] == "watching":
        time.sleep(.3)
    print(round(time.time() - t, 1), "s", json.dumps(r.items[i], ensure_ascii=True))
    return r.items[i]


if len(sys.argv) > 2:
    x = watch(sys.argv[2])
    print("REAL REEL", x["status"], x["note"])
    sys.exit(x["status"] != "ready")

m.run(["-y", "-f", "lavfi", "-i", "color=0x884422:s=360x640:r=30:d=2", "-f", "lavfi", "-i", "testsrc2=s=360x640:r=30:d=1.5", "-f", "lavfi", "-i", "color=0x2255aa:s=360x640:r=30:d=2.5",
       "-f", "lavfi", "-i", "smptebars=s=360x640:r=30:d=4", "-f", "lavfi", "-i", "aevalsrc='0.6*sin(880*PI*t)*exp(-30*mod(t,0.5))':s=48000:d=10",
       "-filter_complex", "[0][1][2][3]concat=n=4[v]", "-map", "[v]", "-map", "4:a", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-movflags", "+faststart", "-c:a", "aac", site / "v.mp4"])
(site / "TestReel01.html").write_text("""<!doctype html><body style="margin:0"><div>tester</div><div style="background:#000;height:900px;text-align:center"><video style="height:900px;width:500px"></video></div>
<script>const v=document.querySelector('video');v.ontimeupdate=()=>{if(v.currentTime>9.8)v.currentTime=0};v.onclick=()=>{if(!v.src)v.src='http://localhost:8899/v.mp4';v.paused?v.play():v.pause()}</script>""")


class H(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a):
        super().__init__(*a, directory=site)

    def log_message(self, *a):
        pass


threading.Thread(target=http.server.ThreadingHTTPServer(("", 8899), H).serve_forever, daemon=True).start()
x = watch("instagram.com/reel/TestReel01")
assert x["status"] == "ready" and len(x["cuts"]) == 3 and all(abs(a - b) < .2 for a, b in zip(x["cuts"], (2, 3.5, 6))), x
print("sound:", x["sound"], x.get("estimated_bpm"))
if os.name != "nt" or x["sound"] == "measured":         # build machines can lack a sound device
    assert x["estimated_bpm"] in range(116, 125) and x["cuts_on_a_loud_moment"] == "3 of 3", x
assert watch("instagram.com/reel/Missing001")["status"] == "error"
size = sum(p.stat().st_size for p in Path(data, "reels").rglob("*") if p.is_file())
assert size < 1_000_000 and not any(p.suffix == ".mp4" for p in Path(data).rglob("*"))
left = [p for p in Path(tempfile.gettempdir()).glob("claude-editor-*") if "reel" in p.name or "stills" in p.name]
print("kept", size, "bytes; left over:", left)
assert not left
print("REELS OK")
