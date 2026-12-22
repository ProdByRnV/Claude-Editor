"""Watches a public Instagram reel from its link. A hidden browser plays Instagram's own embed page once, signed out.
Only a few contact sheets and timing notes are kept; the video is never saved."""
import base64
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

NT = os.name == "nt"
HIDE = 0x08000000 if NT else 0
LINK = re.compile(r"^(?:https?://)?(?:www\.|m\.)?instagram\.com/(?:[\w.]+/)?(?:reel|reels|p|tv)/([\w-]{5,40})(?:[/?#]|$)", re.I)
BASE = os.environ.get("EDITOR_REEL_BASE") or "https://www.instagram.com/reel/{}/embed/"      # changed only by tests
LONGEST = 180
FPS = 15


class ReelError(ValueError):
    pass


class Browser:
    """Just enough of the browser's control protocol, over a plain socket."""
    def __init__(self, exe, extra=(), size=(540, 1300)):
        self.dir = tempfile.mkdtemp(prefix="claude-editor-reel-")
        args = [exe, "--headless=new", f"--user-data-dir={self.dir}", "--remote-debugging-port=0", "--no-first-run", "--no-default-browser-check",
                "--autoplay-policy=no-user-gesture-required", "--auto-accept-this-tab-capture", "--disable-extensions",
                "--disable-sync", f"--window-size={size[0]},{size[1]}", *extra, "about:blank"]
        if not NT and os.geteuid() == 0:
            args.insert(1, "--no-sandbox")
        self.p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=HIDE)
        self.s, self.n, self.frames, self.buf = None, 0, [], b""
        try:
            self.connect()
        except BaseException:
            self.close()
            raise

    def connect(self):
        port = Path(self.dir) / "DevToolsActivePort"
        for _ in range(150):
            try:
                n = int(port.read_text().split()[0])
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{n}/json", timeout=5) as r:
                    path = next(t for t in json.load(r) if t["type"] == "page")["webSocketDebuggerUrl"].split(str(n), 1)[1]
                break
            except (OSError, ValueError, IndexError, StopIteration):
                time.sleep(.2)
        else:
            raise ReelError("The hidden browser didn't start. Try again.")
        self.s = socket.create_connection(("127.0.0.1", n), timeout=30)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{n}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
        while b"\r\n\r\n" not in self.buf:
            self.more()
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise ReelError("The hidden browser couldn't be controlled. Try again.")

    def more(self):
        d = self.s.recv(1 << 18)
        if not d:
            raise ReelError("The hidden browser closed early. Try again.")
        self.buf += d

    def take(self, n):
        while len(self.buf) < n:
            self.more()
        d, self.buf = self.buf[:n], self.buf[n:]
        return d

    def write(self, data, code=1):
        n, mask = len(data), os.urandom(4)
        head = bytes([0x80 | code]) + (bytes([0x80 | n]) if n < 126 else bytes([0xFE]) + struct.pack(">H", n) if n < 65536 else bytes([0xFF]) + struct.pack(">Q", n))
        big = int.from_bytes(data, "big") ^ int.from_bytes((mask * (n // 4 + 1))[:n], "big") if n else 0
        self.s.sendall(head + mask + big.to_bytes(n, "big"))

    def read(self):
        whole = b""
        while True:
            a, b = self.take(2)
            n = b & 127
            if n > 125:
                n = struct.unpack(">H" if n == 126 else ">Q", self.take(2 if n == 126 else 8))[0]
            d = self.take(n)
            if a & 15 == 9:
                self.write(d, 10)
            elif a & 15 == 8:
                raise ReelError("The hidden browser closed early. Try again.")
            elif a & 15 in (0, 1, 2):
                whole += d
                if a & 128:
                    return json.loads(whole)

    def send(self, method, **params):
        self.n += 1
        self.write(json.dumps({"id": self.n, "method": method, "params": params}).encode())
        return self.n

    def call(self, method, **params):
        want = self.send(method, **params)
        while True:
            m = self.read()
            if m.get("method") == "Page.screencastFrame":
                p = m["params"]
                self.frames.append((p["metadata"]["timestamp"], base64.b64decode(p["data"])))
                self.send("Page.screencastFrameAck", sessionId=p["sessionId"])
            elif m.get("id") == want:
                if "error" in m:
                    raise ReelError("The hidden browser refused a step: " + m["error"].get("message", "")[:120])
                return m["result"]

    def js(self, code):
        r = self.call("Runtime.evaluate", expression=code, awaitPromise=True, returnByValue=True, userGesture=True)
        if "exceptionDetails" in r:
            raise ReelError("The reel page didn't behave as expected.")
        return r["result"].get("value")

    def close(self):
        try:
            if self.s:
                self.send("Browser.close")
        except OSError:
            pass
        try:
            self.p.wait(5)
        except subprocess.TimeoutExpired:
            if NT:
                subprocess.run(["taskkill", "/PID", str(self.p.pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=HIDE)
            else:
                self.p.kill()
        if self.s:
            self.s.close()
        for _ in range(10):
            shutil.rmtree(self.dir, ignore_errors=True)
            if not os.path.exists(self.dir):
                break
            time.sleep(.3)


# The reel stays muted until its sound is being measured with playback through the speakers turned off.
QUIET = "window.__quiet = setInterval(() => { const v = document.querySelector('video'); if (v) v.muted = true; }, 15); 1"
LISTEN = """(async () => {
  const v = document.querySelector('video');
  try {
    const s = await Promise.race([navigator.mediaDevices.getDisplayMedia({ video: true, audio: { suppressLocalAudioPlayback: true }, preferCurrentTab: true }), new Promise((_, no) => setTimeout(() => no('timed out'), 8000))]);
    s.getVideoTracks().forEach((t) => { t.enabled = false; });
    if (!s.getAudioTracks().length) return 'no sound track';
    if (s.getAudioTracks()[0].getSettings().suppressLocalAudioPlayback !== true) return 'would be audible';
    const c = new AudioContext(), a = c.createAnalyser(), b = new Float32Array(1024);
    a.fftSize = 1024; c.createMediaStreamSource(s).connect(a); await c.resume();
    window.__heard = [];
    setInterval(() => { a.getFloatTimeDomainData(b); let e = 0; for (const x of b) e += x * x; window.__heard.push([document.querySelector('video').currentTime, Math.sqrt(e / b.length)]); }, 20);
    clearInterval(window.__quiet); v.muted = false; v.volume = 1;
    return 'ok';
  } catch (e) { return String(e); }
})()"""


def find_browser():
    if not NT:
        return next((p for p in map(shutil.which, ("google-chrome", "chromium", "chromium-browser", "microsoft-edge")) if p), None)
    for base in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        for tail in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
            p = Path(os.environ.get(base) or "C:\\") / tail
            if p.exists():
                return str(p)
    return None


def rhythm(heard, cuts):
    """Loudness, tempo and how often cuts land on a beat, from 20 ms sound levels."""
    for i in range(1, len(heard)):
        if heard[i][0] < heard[i - 1][0] - .5:              # Instagram starts the reel again at the end
            heard = heard[:i]
            break
    if len(heard) < 100 or heard[-1][0] < 1 or max(h[1] for h in heard) < .003:
        return {"sound": "not measured"}
    end, step = heard[-1][0], .02
    level, i = [], 0
    for k in range(int(end / step)):
        while i + 1 < len(heard) and heard[i + 1][0] <= k * step:
            i += 1
        level.append(heard[i][1])
    top = max(level)
    rise = [0.0] + [max(0.0, b - a) for a, b in zip(level, level[1:])]
    smooth = [sum(rise[max(0, k - 1):k + 2]) for k in range(len(rise))]
    ranked = sorted(smooth)
    floor = max(top * .06, ranked[int(len(ranked) * .85)])
    hits = []
    for k in range(1, len(smooth) - 1):
        if smooth[k] >= floor and smooth[k] >= smooth[k - 1] and smooth[k] > smooth[k + 1] and (not hits or k * step - hits[-1] > .12):
            hits.append(round(k * step, 2))
    best, bpm = 0, None
    total = sum(x * x for x in smooth) or 1
    for lag in range(15, 51):                               # 60 to 200 beats a minute
        r = sum(a * b for a, b in zip(smooth, smooth[lag:])) / total
        if r > best:
            best, bpm = r, round(60 / (lag * step))
    out = {"sound": "measured", "loud_moments": hits[:80],
           "loudness_by_second": [round(100 * max(level[k:k + 50]) / top) for k in range(0, len(level), 50)]}
    if best > .3:
        out["estimated_bpm"] = bpm
    if cuts and hits:
        out["cuts_on_a_loud_moment"] = f"{sum(any(abs(c - h) <= .1 for h in hits) for c in cuts)} of {len(cuts)}"
    return out


class Reels:
    def __init__(self, data, media, push):
        self.dir, self.media, self.push = Path(data) / "reels", media, push
        self.dir.mkdir(parents=True, exist_ok=True)
        self.items, self.lock, self.queue = {}, threading.Lock(), []
        self.wake = threading.Event()
        for p in self.dir.glob("*/notes.json"):
            try:
                self.items[p.parent.name] = json.loads(p.read_text(encoding="utf8"))
            except (OSError, ValueError):
                pass

    def state(self):
        keep = ("id", "url", "status", "note", "account", "duration", "sheets", "added")
        with self.lock:
            rows = [{k: r[k] for k in keep if k in r} | {"cuts": len(r.get("cuts", []))} for r in self.items.values()]
        return sorted(rows, key=lambda r: -r["added"])

    def add(self, url):
        m = LINK.match(str(url).strip())
        if not m:
            raise ReelError("Paste a link to an Instagram reel, such as instagram.com/reel/...")
        rid = m[1]
        with self.lock:
            old = self.items.get(rid)
            if old and old["status"] != "error":
                return {"id": rid}
            if not find_browser():
                raise ReelError("This needs Microsoft Edge or Google Chrome installed.")
            self.items[rid] = {"id": rid, "url": f"https://www.instagram.com/reel/{rid}/", "status": "watching", "note": "Waiting", "added": time.time()}
            self.queue.append(rid)
        self.wake.set()
        self.push()
        return {"id": rid}

    def remove(self, rid):
        with self.lock:
            r = self.items.get(rid)
            if not r:
                return
            if r["status"] == "watching":
                raise ReelError("Wait until it has finished watching this reel")
            del self.items[rid]
        shutil.rmtree(self.dir / rid, ignore_errors=True)
        self.push()

    def get(self, rid):
        m = LINK.match(str(rid))
        r = self.items.get(m[1] if m else rid)
        if not r:
            raise ReelError("That reel hasn't been watched yet")
        return r

    def worker(self):
        while True:
            self.wake.wait()
            with self.lock:
                rid = self.queue.pop(0) if self.queue else None
                if rid is None:
                    self.wake.clear()
                    continue
            r = self.items[rid]
            try:
                with tempfile.TemporaryDirectory(prefix="claude-editor-stills-", ignore_cleanup_errors=True) as tmp:
                    self.watch(r, Path(tmp))
                r["status"], r["note"] = "ready", ""
                (self.dir / rid / "notes.json").write_text(json.dumps(r, ensure_ascii=False), encoding="utf8")
            except ReelError as e:
                r["status"], r["note"] = "error", str(e)
            except Exception as e:
                print("reel:", repr(e))
                r["status"], r["note"] = "error", "Something went wrong while watching this reel. Try again."
            self.push()

    def note(self, r, text):
        r["note"] = text
        self.push()

    def watch(self, r, tmp):
        self.note(r, "Opening")
        b = Browser(find_browser())
        try:
            for part in ("Page", "Runtime"):
                b.call(part + ".enable")
            b.call("Emulation.setDeviceMetricsOverride", width=540, height=1300, deviceScaleFactor=1, mobile=False)
            b.call("Page.navigate", url=BASE.format(r["id"]))
            box = None
            for _ in range(40):
                time.sleep(.5)
                try:
                    box = b.js("(() => { const v = document.querySelector('video'); if (!v) return null; const q = v.getBoundingClientRect(); return q.width > 50 && q.height > 50 ? [q.x, q.y, q.width, q.height] : null; })()")
                except ReelError:
                    pass
                if box:
                    b.js(QUIET)
                    break
            if not box:
                raise ReelError("Instagram didn't show a video at this link. The reel may be private, removed or a photo, or its owner may have turned off embedding.")
            info = {}
            for attempt in range(24):
                if attempt % 8 == 0:            # the player loads its video only after a click
                    for kind in ("mousePressed", "mouseReleased"):
                        b.call("Input.dispatchMouseEvent", type=kind, x=box[0] + box[2] / 2, y=box[1] + box[3] / 2, button="left", clickCount=1)
                time.sleep(.5)
                info = b.js("(() => { const v = document.querySelector('video'); return v && v.duration ? { d: v.duration, w: v.videoWidth, h: v.videoHeight, r: v.readyState } : {}; })()") or {}
                if info.get("r", 0) >= 2:
                    break
            if info.get("r", 0) < 2:
                raise ReelError("The reel's video didn't load. Instagram may be asking for a sign-in, or limiting requests. Try again later.")
            dur = min(info["d"], LONGEST)
            r.update(duration=round(info["d"], 2), width=info["w"], height=info["h"])
            r["account"] = str(b.js("document.body.innerText.trim().split('\\n')[0]") or "")[:60]
            b.js("(async () => { const v = document.querySelector('video'); v.pause(); v.loop = false; await new Promise((k) => { v.onseeked = k; v.currentTime = 0; setTimeout(k, 4000); }); })()")
            heard_ok = b.js(LISTEN)
            box = b.js("(() => { const v = document.querySelector('video'), q = v.getBoundingClientRect(), k = Math.min(q.width / v.videoWidth, q.height / v.videoHeight), w = v.videoWidth * k, h = v.videoHeight * k; return [q.x + (q.width - w) / 2, q.y + (q.height - h) / 2, w, h]; })()")
            b.call("Page.startScreencast", format="jpeg", quality=80, maxWidth=540, maxHeight=1300, everyNthFrame=1)
            b.js("document.querySelector('video').play().then(() => 1)")
            clock, began, said = [], time.time(), 0
            while True:
                now, t, over = b.js("(() => { const v = document.querySelector('video'); return [Date.now() / 1000, v.currentTime, v.ended]; })()")
                if clock and t < clock[-1][1] - .5:
                    break
                clock.append((now, t))
                if over or t >= dur - .05 or time.time() - began > dur * 1.5 + 20:
                    break
                if time.time() - said > 1:
                    said = time.time()
                    self.note(r, f"Watching {min(99, round(100 * t / dur))}%")
                time.sleep(.05)
            b.call("Page.stopScreencast")
            heard = b.js("window.__heard || []") if heard_ok == "ok" else []
            seen = b.frames
        finally:
            b.close()
        self.note(r, "Making notes")
        self.digest(r, tmp, seen, clock, box, heard)

    def digest(self, r, tmp, seen, clock, box, heard):
        def at(stamp):                          # wall clock to reel time
            for (a, x), (c, y) in zip(clock, clock[1:]):
                if a <= stamp <= c:
                    return x + (y - x) * (stamp - a) / max(c - a, .001)
            return None
        shots = [(t, d) for t, d in ((at(s), d) for s, d in seen) if t is not None]
        if len(shots) < 5:
            raise ReelError("The reel played but no pictures could be taken. Try again.")
        end, k = clock[-1][1], 0
        count = max(2, int(end * FPS))
        for i in range(count):
            while k + 1 < len(shots) and shots[k + 1][0] <= i / FPS:
                k += 1
            (tmp / f"{i:05}.jpg").write_bytes(shots[k][1])
        x, y, w, h = (max(0, int(v)) for v in box)
        crop = f"crop=min(iw-{x}\\,{w}):min(ih-{y}\\,{h}):{x}:{y}"
        out, _ = self.media.run(["-framerate", FPS, "-i", tmp / "%05d.jpg", "-vf", crop + ",scale=160:-2,select='gte(scene,0)',metadata=print:key=lavfi.scene_score:file=-", "-f", "null", "-"], low=True)
        score = [float(v) for v in re.findall(rb"scene_score=([\d.]+)", out)]
        cuts = []
        for i in range(1, len(score)):
            near = [s for j, s in enumerate(score[max(0, i - 4):i + 5], max(0, i - 4)) if abs(j - i) > 1]
            if score[i] > .2 and score[i] == max(score[max(0, i - 2):i + 3]) and score[i] > 2.5 * (sum(near) / max(1, len(near))) and (not cuts or i / FPS - cuts[-1] > .2):
                cuts.append(round(i / FPS, 2))
        edges = [0, *cuts, end]
        times = []
        for a, c in zip(edges, edges[1:]):
            n = max(1, min(6, round((c - a) / 1.5)))
            times += [a + (c - a) * (j + .5) / n for j in range(n)]
        if len(times) > 40:
            times = [times[int(j * len(times) / 40)] for j in range(40)]
        folder = self.dir / r["id"]
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        sheets = []
        for s in range(0, len(times), 10):
            part = times[s:s + 10]
            for j, t in enumerate(part):
                shutil.copy(tmp / f"{min(count - 1, int(t * FPS)):05}.jpg", tmp / f"p{s}-{j:02}.jpg")
            self.media.run(["-y", "-framerate", 1, "-i", tmp / f"p{s}-%02d.jpg", "-vf", f"{crop},scale=264:-2,tile=5x{(len(part) + 4) // 5}:padding=4", "-frames:v", 1, "-q:v", 4, folder / f"{len(sheets)}.jpg"], low=True)
            sheets.append([round(t, 2) for t in part])
        lengths = [round(c - a, 2) for a, c in zip(edges, edges[1:])]
        r.update(cuts=cuts, sheets=sheets, watched=round(end, 2), shot_lengths=lengths, average_shot=round(sum(lengths) / len(lengths), 2), **rhythm(heard, cuts))
