"""Claude Editor. Runs only on this computer: python server.py"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import engine
from chat import Chat
from media import EXT, HIDE, NT, Cancelled, Media
from reels import Reels
from studio import FONTS, Studio

APP = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("EDITOR_ROOT") or APP.parent)
DATA = ROOT / "App" / "data"
LINK = ROOT / "App" / "link"
PORT = int(os.environ.get("EDITOR_PORT") or 8790)
PACE = float(os.environ.get("EDITOR_PACE") or 0.35)     # pause between Claude's edits, so they can be followed
MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
        ".mp4": "video/mp4", ".m4a": "audio/mp4", ".jpg": "image/jpeg", ".png": "image/png", ".json": "application/json"}


def replace(tmp, dst):
    for i in range(20):                 # antivirus can hold a new file for a moment on Windows
        try:
            return os.replace(tmp, dst)
        except PermissionError:
            time.sleep(.05 * (i + 1))
    os.replace(tmp, dst)


def write_json(path, obj):
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf8")
    replace(tmp, path)


class Client:
    """One open browser tab. Only the newest version of each kind of update is worth sending."""
    def __init__(self):
        self.ready, self.slots = threading.Condition(), {}

    def put(self, kind, text):
        with self.ready:
            self.slots[kind] = text
            self.ready.notify()

    def take(self, wait):
        with self.ready:
            if not self.slots:
                self.ready.wait(wait)
            got, self.slots = self.slots, {}
            return got


class Editor:
    def __init__(self):
        for d in (ROOT / "Source", ROOT / "References", ROOT / "Output", DATA / "projects", LINK / "inbox", LINK / "outbox", LINK / "frames"):
            d.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.clients = []
        self.dirty = False
        self.claude = ""
        self.export = {"state": "idle", "progress": 0}
        self.cancel = False
        self.speech = {"state": "idle", "note": ""}
        self.media = Media(ROOT, DATA, self.push)
        self.chat = Chat(DATA, self.push_chat)
        self.reels = Reels(DATA, self.media, self.push)
        self.studio = self.media.studio = Studio(DATA, self.media, self.push, lambda: self.p.d)
        cur = DATA / "current.txt"
        name = cur.read_text(encoding="utf8").strip() if cur.exists() else ""
        self.load(name if name and self.path(name).exists() else None)

    # ---- projects
    def path(self, name):
        return DATA / "projects" / f"{name}.json"

    def clean(self, name):
        name = re.sub(r"[^\w \-]", "", str(name or "")).strip()[:60]
        if not name or name.upper() in ("CON", "PRN", "AUX", "NUL"):
            raise engine.EditError("Give the project a name using letters and numbers")
        return name

    def load(self, name):
        data = engine.blank("My first edit") if name is None else engine.upgrade(json.loads(self.path(name).read_text(encoding="utf8")))
        self.chat.open(data["name"])
        self.p = engine.Project(data)
        self.save()
        (DATA / "current.txt").write_text(data["name"], encoding="utf8")

    def new(self, name, width, height):
        name = self.clean(name)
        if self.path(name).exists():
            raise engine.EditError("A project with that name already exists")
        self.save()
        data = engine.blank(name)
        self.chat.open(name)
        self.p = engine.Project(data)
        self.p.op_settings({"clips": {}, "settings": data["settings"]}, {"width": width, "height": height}, {})
        self.save()
        (DATA / "current.txt").write_text(name, encoding="utf8")

    def save(self):
        with self.lock:
            write_json(self.path(self.p.d["name"]), self.p.d)
            self.dirty = False

    def saver(self):
        while True:
            time.sleep(1)
            if self.dirty:
                try:
                    self.save()
                except OSError as e:
                    print("save:", e)

    # ---- state and live sync
    def state(self):
        with self.lock:
            d = self.p.d
            undo = {w: {"undo": next((e["label"] for e in reversed(d["history"]) if e["author"] == w and not e["undone"]), None),
                        "redo": next((e["label"] for e in sorted(d["history"], key=lambda e: -e["undone"]) if e["author"] == w and e["undone"]), None)}
                    for w in ("you", "claude")}
            media = [{k: v for k, v in m.items() if k not in ("sig", "path")} | {"transcript": self.media.file(m, ".words").exists(), "scanned": self.media.file(m, ".shots").exists()}
                     for m in list(self.media.items.values())]
            return {"name": d["name"], "rev": d["rev"], "settings": d["settings"], "clips": d["clips"], "locks": d["locks"],
                    "length": self.p.length(), "log": d["log"][-60:], "undo": undo, "claude": self.claude, "export": self.export,
                    "speech": self.speech | {"installed": self.speech_python().exists()},
                    "reels": self.reels.state(), "prepared": self.studio.status(d), "studio": {"setup": self.studio.setup, "note": self.studio.note},
                    "brand": {k: v for k, v in self.studio.brand().items() if k != "logo"} | {"has_logo": bool(self.studio.brand().get("logo"))}, "fonts": list(dict.fromkeys(f["family"] for f in FONTS)), "media": sorted(media, key=lambda m: m["name"].lower()),
                    "projects": sorted(p.stem for p in (DATA / "projects").glob("*.json"))}

    def push(self):
        if not hasattr(self, "p"):
            return
        s = json.dumps(self.state(), ensure_ascii=False)
        for c in list(self.clients):
            c.put("state", s)

    def push_chat(self):
        s = json.dumps(self.chat.state(), ensure_ascii=False)
        for c in list(self.clients):
            c.put("chat", s)

    def edit(self, who, op, base=None):
        if op.get("op") == "design":
            op = {**{k: v for k, v in op.items() if k != "html"}, "design": self.studio.keep_design(op.get("html"))}
        with self.lock:
            now = time.time()
            kind = op.get("op")
            if kind in ("undo", "redo"):
                r = self.p.undo(who, op.get("target", who), kind == "redo", base, now)
            else:
                r = self.p.apply(who, op, self.media.items, base, now)
            if who == "you":
                self.p.holds.clear()
            self.dirty = True
        self.push()
        return r

    def item(self, mid):
        m = self.media.items.get(mid)
        if not m:
            raise engine.EditError(f"No file with id {mid}")
        return m

    # ---- export
    def start_export(self, loud=True):
        with self.lock:
            if self.export["state"] == "running":
                raise engine.EditError("An export is already running")
            if not self.p.d["clips"]:
                raise engine.EditError("The timeline is empty")
            snap = json.loads(json.dumps(self.p.d))
            name = f"{snap['name']} {time.strftime('%Y-%m-%d %H.%M.%S')}.mp4"
            self.export, self.cancel = {"state": "running", "progress": 0, "file": name}, False

        def tick(x):
            if x >= 1 or x - self.export["progress"] > .01:
                self.export["progress"] = round(x, 3)
                self.push()

        def work():
            try:
                self.studio.retry()
                self.export["stage"] = "Preparing shots"
                bad = self.studio.wait(snap, snap["clips"].values(), 6 * 3600, lambda x: tick(x * .5), lambda: self.cancel)
                if bad:
                    raise RuntimeError(bad[0])
                if self.cancel:
                    raise Cancelled()
                self.export["stage"] = "Exporting"
                self.media.export(snap, ROOT / "Output" / name, lambda x: tick(.5 + x / 2), lambda: self.cancel, loud)
                self.export = {"state": "done", "progress": 1, "file": name, "encoder": self.media.encoder}
            except Cancelled:
                self.export = {"state": "idle", "progress": 0}
            except Exception as e:
                traceback.print_exc()
                self.export = {"state": "error", "progress": 0, "error": str(e)[-400:]}
            self.push()
        threading.Thread(target=work, daemon=True).start()
        self.push()
        return {"file": name}

    # ---- speech to text (optional download, only started by the person)
    def speech_python(self):
        return APP / "speech" / ("Scripts/python.exe" if NT else "bin/python")

    def start_speech(self, job):
        with self.lock:
            if self.speech["state"] == "running":
                raise engine.EditError("Speech recognition is already busy")
            self.speech = {"state": "running", "note": "Starting"}

        def note(t):
            self.speech = {"state": "running", "note": t[-120:]}
            self.push()

        def work():
            try:
                job(note)
                self.speech = {"state": "idle", "note": ""}
            except Exception as e:
                self.speech = {"state": "error", "note": str(e)[-300:]}
            self.push()
        threading.Thread(target=work, daemon=True).start()
        self.push()

    def sub(self, args, note):
        p = subprocess.Popen([str(a) for a in args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=HIDE,
                             text=True, encoding="utf8", errors="replace", env={**os.environ, "PYTHONIOENCODING": "utf8"})
        last = ""
        for line in p.stdout:
            if line.strip():
                last = line.strip()
                if last.startswith("@"):
                    note(last[1:])
        if p.wait():
            raise RuntimeError(last or "It stopped unexpectedly")

    def install_speech(self, note):
        note("Setting up (1 of 2)")
        self.sub([sys.executable, "-m", "venv", APP / "speech"], note)
        note("Downloading speech recognition (2 of 2)")
        try:
            self.sub([self.speech_python(), "-m", "pip", "install", "--disable-pip-version-check", "-q", "faster-whisper"], note)
        except RuntimeError:
            shutil.rmtree(APP / "speech", ignore_errors=True)
            raise

    def transcribe(self, m):
        if not self.speech_python().exists():
            raise engine.EditError("Speech recognition isn't set up yet. The person can turn it on from the Captions tab.")
        if not m.get("has_audio") or m["status"] != "ready":
            raise engine.EditError(f"{m['name']} has no sound, or isn't ready yet")
        src = self.media.file(m, ".m4a" if m["kind"] == "audio" else ".mp4")
        self.start_speech(lambda note: self.sub([self.speech_python(), APP / "transcribe.py", src, self.media.file(m, ".words"), DATA / "speech-model"], note))

    def words(self, m):
        p = self.media.file(m, ".words")
        if not p.exists():
            raise engine.EditError(f"{m['name']} hasn't been transcribed yet")
        return json.loads(p.read_text(encoding="utf8"))["words"]

    def auto_captions(self, who, per=4, base=None):
        """Build captions from transcripts, following the cuts on the timeline."""
        with self.lock:
            clips = [dict(c) for c in self.p.d["clips"].values() if "media" in c and c["volume"] > 0]
        words = []
        for c in clips:
            m = self.media.items.get(c["media"])
            if m and self.media.file(m, ".words").exists():
                for w in self.words(m):
                    mid = (w["s"] + w["e"]) / 2
                    if c["in"] <= mid < c["in"] + engine.used(c):
                        s = (max(w["s"], c["in"]) - c["in"]) / c["speed"] + c["start"]
                        e = (min(w["e"], c["in"] + engine.used(c)) - c["in"]) / c["speed"] + c["start"]
                        words.append((s, max(e, s + .05), w["w"].strip()))
        if not words:
            raise engine.EditError("Transcribe a clip that's on the timeline first")
        words.sort()
        items, cur = [], []
        for w in words:
            if cur and (len(cur) >= per or w[0] - cur[-1][1] > .5 or cur[-1][2][-1:] in ".?!"):
                items.append(cur)
                cur = []
            cur.append(w)
        items.append(cur)
        out, edge = [], 0
        for i, g in enumerate(items):
            s = max(edge, self.p.snap(g[0][0]))
            nxt = items[i + 1][0][0] if i + 1 < len(items) else 1e9
            edge = self.p.snap(max(s + 2 / self.p.fps, min(g[-1][1] + .25, nxt)))
            out.append({"start": s, "dur": edge - s, "text": " ".join(w[2] for w in g)})
        return self.edit(who, {"op": "captions", "replace": True, "items": out}, base)

    # ---- Claude's side: requests arrive as small files in App/link/inbox
    def link(self):
        for old in (LINK / "inbox").glob("*"):
            old.unlink(missing_ok=True)
        while True:
            for p in sorted((LINK / "inbox").glob("*.json")):
                try:
                    req = json.loads(p.read_text(encoding="utf8"))
                except (OSError, ValueError):
                    time.sleep(.1)
                    try:
                        req = json.loads(p.read_text(encoding="utf8"))
                    except (OSError, ValueError):
                        req = {}
                p.unlink(missing_ok=True)
                try:
                    res = {"ok": True, **self.handle(req)}
                except (engine.EditError, RuntimeError, KeyError, TypeError, ValueError, AttributeError) as e:
                    res = {"ok": False, "error": str(e), "code": getattr(e, "code", "error")}
                self.claude = ""
                self.push()
                write_json(LINK / "outbox" / p.name, res)
                for q in list((LINK / "outbox").glob("*.json")) + list((LINK / "frames").glob("*.jpg")):
                    if time.time() - q.stat().st_mtime > 3600:
                        q.unlink(missing_ok=True)
            time.sleep(.12)

    def handle(self, r):
        t = r.get("type")
        base = r.get("base")
        if t in ("do", "auto_captions") and r.get("project") != self.p.d["name"]:
            raise engine.EditError("A different project is open now. Read the state first.", "conflict")
        self.claude = str(r.get("note") or {"do": "Editing", "state": "Reading the timeline"}.get(t, "Looking at footage"))[:120]
        self.push()
        pic = LINK / "frames" / f"{time.strftime('%H%M%S')}-{engine.new_id()}.jpg"
        if t == "state":
            s = self.state()
            s.pop("projects")
            s["you_changed"] = [e for e in s.pop("log") if e["by"] == "you" and e["rev"] > (base or 0)]
            return s
        if t == "do":
            done = []
            for i, op in enumerate(r.get("ops") or []):
                if i:
                    time.sleep(PACE)
                try:
                    done.append(self.edit("claude", op, base))
                except engine.EditError as e:
                    with self.lock:
                        log = [x for x in self.p.d["log"] if x["by"] == "you" and x["rev"] > (base or 0)]
                    return {"ok": False, "error": str(e), "code": e.code, "stopped_at": i, "done": done, "you_changed": log, "rev": self.p.d["rev"]}
            with self.lock:
                log = [x for x in self.p.d["log"] if x["by"] == "you" and x["rev"] > (base or 0)]
                return {"done": done, "you_changed": log, "rev": self.p.d["rev"], "length": self.p.length()}
        if t == "frame":
            with self.lock:
                snap = json.loads(json.dumps(self.p.d))
            times = [round(min(max(0, float(x)), max(0, self.p.length() - .04)), 3) for x in (r["t"] if isinstance(r["t"], list) else [r["t"]])][:20]
            if not times or not snap["clips"]:
                raise engine.EditError("The timeline is empty")
            self.studio.retry()
            bad = self.studio.wait(snap, [c for c in snap["clips"].values() if any(c["start"] - .02 <= x < c["start"] + c["dur"] for x in times)])
            if bad:
                raise RuntimeError("; ".join(dict.fromkeys(bad)))
            self.media.look(snap, times, pic, LINK / "frames")
            return {"file": f"App/link/frames/{pic.name}", "times": times, "layout": "left to right, top to bottom"}
        if t == "shots":
            return self.studio.shots(self.item(r["media"]))
        if t == "beats":
            return self.studio.beats(self.item(r["media"]))
        if t == "design":
            c = self.p.d["clips"].get(r["id"])
            if not c or c["track"] != "G1":
                raise engine.EditError("That isn't a design on the timeline")
            return {"html": self.studio.design_html(c["design"]), "clip": c}
        if t == "review":
            with self.lock:
                snap = json.loads(json.dumps(self.p.d))
            self.studio.retry()
            bad = self.studio.wait(snap, snap["clips"].values())
            return self.studio.review(snap) | ({"failed": bad} if bad else {})
        if t == "sheet":
            times = self.media.sheet(self.item(r["media"]), pic, float(r.get("start") or 0), r.get("end"), r.get("count") or 20)
            return {"file": f"App/link/frames/{pic.name}", "times": times, "layout": "5 across, left to right, top to bottom"}
        if t == "watch_reel":
            return self.reels.add(r["url"])
        if t == "reel":
            return self.reels.get(r["id"]) | {"folder": "App/data/reels", "layout": "each sheet is 5 across, left to right, top to bottom; sheets lists the seconds"}
        if t == "silences":
            return {"silences": self.media.silences(self.item(r["media"]), r.get("level", -35), r.get("minimum", .4))}
        if t == "transcribe":
            self.transcribe(self.item(r["media"]))
            return {"note": "Started. Check state.speech until it is idle, then ask for words."}
        if t == "words":
            return {"words": self.words(self.item(r["media"]))}
        if t == "auto_captions":
            return self.auto_captions("claude", int(r.get("per") or 4), base)
        if t == "export":
            return self.start_export(r.get("loud", True))
        raise engine.EditError(f"Unknown request: {t}")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    ed = None

    def log_message(self, *a):
        pass

    def reply(self, code, body=b"", ctype="application/json", extra=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {"Cache-Control": "no-cache"}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def local(self):
        """Refuse other websites: only this computer's own address may talk to the editor."""
        port = self.server.server_address[1]
        if self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return True
        self.close_connection = True
        self.reply(403, {"error": "Not allowed"})
        return False

    def do_GET(self):
        if not self.local():
            return
        try:
            path = unquote(urlparse(self.path).path)
            if path == "/api/ping":
                return self.reply(200, {"app": "claude-editor", "root": str(ROOT)})
            if path == "/api/state":
                return self.reply(200, self.ed.state())
            if path == "/events":
                return self.events()
            m = re.fullmatch(r"/media/([0-9a-f]{8})(\.mp4|\.m4a|\.jpg|\.png|\.json|\.words)", path)
            if m and m[1] in self.ed.media.items:
                return self.send_file(self.ed.media.file(self.ed.media.items[m[1]], m[2]), MIME.get(m[2], "application/json"))
            m = re.fullmatch(r"/studio/([0-9a-f]{16}(?:\.view)?\.(?:mp4|webm))", path)
            if m:
                return self.send_file(self.ed.studio.dir / m[1], "video/webm" if path.endswith("webm") else "video/mp4", lasting=True)
            m = re.fullmatch(r"/fonts/([\w-]+\.ttf|fonts\.json)", path)
            if m:
                return self.send_file(APP / "fonts" / m[1], "font/ttf" if path.endswith("ttf") else "application/json")
            m = re.fullmatch(r"/reel/([\w-]{5,40})/(\d)\.jpg", path)
            if m and m[1] in self.ed.reels.items:
                return self.send_file(self.ed.reels.dir / m[1] / f"{m[2]}.jpg", "image/jpeg")
            name = {"/": "index.html"}.get(path, path.lstrip("/"))
            if name in ("index.html", "app.js", "style.css"):
                return self.send_file(APP / "ui" / name, MIME[Path(name).suffix])
            self.reply(404, {"error": "Not found"})
        except (ConnectionError, TimeoutError):
            self.close_connection = True

    do_HEAD = do_GET

    def send_file(self, path, ctype, lasting=False):
        if not path.exists():
            return self.reply(404, {"error": "Not ready"})
        size = path.stat().st_size
        a, b, code = 0, size - 1, 200
        rng = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if rng and (rng[1] or rng[2]):
            a = int(rng[1]) if rng[1] else max(0, size - int(rng[2]))
            b = min(b, int(rng[2])) if rng[1] and rng[2] else b
            b = min(b, a + (1 << 19) - 1)       # short answers: browsers allow few connections at once
            code = 206
            if a > b:
                return self.reply(416, b"", ctype, {"Content-Range": f"bytes */{size}"})
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(b - a + 1))
        self.send_header("Cache-Control", "max-age=86400" if lasting else "no-cache")
        if code == 206:
            self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as fh:
            fh.seek(a)
            left = b - a + 1
            while left > 0:
                d = fh.read(min(left, 262144))
                if not d:
                    break
                self.wfile.write(d)
                left -= len(d)

    def events(self):
        c = Client()
        self.ed.clients.append(c)
        self.close_connection = True
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            c.put("state", json.dumps(self.ed.state(), ensure_ascii=False))
            c.put("chat", json.dumps(self.ed.chat.state(), ensure_ascii=False))
            while True:
                got = c.take(10)
                for kind, text in got.items():
                    self.wfile.write(f"event: {kind}\ndata: {text}\n\n".encode())
                if not got:
                    self.wfile.write(b": still here\n\n")
                self.wfile.flush()
        except OSError:
            pass
        finally:
            self.ed.clients.remove(c)

    def do_POST(self):
        if not self.local():
            return
        n = int(self.headers.get("Content-Length") or 0)
        if self.headers.get("X-Editor") != "1":
            self.close_connection = True
            return self.reply(403, {"error": "Not allowed"})
        u = urlparse(self.path)
        try:
            if u.path == "/api/upload":
                return self.upload(parse_qs(u.query), n)
            if n > 5_000_000:
                self.close_connection = True
                return self.reply(413, {"error": "Too large"})
            b = json.loads(self.rfile.read(n) or b"{}")
            self.reply(200, self.act(u.path, b) or {"ok": True})
        except (engine.EditError, KeyError, TypeError, ValueError) as e:
            self.reply(400, {"error": str(e)})
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except Exception as e:
            traceback.print_exc()
            self.reply(500, {"error": str(e)[-300:]})

    def act(self, path, b):
        ed = self.ed
        if path == "/api/edit":
            return ed.edit("you", b)
        if path == "/api/hold":
            for i in b["ids"]:
                ed.p.holds[i] = time.time() + 5
            return
        if path == "/api/lock":
            with ed.lock:
                ed.p.lock(b["id"], bool(b["on"]))
                ed.dirty = True
        elif path == "/api/export":
            return ed.start_export(b.get("loud", True))
        elif path == "/api/export/cancel":
            ed.cancel = True
        elif path == "/api/speech/install":
            ed.start_speech(ed.install_speech)
        elif path == "/api/transcribe":
            ed.transcribe(ed.item(b["media"]))
        elif path == "/api/auto_captions":
            return ed.auto_captions("you", max(1, min(12, int(b.get("per", 4)))))
        elif path == "/api/project/new":
            with ed.lock:
                ed.new(b["name"], b["width"], b["height"])
        elif path == "/api/project/open":
            with ed.lock:
                name = ed.clean(b["name"])
                if not ed.path(name).exists():
                    raise engine.EditError("That project no longer exists")
                ed.save()
                ed.load(name)
        elif path == "/api/chat/send":
            return ed.chat.send(b["text"], b.get("context", ""))
        elif path == "/api/chat/stop":
            return ed.chat.stop()
        elif path == "/api/chat/model":
            return ed.chat.set_model(b["model"])
        elif path == "/api/chat/new":
            return ed.chat.new()
        elif path == "/api/chat/check":
            return ed.chat.check_soon()
        elif path == "/api/chat/install":
            return ed.chat.install()
        elif path == "/api/chat/login":
            return ed.chat.login()
        elif path == "/api/brand":
            return ed.studio.set_brand(b)
        elif path == "/api/studio/retry":
            ed.studio.retry()
            if ed.studio.setup == "error":
                threading.Thread(target=ed.studio.prepare_tools, daemon=True).start()
        elif path == "/api/reel/add":
            return ed.reels.add(b["url"])
        elif path == "/api/reel/remove":
            return ed.reels.remove(b["id"])
        elif path == "/api/folder":
            if b["name"] in ("Source", "References", "Output") and NT:
                os.startfile(ROOT / b["name"])
        else:
            raise engine.EditError("Unknown request")
        ed.push()
        ed.push_chat()

    def upload(self, q, n):
        folder = q.get("folder", ["Source"])[0]
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", q["name"][0]).strip(". ")
        if folder not in ("Source", "References") or not name or (folder == "Source" and Path(name).suffix.lower() not in EXT):
            self.close_connection = True
            raise engine.EditError("That file type can't be used here")
        dst = ROOT / folder / name
        i = 2
        while dst.exists():
            dst = ROOT / folder / f"{Path(name).stem} ({i}){Path(name).suffix}"
            i += 1
        tmp = Path(str(dst) + ".part")
        try:
            with open(tmp, "wb") as fh:
                while n > 0:
                    d = self.rfile.read(min(n, 1 << 20))
                    if not d:
                        raise ConnectionError("Upload stopped")
                    fh.write(d)
                    n -= len(d)
            replace(tmp, dst)
        finally:
            tmp.unlink(missing_ok=True)
        self.reply(200, {"name": dst.name})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = not NT        # on Windows this would let two copies share a port


def main():
    show = "--no-browser" not in sys.argv
    srv = None
    for port in range(PORT, PORT + 10):
        try:
            srv = Server(("127.0.0.1", port), Handler)
            break
        except OSError:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=2) as r:
                    if json.load(r).get("root") == str(ROOT):
                        print("Claude Editor is already running. Opening it.")
                        if show:
                            webbrowser.open(f"http://127.0.0.1:{port}/")
                        return
            except (OSError, ValueError):
                pass
    if not srv:
        sys.exit("Could not start: ports 8790-8799 are all in use.")
    ed = Handler.ed = Editor()
    for fn in (ed.media.watch, ed.link, ed.saver, ed.chat.check, ed.reels.worker, ed.studio.prepare_tools, ed.studio.scan_ahead, ed.studio.tidy):
        threading.Thread(target=fn, daemon=True).start()
    for kind in ("finish",) * (3 if (os.cpu_count() or 4) >= 8 else 2) + ("design",):
        threading.Thread(target=ed.studio.loop, args=(kind,), daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    print(f"\n  Claude Editor is running at {url}\n  Keep this window open while you edit. Close it to quit.\n", flush=True)
    if show:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    ed.chat.kill()
    ed.save()


if __name__ == "__main__":
    main()
