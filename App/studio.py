"""Prepares finished shots, designs and footage notes in the background."""
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from engine import EditError, used
from reels import Browser, ReelError, find_browser

APP = Path(__file__).resolve().parent
NT = os.name == "nt"
HIDE = 0x08000000 if NT else 0
LIB = APP / f"lib-{sys.version_info[0]}{sys.version_info[1]}"
FONTS = json.loads((APP / "fonts" / "fonts.json").read_text(encoding="utf8"))
VERSION = 5

PAGE = """<!doctype html><html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; font-src data:">
<style>%(fonts)s
*{box-sizing:border-box}html,body{margin:0;width:%(w)dpx;height:%(h)dpx;overflow:hidden;background:transparent}body{position:relative}</style>
<script>
window.__errors=[];addEventListener('error',e=>__errors.push(String(e.message)));addEventListener('unhandledrejection',e=>__errors.push(String(e.reason)));
const W=%(w)d,H=%(h)d,DUR=%(dur)s,brand=%(brand)s;
const clamp=(x,a=0,b=1)=>Math.min(b,Math.max(a,x));
const seg=(t,a,b)=>clamp((t-a)/(b-a));
const ease={out:x=>1-Math.pow(1-clamp(x),4),in:x=>Math.pow(clamp(x),3),inOut:x=>(x=clamp(x))<.5?4*x*x*x:1-Math.pow(-2*x+2,3)/2,back:x=>{x=clamp(x);return 1+2.2*Math.pow(x-1,3)+1.2*Math.pow(x-1,2)}};
const mix=(a,b,k)=>a+(b-a)*k;
function split(el,by='letter'){el=typeof el==='string'?document.querySelector(el):el;const out=[];const words=el.textContent.split(/(\\s+)/);el.textContent='';for(const w of words){if(!w)continue;if(/^\\s+$/.test(w)){el.append(' ');continue}const s=document.createElement('span');s.style.cssText='display:inline-block;white-space:nowrap';if(by==='word'){s.textContent=w;out.push(s)}else for(const c of (typeof Intl!=='undefined'&&Intl.Segmenter?[...new Intl.Segmenter().segment(w)].map(x=>x.segment):[...w])){const i=document.createElement('span');i.style.display='inline-block';i.textContent=c;s.append(i);out.push(i)}el.append(s)}return out}
function arch(x,y,w,h){const l=x,r=x+w,b=y+h,s=y+w*.62,q=w;return `M${l} ${b}L${l} ${s}C${l} ${s-q*.17} ${l+q*.05} ${s-q*.25} ${l+q*.15} ${s-q*.27}C${l+q*.17} ${s-q*.40} ${l+q*.28} ${s-q*.46} ${l+q*.36} ${s-q*.44}C${l+q*.40} ${s-q*.53} ${l+q*.47} ${s-q*.56} ${l+q*.5} ${y}C${r-q*.47} ${s-q*.56} ${r-q*.40} ${s-q*.53} ${r-q*.36} ${s-q*.44}C${r-q*.28} ${s-q*.46} ${r-q*.17} ${s-q*.40} ${r-q*.15} ${s-q*.27}C${r-q*.05} ${s-q*.25} ${r} ${s-q*.17} ${r} ${s}L${r} ${b}Z`}
const hole=p=>`M-9 -9H${W+9}V${H+9}H-9Z${p}`;
</script></head><body>
%(html)s
<script>
window.__seek=async t=>{for(const a of document.getAnimations()){a.pause();a.currentTime=t*1000}try{if(typeof draw==='function')await draw(t,DUR)}catch(e){__errors.push(e&&e.message||String(e))}await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));return __errors.splice(0)};
window.__text=()=>{const out=[];const w=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);while(w.nextNode()){const n=w.currentNode;if(!n.data.trim()||/^(SCRIPT|STYLE)$/.test(n.parentElement.tagName))continue;let o=1;for(let e=n.parentElement;e;e=e.parentElement)o*=+getComputedStyle(e).opacity;if(o<.3)continue;const r=document.createRange();r.selectNodeContents(n);const b=r.getBoundingClientRect();if(b.width)out.push([b.left,b.top,b.right,b.bottom,parseFloat(getComputedStyle(n.parentElement).fontSize),n.data.trim().slice(0,30)])}return out};
</script></body></html>"""


def sha(x):
    return hashlib.sha1(json.dumps(x, sort_keys=True).encode()).hexdigest()[:16]


class Studio:
    def __init__(self, data, media, push, project):
        self.dir, self.media, self.push, self.project = Path(data) / "studio", media, push, project
        self.designs = Path(data) / "designs"
        for d in (self.dir, self.designs, self.dir / "jobs"):
            d.mkdir(parents=True, exist_ok=True)
        self.brand_file = Path(data) / "brand.json"
        self.lock = threading.RLock()
        self.jobs, self.pins, self.first, self.procs = {}, {}, set(), {}
        self.setup, self.note = "checking", ""

    # ---- the picture tools (NumPy and OpenCV), kept inside the App folder
    def prepare_tools(self):
        try:
            if self.tools_ok():
                self.setup = "ready"
                return self.push()
            self.setup, self.note = "installing", "Downloading the finishing tools (about 60 MB, once)"
            self.push()
            tmp = Path(str(LIB) + ".new")
            shutil.rmtree(tmp, ignore_errors=True)
            r = subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "-q", "--only-binary=:all:", "--target", str(tmp),
                                "numpy", "opencv-python-headless"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=HIDE)
            if r.returncode:
                raise RuntimeError(r.stdout.decode("utf8", "replace").strip()[-300:])
            shutil.rmtree(LIB, ignore_errors=True)
            os.replace(tmp, LIB)
            if not self.tools_ok():
                raise RuntimeError("The finishing tools were downloaded but don't start.")
            self.setup, self.note = "ready", ""
        except Exception as e:
            self.setup, self.note = "error", f"Finishing tools aren't available: {str(e)[-300:]}"
        self.push()

    def tools_ok(self):
        r = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import cv2, numpy; cv2.DISOpticalFlow_create", str(LIB)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=HIDE)
        return r.returncode == 0

    def worker(self, kind, job, tick=None, key=None):
        path = self.dir / "jobs" / f"{kind}-{hashlib.sha1(os.urandom(8)).hexdigest()[:10]}.json"
        path.write_text(json.dumps({**job, "ffmpeg": self.media.ff, "lib": str(LIB) if LIB.exists() else None}), encoding="utf8")
        try:
            p = subprocess.Popen([sys.executable, str(APP / "studio_worker.py"), kind, str(path)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 creationflags=HIDE | (0x4000 if NT else 0), text=True, encoding="utf8", errors="replace")
            if key:
                self.procs[key] = p
            last = ""
            for line in p.stdout:
                if line.startswith("@"):
                    if tick:
                        tick(float(line[1:]))
                elif line.strip():
                    last = line.strip()
            if p.wait():
                raise RuntimeError(last[-300:] or "The picture tools stopped unexpectedly")
        finally:
            self.procs.pop(key, None)
            path.unlink(missing_ok=True)

    # ---- which clips need work, and what the result is called
    def source(self, m):
        cap = min(2160, max(1080, min(self.canvas(self.project())))) if m["kind"] != "image" else 2160
        k = min(1, cap / min(m["width"], m["height"]))
        w, h = round(m["width"] * k / 2) * 2, round(m["height"] * k / 2) * 2
        fps = 30 if m["kind"] == "image" else max(10, min(120, round(m.get("fps") or 30)))
        matrix = "" if m.get("tagged") or m.get("hdr") or m["kind"] == "image" or min(m["width"], m["height"]) < 700 else ":in_color_matrix=bt709"
        return w, h, fps, f"{self.media.tone(m)}fps={fps},scale={w}:{h}:flags=bicubic{matrix}"

    def canvas(self, p):
        return p["settings"]["width"], p["settings"]["height"]

    def job(self, p, c):
        """(key, kind, details) for a clip that needs preparing, or None."""
        fps = p["settings"]["fps"]
        if c["track"] == "G1":
            W, H = self.canvas(p)
            k = 1080 / min(W, H)
            size = [round(W * k / 2) * 2, round(H * k / 2) * 2]
            dur = max(c.get("total", 0), round(c.get("skip", 0) + c["dur"], 6))
            d = {"design": c["design"], "size": size, "dense": min(2, max(1, min(W, H) / 1080)), "dur": dur, "fps": fps, "brand": self.brand(), "v": VERSION}
            return sha(d), "design", d
        m = self.media.items.get(c.get("media"))
        if not m or m["missing"] or c["track"][0] != "V" or "width" not in m:
            return None
        if c["speed"] == 1 and not c["steady"] and not c["look"] and not c["push"]:
            return None
        w, h, sf, vf = self.source(m)
        still = m["kind"] == "image"
        d = {"media": m["key"], "in": 0 if still else c["in"], "frames": max(1, round(c["dur"] * fps)), "out_fps": fps, "fps": sf, "speed": 1 if still else c["speed"],
             "steady": 0 if still else c["steady"], "look": c["look"], "push": c["push"], "size": [w, h], "vf": vf, "still": still, "v": VERSION}
        return sha(d), "finish", d

    def file(self, key, kind):
        return self.dir / f"{key}{'.webm' if kind == 'design' else '.mp4'}"

    def ready(self, p, c):
        j = self.job(p, c)
        if j:
            f = self.file(j[0], j[1])
            if f.exists():
                return f
        return None

    def status(self, p):
        """What the screen needs to know about each prepared clip."""
        out = {}
        for c in list(p["clips"].values()):
            if c["track"] not in ("G1", "V1", "V2", "V3", "V4"):
                continue
            j = self.job(p, c)
            if not j:
                continue
            f = self.file(j[0], j[1])
            if f.exists():
                out[c["id"]] = {"url": f"/studio/{f.stem}.view{f.suffix}"}
            else:
                s = self.jobs.get(j[0], {})
                out[c["id"]] = {"status": s.get("status", "waiting"), "progress": s.get("progress", 0), **({"error": s["error"]} if s.get("error") else {})}
        return out

    def wanted(self):
        """Jobs still to do, most urgent first."""
        p = self.project()
        todo = {}
        for c in sorted(p["clips"].values(), key=lambda c: (c["track"] != "G1", c["start"])):
            j = self.job(p, c)
            if j and not self.file(j[0], j[1]).exists():
                todo[j[0]] = j
        for j in list(self.pins.values()):
            if not self.file(j[0], j[1]).exists():
                todo.setdefault(j[0], j)
        return sorted(todo.values(), key=lambda j: j[0] not in self.first)

    def loop(self, kind):
        seen = {}
        while True:
            time.sleep(.3)
            try:
                want = [j for j in self.wanted() if j[1] == kind]
                keys = {j[0] for j in want}
                if kind == "finish":
                    if self.setup != "ready":
                        continue
                    for k, p in list(self.procs.items()):       # the clip changed again: stop work nobody needs
                        if k not in {j[0] for j in self.wanted()} and k not in self.pins and self.jobs.get(k, {}).get("kind") == "finish":
                            p.kill()
                now = time.time()
                seen = {k: seen.get(k, now) for k in keys}
                pick = None
                with self.lock:
                    for k, _, d in want:
                        # wait a moment after each change, so dragging a slider doesn't start a job per step
                        if self.jobs.get(k, {}).get("status") in ("working", "error") or (now - seen[k] < 1.2 and k not in self.first):
                            continue
                        pick = (k, d)
                        self.jobs[k] = {"status": "working", "progress": 0, "kind": kind}
                        break
                if pick:
                    self.do(kind, *pick)
            except Exception as e:
                print("studio:", repr(e))
                time.sleep(2)

    def do(self, kind, key, d):
        self.push()
        out = self.file(key, kind)
        tmp, view = out.with_name(out.stem + ".part" + out.suffix), out.with_name(out.stem + ".view" + out.suffix)
        said = [0]

        def tick(x):
            self.jobs[key]["progress"] = round(x, 2)
            if time.time() - said[0] > 1:
                said[0] = time.time()
                self.push()
        try:
            if kind == "design":
                self.render(d, tmp, tick, out, view)
            else:
                m = next((m for m in self.media.items.values() if m["key"] == d["media"]), None)
                if not m:
                    raise RuntimeError("The file for this clip has changed or is missing")
                self.worker("finish", {**d, "src": self.media.src(m), "out": str(tmp), "view": str(view)}, tick, key)
                os.replace(str(tmp) + ".json", str(out) + ".json")
            os.replace(tmp, out)
            self.jobs[key] = {"status": "ready", "kind": kind}
        except Exception as e:
            tmp.unlink(missing_ok=True)
            view.unlink(missing_ok=True)
            Path(str(tmp) + ".json").unlink(missing_ok=True)
            if key in {j[0] for j in self.wanted()}:
                self.jobs[key] = {"status": "error", "error": str(e)[-400:], "kind": kind}
            else:
                self.jobs.pop(key, None)
        self.push()

    def wait(self, p, clips, limit=600, tick=None, cancelled=lambda: False):
        """Block until these clips are prepared. Returns problems found."""
        jobs = [j for j in (self.job(p, c) for c in clips) if j]
        todo = {j[0]: j for j in jobs if not self.file(j[0], j[1]).exists()}
        with self.lock:
            for k, j in todo.items():
                self.pins[k] = j
                self.first.add(k)
        end = time.time() + limit
        try:
            while True:
                bad = [self.jobs[k]["error"] for k in todo if self.jobs.get(k, {}).get("status") == "error"]
                left = [k for k, j in todo.items() if not self.file(k, j[1]).exists() and self.jobs.get(k, {}).get("status") != "error"]
                if any(j[1] == "finish" for k, j in todo.items() if k in left) and self.setup == "error":
                    return [self.note]
                if not left:
                    return bad
                if cancelled():
                    return []
                if tick:
                    tick(1 - sum(1 - self.jobs.get(k, {}).get("progress", 0) for k in left) / max(1, len(todo)))
                if time.time() > end:
                    raise EditError(f"Still preparing {len(left)} shots. Try again in a minute.")
                time.sleep(.25)
        finally:
            with self.lock:
                for k in todo:
                    self.pins.pop(k, None)
                    self.first.discard(k)

    def retry(self):
        for k in [k for k, v in self.jobs.items() if v.get("status") == "error"]:
            self.jobs.pop(k, None)

    def tidy(self):
        """Drop prepared files that the open project no longer uses and nobody touched for three days."""
        try:
            keep = {self.file(j[0], j[1]).stem for j in (self.job(self.project(), c) for c in self.project()["clips"].values()) if j}
            for f in self.dir.glob("*.*"):
                if f.is_file() and f.name.split(".")[0] not in keep and time.time() - f.stat().st_mtime > 3 * 86400:
                    f.unlink(missing_ok=True)
        except OSError:
            pass

    # ---- brand
    def brand(self):
        try:
            return json.loads(self.brand_file.read_text(encoding="utf8"))
        except (OSError, ValueError):
            return {}

    def set_brand(self, b):
        out = {k: str(b.get(k) or "")[:80].strip() for k in ("name", "tagline", "contact")}
        out["colors"] = [c for c in b.get("colors", []) if isinstance(c, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", c)][:5]
        logo = self.brand().get("logo", "") if b.get("keep_logo") else b.get("logo") or ""
        if logo and not (isinstance(logo, str) and re.match(r"data:image/(png|jpeg|webp|svg\+xml);base64,", logo) and len(logo) < 3_000_000):
            raise EditError("The logo should be a PNG, JPG, WebP or SVG under 2 MB")
        out["logo"] = logo
        self.brand_file.write_text(json.dumps(out, ensure_ascii=False), encoding="utf8")
        self.push()

    # ---- designs: pages Claude writes, drawn in a sealed browser with no internet or file access
    def keep_design(self, html):
        html = str(html or "")
        if not html.strip():
            raise EditError("A design needs html")
        if len(html) > 200_000:
            raise EditError("This design is too long; keep it under 200,000 characters")
        h = hashlib.sha1(html.encode()).hexdigest()[:16]
        f = self.designs / f"{h}.html"
        if not f.exists():
            f.write_text(html, encoding="utf8")
        return h

    def design_html(self, h):
        return (self.designs / f"{h}.html").read_text(encoding="utf8")

    def faces(self, html):
        out = []
        for f in FONTS:
            if f["family"].lower() in html.lower():
                b = base64.b64encode((APP / "fonts" / f["file"]).read_bytes()).decode()
                out.append(f"@font-face{{font-family:'{f['family']}';font-weight:{f['weight']};font-style:{f['style']};src:url(data:font/ttf;base64,{b})}}")
        return "".join(out)

    def render(self, d, tmp, tick, out, view):
        exe = find_browser()
        if not exe:
            raise RuntimeError("Designs need Microsoft Edge or Google Chrome installed")
        html = self.design_html(d["design"])
        w, h = d["size"]
        page = PAGE % {"fonts": self.faces(html + json.dumps(d["brand"])), "w": w, "h": h, "dur": json.dumps(d["dur"]), "html": html,
                       "brand": json.dumps({"name": "", "tagline": "", "contact": "", "colors": [], "logo": "", **d["brand"]}).replace("</", "<\\/")}
        b = Browser(exe, ["--host-resolver-rules=MAP * ~NOTFOUND", "--force-color-profile=srgb", "--hide-scrollbars"], (w, h))
        enc = None
        try:
            for part in ("Page", "Runtime"):
                b.call(part + ".enable")
            b.call("Network.enable")
            b.call("Network.emulateNetworkConditions", offline=True, latency=0, downloadThroughput=0, uploadThroughput=0)
            b.call("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=d["dense"], mobile=False)
            b.call("Emulation.setDefaultBackgroundColorOverride", color={"r": 0, "g": 0, "b": 0, "a": 0})
            frame = b.call("Page.getFrameTree")["frameTree"]["frame"]["id"]
            b.call("Page.setDocumentContent", frameId=frame, html=page)
            b.js("document.fonts.ready.then(() => Promise.all([...document.fonts].map((f) => f.load().catch(() => 0)))).then(() => 1)")
            enc = subprocess.Popen([self.media.ff, "-v", "error", "-nostdin", "-y", "-f", "image2pipe", "-framerate", str(d["fps"]), "-c:v", "png", "-i", "-",
                                    "-filter_complex", f"[0:v]scale=out_color_matrix=bt709:out_range=tv:flags=bicubic,format=yuva420p,split[a][b];[b]scale={w // 4 * 2}:{h // 4 * 2}[c]",
                                    *[x for pad, crf, to in (("[c]", 24, view), ("[a]", 12, tmp)) for x in
                                      ("-map", pad, "-c:v", "libvpx-vp9", "-crf", str(crf), "-b:v", "0", "-deadline", "realtime", "-cpu-used", "6", "-row-mt", "1", "-g", "15", "-auto-alt-ref", "0",
                                       "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-f", "webm", str(to))]],
                                   stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=HIDE)
            n = max(1, round(d["dur"] * d["fps"]))
            texts, errors, same, last = {}, [], 0, None
            for i in range(n):
                errors += b.js(f"__seek({i / d['fps']})") or []
                if errors:
                    raise RuntimeError("The design's code has an error: " + str(errors[0])[:300])
                shot = base64.b64decode(b.call("Page.captureScreenshot", format="png", optimizeForSpeed=True)["data"])
                enc.stdin.write(shot)
                same, last = same + (shot == last), shot
                if i in (n // 3, n * 2 // 3, max(0, n - 1 - d["fps"] // 3)):
                    for x in b.js("__text()") or []:
                        texts[x[5]] = x
                if i % 6 == 0:
                    tick(i / n)
            enc.stdin.close()
            err = enc.stderr.read()
            if enc.wait():
                raise RuntimeError("The design couldn't be saved: " + err.decode("utf8", "replace")[-200:])
        except TimeoutError:
            raise RuntimeError("The design's code never finishes. Check for an endless loop.") from None
        except ReelError as e:
            raise RuntimeError(str(e).replace("reel page", "design")) from None
        finally:
            b.close()
            if enc and enc.poll() is None:
                enc.kill()
        Path(str(out) + ".json").write_text(json.dumps({"warnings": self.layout(list(texts.values()), w, h) + (["Nothing moves in this design"] if n > 30 and same >= n - 1 else [])}), encoding="utf8")

    def layout(self, texts, w, h):
        out = []
        for left, top, right, bottom, size, word in texts:
            if left < -2 or right > w + 2 or top < -2 or bottom > h + 2:
                out.append(f'"{word}" runs off the frame')
            elif h > w * 1.5 and (bottom > h * .84 or top < h * .06):
                out.append(f'"{word}" sits where Instagram puts its own buttons and text; keep words between 6% and 84% of the height')
            elif left < w * .04 or right > w * .96:
                out.append(f'"{word}" is very close to the edge')
            if size < min(w, h) * .028:
                out.append(f'"{word}" is too small to read on a phone')
        return out[:6]

    # ---- knowing the footage
    def shots(self, m):
        if m["kind"] != "video":
            raise EditError(f"{m['name']} isn't a video")
        f = self.media.file(m, ".shots")
        if not f.exists():
            if m["status"] != "ready":
                raise EditError(f"{m['name']} is still being read")
            if self.setup != "ready":
                raise EditError(self.note or "The finishing tools are still starting")
            k = 480 / m["width"] if m["width"] < m["height"] else 854 / m["width"]
            tmp = f.with_suffix(f".{os.getpid()}{threading.get_ident()}.tmp")
            self.worker("shots", {"src": str(self.media.file(m, ".mp4")), "vf": "null", "size": [round(m["width"] * k / 2) * 2, round(m["height"] * k / 2) * 2], "out": str(tmp)})
            os.replace(tmp, f)
        return json.loads(f.read_text(encoding="utf8"))

    def beats(self, m):
        if not m.get("has_audio"):
            raise EditError(f"{m['name']} has no sound")
        f = self.media.file(m, ".beats")
        if not f.exists():
            if self.setup != "ready":
                raise EditError(self.note or "The finishing tools are still starting")
            tmp = f.with_suffix(".beatstmp")
            self.worker("beats", {"src": self.media.src(m), "out": str(tmp)})
            os.replace(tmp, f)
        return json.loads(f.read_text(encoding="utf8"))

    def scan_ahead(self):
        while True:
            time.sleep(2)
            if self.setup != "ready":
                continue
            for m in list(self.media.items.values()):
                if m["folder"] == "Source" and m["kind"] == "video" and m["status"] == "ready" and not m["missing"] and not m.get("scan_failed") and not self.media.file(m, ".shots").exists():
                    try:
                        self.shots(m)
                    except (RuntimeError, EditError, OSError) as e:
                        m["scan_failed"] = str(e)[-200:]
                    self.push()

    def review(self, p):
        """An honest list of what would look unprofessional, for Claude to fix or explain."""
        W, H = self.canvas(p)
        clips = sorted(p["clips"].values(), key=lambda c: c["start"])
        end = max([c["start"] + c["dur"] for c in clips] or [0])
        vids = [c for c in clips if c["track"][0] == "V"]
        bad = []

        def say(c, text):
            bad.append({"clip": c["id"], "at": round(c["start"], 2), "problem": text})
        for c in vids:
            m = self.media.items.get(c["media"])
            if not m or m["missing"]:
                say(c, "The file is missing")
                continue
            if m["kind"] == "video":
                try:
                    s = self.shots(m)
                    rows = [r for r in s["every_half_second"] if c["in"] - .4 < r[0] < c["in"] + used(c)]
                    if rows and min(r[1] for r in rows) < 18:
                        say(c, f"Part of this shot is blurry ({min(r[1] for r in rows)} out of 100); use another moment from shots")
                    if rows and max(r[2] for r in rows) / 1 * c["speed"] > 60 and c["dur"] > .5:
                        say(c, "The camera moves fast here; slow it down, steady it or pick a calmer moment")
                except (EditError, RuntimeError):
                    pass
            box = c["box"] or [0, 0, 1, 1]
            r = (max if c["fit"] == "cover" else min)(W * box[2] / m["width"], H * box[3] / m["height"]) * c["scale"] * max(c["push"] or [1])
            if r * 1080 / min(W, H) > 2.1 and r > 1.3:
                say(c, f"Enlarged {r:.1f} times, so it will look soft")
            if m["kind"] == "video" and not c["look"]:
                say(c, "No colour matching")
            if m["kind"] == "video" and not c["steady"]:
                say(c, "Not steadied")
            if c["fit"] == "contain" and not c["box"] and c["track"] == "V1" and abs(m["width"] / m["height"] - W / H) > .05:
                say(c, "Black bars: use fit cover or put it in a box")
        for a in vids:
            for b in vids:
                if a["id"] < b["id"] and a["media"] == b["media"] and self.media.items.get(a["media"], {}).get("kind") == "video":
                    o = min(a["in"] + used(a), b["in"] + used(b)) - max(a["in"], b["in"])
                    if o > .3 * min(used(a), used(b)):
                        say(b, f"Repeats footage already used at {a['start']:.1f}s")
        t = 0
        for c in sorted(vids, key=lambda c: c["start"]):
            if c["start"] > t + .05 and not any(g["track"] == "G1" and g["start"] <= t + .05 and g["start"] + g["dur"] >= c["start"] - .05 for g in clips):
                bad.append({"at": round(t, 2), "problem": f"Black gap until {c['start']:.2f}s"})
            t = max(t, c["start"] + c["dur"])
        order = {"V1": 0, "V2": 1, "V3": 2, "V4": 3}
        for c in vids:
            if (c["fade_in"] or c["fade_out"] or c["opacity"] < 1) and not c["box"]:
                spots = ([c["start"] + c["fade_in"] / 2] if c["fade_in"] else []) + ([c["start"] + c["dur"] - c["fade_out"] / 2] if c["fade_out"] else [])
                for x in spots:
                    if 0.6 < x < end - 1 and not any(order[o["track"]] < order[c["track"]] and o["start"] <= x - .05 and o["start"] + o["dur"] >= x + c["fade_in"] / 2 - .05 for o in vids):
                        say(c, f"This fade goes through black at {x:.1f}s; for a dissolve, keep another shot underneath until it ends")
        for c in clips:
            if c["track"] != "G1":
                continue
            j = self.job(p, c)
            f = Path(str(self.file(j[0], j[1])) + ".json")
            if f.exists():
                for w in json.loads(f.read_text(encoding="utf8"))["warnings"]:
                    say(c, w)
        notes = []
        if not any(c["track"][0] == "A" or c["track"][0] == "V" and c["volume"] > 0 and self.media.items.get(c["media"], {}).get("has_audio") for c in clips):
            notes.append("The video is silent. Tell the person, and suggest adding their own licensed track to Source or a song in Instagram. Never make music.")
        if min(W, H) > 1080 and all(min(self.media.items[c["media"]]["width"], self.media.items[c["media"]]["height"]) <= 1080 for c in vids if c["media"] in self.media.items):
            notes.append("The canvas is larger than the footage, so 4K adds no real detail.")
        cuts = sorted({round(c["start"], 3) for c in vids if c["start"] > 0})
        song = next((c for c in clips if c["track"] in ("A2", "A1") and self.media.items.get(c["media"], {}).get("kind") == "audio"), None)
        if song and cuts:
            try:
                bs = [song["start"] + (x[0] - song["in"]) / song["speed"] for x in self.beats(self.media.items[song["media"]])["beats"]]
                hit = sum(any(abs(c - x) < .07 for x in bs) for c in cuts)
                notes.append(f"{hit} of {len(cuts)} cuts land on the beat.")
            except (EditError, RuntimeError):
                pass
        return {"length": round(end, 2), "problems": bad[:40], "notes": notes}
