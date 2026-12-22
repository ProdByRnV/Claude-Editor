"""Everything that runs FFmpeg: reading files, previews, frames, export."""
import array
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

KINDS = {"video": "mp4 mov mkv webm avi m4v mts m2ts 3gp wmv mpg mpeg", "audio": "mp3 wav m4a aac flac ogg opus wma aiff aif",
         "image": "jpg jpeg png webp bmp tif tiff"}
EXT = {"." + e: k for k, v in KINDS.items() for e in v.split()}
NT = os.name == "nt"
HIDE = 0x08000000 if NT else 0
LOW = HIDE | (0x00004000 if NT else 0)


FONTS = json.loads((Path(__file__).parent / "fonts" / "fonts.json").read_text(encoding="utf8"))


class Cancelled(Exception):
    pass


def tempo(s):
    out = ""
    while s < .5:
        out, s = out + "atempo=0.5,", s / .5
    while s > 2:
        out, s = out + "atempo=2,", s / 2
    return out + (f"atempo={s:.4f}," if abs(s - 1) > 1e-3 else "")


def f(x):
    return f"{x:.6f}"


class Media:
    def __init__(self, root, data, changed):
        self.root, self.cache, self.changed = Path(root).resolve(), Path(data).resolve() / "cache", changed
        self.cache.mkdir(parents=True, exist_ok=True)
        exe = Path(__file__).parent / "bin" / ("ffmpeg.exe" if NT else "ffmpeg")
        self.ff = str(exe) if exe.exists() else (shutil.which("ffmpeg") or "ffmpeg")
        self.items, self.sizes, self.lock = {}, {}, threading.Lock()
        self.encoder = self.studio = None
        self.has_zscale = " zscale " in self.run(["-filters"], check=False)[0].decode("utf8", "replace")

    def run(self, args, check=True, cwd=None, low=False):
        p = subprocess.run([self.ff, "-hide_banner", "-nostdin", *map(str, args)], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, cwd=cwd, creationflags=LOW if low else HIDE)
        err = p.stderr.decode("utf8", "replace")
        if check and p.returncode:
            raise RuntimeError("FFmpeg: " + " / ".join(err.strip().splitlines()[-3:])[-500:])
        return p.stdout, err

    # ---- finding files
    def scan(self):
        found, dirty = {}, False
        for folder in ("Source", "References"):
            for p in sorted((self.root / folder).rglob("*")):
                if p.name.startswith((".", "~")) or p.suffix.lower() in (".part", ".tmp", ".ini", ".crdownload"):
                    continue
                try:
                    if not p.is_file():
                        continue
                    st = p.stat()
                except OSError:
                    continue
                rel = p.relative_to(self.root).as_posix()
                sig = (st.st_size, int(st.st_mtime))
                stable = self.sizes.get(rel) == sig and st.st_size > 0
                self.sizes[rel] = sig
                mid = hashlib.sha1(rel.encode()).hexdigest()[:8]
                found[mid] = 1
                old = self.items.get(mid)
                if stable and (not old or old["sig"] != sig or old["missing"]):
                    self.items[mid] = {"id": mid, "name": p.relative_to(self.root / folder).as_posix(), "path": rel,
                                       "folder": folder, "kind": EXT.get(p.suffix.lower(), "file"), "sig": sig,
                                       "key": hashlib.sha1(f"{rel}{sig}".encode()).hexdigest()[:16],
                                       "missing": False, "status": "waiting", "duration": 0}
                    dirty = True
        for mid, m in self.items.items():
            if mid not in found and not m["missing"]:
                m["missing"] = dirty = True
        if dirty:
            self.changed()

    def watch(self):
        while True:
            try:
                self.scan()
                for m in list(self.items.values()):
                    if m["status"] == "waiting" and not m["missing"]:
                        self.prepare(m)
            except Exception as e:
                print("scan:", repr(e))
            time.sleep(1.5)

    def src(self, m):
        p = self.root / m["path"]
        if not p.exists():
            raise RuntimeError(f"{m['name']} is missing from the {m['folder']} folder")
        return str(p)

    def file(self, m, ext):
        return self.cache / f"{m['key']}{ext}"

    def probe(self, m):
        _, e = self.run(["-i", self.src(m)], check=False)
        d = re.search(r"Duration: (\d+):(\d+):([\d.]+)", e)
        info = {"duration": int(d[1]) * 3600 + int(d[2]) * 60 + float(d[3]) if d else 0,
                "has_audio": bool(re.search(r"Stream #.*Audio:", e)), "hdr": bool(re.search(r"arib-std-b67|smpte2084", e))}
        v = next((ln for ln in e.splitlines() if re.search(r"Stream #.*Video:", ln) and "attached pic" not in ln), None)
        if v:
            w, h = map(int, re.search(r"[ ,](\d{2,5})x(\d{2,5})", v).groups())
            rot = re.search(r"rotation of (-?[\d.]+)", e)
            if rot and round(abs(float(rot[1]))) % 180 == 90:
                w, h = h, w
            fps = re.search(r"([\d.]+) fps", v)
            info["tagged"] = bool(re.search(r"yuv\w*\([^)]*(bt709|bt2020|smpte170m|bt470)", v))
            info.update(width=w, height=h, fps=float(fps[1]) if fps else 30)
        elif m["kind"] in ("video", "image"):
            if not info["has_audio"]:
                raise RuntimeError("No picture found in this file")
            info["kind"] = "audio"
        if m["kind"] == "image":
            info.update(duration=0, has_audio=False)
        elif not info["duration"]:
            _, e = self.run(["-i", self.src(m), "-f", "null", "-"], check=False)
            t = re.findall(r"time=(\d+):(\d+):([\d.]+)", e)
            if t:
                info["duration"] = int(t[-1][0]) * 3600 + int(t[-1][1]) * 60 + float(t[-1][2])
        return info

    def tone(self, m):
        if m.get("hdr") and self.has_zscale:
            return ("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,"
                    "zscale=t=bt709:m=bt709:r=tv,format=yuv420p,")
        return ""

    def prepare(self, m):
        """Probe, then make the small preview copy, picture strip and waveform."""
        if m["kind"] == "file":
            m["status"] = "ready"
            return self.changed()
        try:
            m.update(self.probe(m), status="preparing")
            self.changed()
            src, tmp = self.src(m), self.cache / f"{m['key']}.tmp"
            fit = "scale='if(gt(iw,ih),min(1280,iw),-2)':'if(gt(iw,ih),-2,min(1280,ih))',scale=trunc(iw/2)*2:trunc(ih/2)*2"
            if m["kind"] == "image":
                out = self.file(m, ".png")
                if not out.exists():
                    self.run(["-y", "-i", src, "-frames:v", 1, "-vf", fit.replace("1280", "1920"), "-f", "image2", "-c:v", "png", tmp], low=True)
                    os.replace(tmp, out)
            elif m["kind"] == "audio":
                out = self.file(m, ".m4a")
                if not out.exists():
                    self.run(["-y", "-i", src, "-vn", "-ac", 2, "-ar", 48000, "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", "-f", "mp4", tmp], low=True)
                    os.replace(tmp, out)
            else:
                out = self.file(m, ".mp4")
                if not out.exists():
                    self.run(["-y", "-i", src, "-map", "0:v:0", "-map", "0:a:0?", "-vf", self.tone(m) + "fps=30," + fit,
                              "-c:v", "libx264", "-preset", "ultrafast", "-crf", 25, "-g", 15, "-pix_fmt", "yuv420p",
                              "-c:a", "aac", "-ac", 2, "-ar", 48000, "-b:a", "128k", "-movflags", "+faststart", "-f", "mp4", tmp], low=True)
                    os.replace(tmp, out)
                strip = self.file(m, ".jpg")
                if not strip.exists():
                    n = 40
                    self.run(["-y", "-i", out, "-vf", f"fps={n / max(m['duration'], .1):.6f},scale=96:54:force_original_aspect_ratio=increase,crop=96:54,tile={n}x1:nb_frames={n}",
                              "-frames:v", 1, "-f", "image2", "-c:v", "mjpeg", tmp], check=False, low=True)
                    if tmp.exists():
                        os.replace(tmp, strip)
            if m["has_audio"] and not self.file(m, ".json").exists():
                self.peaks(m, out)
            m["status"] = "ready"
        except Exception as e:
            m["status"], m["error"] = "error", str(e)[-300:]
        self.changed()

    def peaks(self, m, path):
        """40 loudness peaks per second, 0-100."""
        p = subprocess.Popen([self.ff, "-v", "error", "-nostdin", "-i", str(path), "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                             stdout=subprocess.PIPE, creationflags=LOW)
        out = []
        while True:
            b = p.stdout.read(400)
            if len(b) < 2:
                break
            a = array.array("h", b[:len(b) // 2 * 2])
            out.append(round(max(max(a), -min(a)) / 327.68))
        p.wait()
        self.file(m, ".json").write_text(json.dumps(out))

    # ---- things Claude looks at
    def sheet(self, m, out, start=0, end=None, count=20):
        if m["kind"] == "image":
            self.run(["-y", "-i", self.src(m), "-vf", "scale=960:-2", "-frames:v", 1, out])
            return [0]
        end = min(end or m["duration"], m["duration"])
        count = max(1, min(40, int(count)))
        step = max(0.04, (end - start) / count)
        src = self.file(m, ".mp4") if m["status"] == "ready" else self.src(m)
        self.run(["-y", "-ss", f(start), "-t", f(end - start), "-i", src, "-vf",
                  f"fps={1 / step:.6f}:round=up,scale=320:-2,tile=5x{(count + 4) // 5}:nb_frames={count}:padding=4", "-frames:v", 1, out])
        return [round(start + step * i, 2) for i in range(count)]

    def silences(self, m, level=-35, minimum=0.4):
        _, e = self.run(["-i", self.src(m), "-vn", "-af", f"silencedetect=n={float(level)}dB:d={float(minimum)}", "-f", "null", "-"])
        a = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", e)]
        b = [float(x) for x in re.findall(r"silence_end: (-?[\d.]+)", e)]
        b += [m["duration"]] * (len(a) - len(b))
        return [[round(max(0, x), 3), round(y, 3)] for x, y in zip(a, b)]

    # ---- drawing the timeline
    def ass(self, p, a, b):
        st = p["settings"]
        H, W, cap = st["height"], st["width"], st["caption"]
        size = H * cap["size"] / 100
        c = cap["color"]
        col = f"&H00{c[5:7]}{c[3:5]}{c[1:3]}".upper()

        def ts(t):
            cs = max(0, round(t * 100))
            return f"{cs // 360000}:{cs // 6000 % 60:02}:{cs // 100 % 60:02}.{cs % 100:02}"
        rows = []
        for k in p["clips"].values():
            if k["track"] == "C1" and k["start"] < b and k["start"] + k["dur"] > a:
                t = k["text"].upper() if cap["upper"] else k["text"]
                t = t.replace("\\", "/").replace("{", "(").replace("}", ")").replace("\r", "").replace("\n", "\\N")
                rows.append(f"Dialogue: 0,{ts(k['start'] - a)},{ts(k['start'] + k['dur'] - a)},C,,0,0,0,,{t}")
        if not rows:
            return None
        face = next((x["ass"] for x in FONTS if x["family"] == cap["font"] and x["style"] == "normal"), "Arial")
        return (f"[Script Info]\nScriptType: v4.00+\nPlayResX: {W}\nPlayResY: {H}\nWrapStyle: 0\nScaledBorderAndShadow: yes\n\n[V4+ Styles]\n"
                "Format: Name,Fontname,Fontsize,PrimaryColour,OutlineColour,BackColour,Bold,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV\n"
                f"Style: C,{face},{size * 1.12:.1f},{col},&H00000000,&H90000000,{-1 if face == 'Arial' else 0},1,{size * .07 if cap['outline'] else 0:.1f},{0 if cap['outline'] else size * .03:.1f},2,{W * .06:.0f},{W * .06:.0f},{H * (100 - cap['pos']) / 100:.0f}\n\n"
                "[Events]\nFormat: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text\n" + "\n".join(rows) + "\n")

    def graph(self, p, a, frames, work, tag):
        """FFmpeg inputs and filters for timeline time a, lasting a number of frames."""
        st = p["settings"]
        W, H, fps = st["width"], st["height"], st["fps"]
        dur = frames / fps
        args = ["-f", "lavfi", "-i", f"color=c=black:s={W}x{H}:r={fps}:d={f(dur)}"]
        chain, last, n = [], "0:v", 0
        for track in ("V1", "V2", "V3", "V4", "G1"):
            for c in p["clips"].values():
                if c["track"] != track or c["start"] > a + .4 / fps or c["start"] + c["dur"] < a + .6 / fps:
                    continue
                n += 1
                off = max(0, a - c["start"])
                fades = c["fade_in"] or c["fade_out"]
                done = self.studio.ready(p, c) if self.studio else None
                if track == "G1":
                    if not done:
                        raise RuntimeError(f"The design {c['name']} isn't ready")
                    args += ["-c:v", "libvpx-vp9", "-ss", f(c.get("skip", 0) + off), "-t", f(dur + 1), "-i", done]
                    fl, x, y, clear = f"[{n}:v]fps={fps}:start_time=0,scale={W}:{H}:flags=bicubic,setsar=1", "0", "0", True
                    c = {**c, "opacity": 1}
                else:
                    m = self.items.get(c["media"])
                    if not m:
                        raise RuntimeError("A clip's file is missing from the Source folder")
                    clear = not done and m["name"].lower().endswith((".png", ".webp"))
                    if done:
                        args += ["-ss", f(off), "-t", f(dur + 1), "-i", done]
                        fl = f"[{n}:v]fps={fps}:start_time=0"
                    elif m["kind"] == "image":
                        args += ["-loop", 1, "-framerate", fps, "-t", f(dur), "-i", self.src(m)]
                        fl = f"[{n}:v]fps={fps}:start_time=0"
                    else:
                        args += ["-ss", f(c["in"] + off * c["speed"]), "-t", f((dur + 1) * c["speed"]), "-i", self.src(m)]
                        fl = f"[{n}:v]{self.tone(m)}" + (f"setpts=(PTS-STARTPTS)/{c['speed']}," if c["speed"] != 1 else "") + f"fps={fps}:start_time=0"
                    bx, by, bw, bh = [round(v * k) for v, k in zip(c["box"] or [0, 0, 1, 1], (W, H, W, H))]
                    r = (max if c["fit"] == "cover" else min)(bw / m["width"], bh / m["height"]) * c["scale"]
                    w, h = max(2, round(m["width"] * r / 2) * 2), max(2, round(m["height"] * r / 2) * 2)
                    fl += f",scale={w}:{h}:flags=lanczos" + (":out_color_matrix=bt709:out_range=tv" if m["kind"] == "image" and not done else "") + ",setsar=1"
                    if c["box"]:
                        cw, ch = min(w, bw), min(h, bh)
                        cx, cy = min(w - cw, max(0, (w - cw) / 2 - c["x"] * bw)), min(h - ch, max(0, (h - ch) / 2 - c["y"] * bh))
                        fl += f",crop={cw}:{ch}:{cx:.0f}:{cy:.0f}:exact=1"
                        x, y = str(bx + round((bw - cw) / 2)), str(by + round((bh - ch) / 2))
                    else:
                        # a picture that covers the frame can be shifted, but never far enough to show black
                        x, y = (str(round(min(0, max(full - size, v)))) if c["fit"] == "cover" and size >= full else str(round(v))
                                for full, size, v in ((W, w, (W - w) / 2 + c["x"] * W), (H, h, (H - h) / 2 + c["y"] * H)))
                    T = f"(t+{f(off)})"
                    for key, rate in (("enter", f"pow(1-min({T}/{{d}},1),4)"), ("exit", f"pow(max(0,min(1,({T}-{f(c['dur'])}+{{d}})/{{d}})),3)")):
                        v = c.get(key)
                        if v:
                            k = rate.format(d=f(min(v["dur"], c["dur"])))
                            move = f"{'-' if v['from'] in ('left', 'top') else '+'}{'W' if v['from'] in ('left', 'right') else 'H'}*{k}"
                            if v["from"] in ("left", "right"):
                                x += move
                            else:
                                y += move
                if clear or fades or c["opacity"] < 1:
                    fl += f",format=yuva420p,setpts=PTS+{f(off)}/TB"
                    if c["fade_in"]:
                        fl += f",fade=t=in:st=0:d={f(c['fade_in'])}:alpha=1"
                    if c["fade_out"]:
                        fl += f",fade=t=out:st={f(max(0, c['dur'] - c['fade_out']))}:d={f(c['fade_out'])}:alpha=1"
                    if c["opacity"] < 1:
                        fl += f",colorchannelmixer=aa={c['opacity']}"
                    fl += f",setpts=PTS-{f(off)}/TB"
                chain.append(fl + f"[l{n}]")
                chain.append(f"[{last}][l{n}]overlay=x='{x}':y='{y}':eof_action=repeat[o{n}]")
                last = f"o{n}"
        ass = self.ass(p, a, a + dur)
        tail = "format=yuv420p"
        if ass:
            fonts = Path(work) / "fonts"
            if not fonts.exists():
                fonts.mkdir()
                for t in (Path(__file__).parent / "fonts").glob("*.ttf"):
                    shutil.copy(t, fonts)
            (Path(work) / f"{tag}.ass").write_text(ass, encoding="utf8")
            tail = f"ass={tag}.ass:fontsdir=fonts," + tail
        chain.append(f"[{last}]{tail}[out]")
        return args + ["-filter_complex", ";".join(chain), "-map", "[out]"]

    def look(self, p, times, out, work):
        """One picture of the finished edit, or a sheet of several."""
        if len(times) == 1:
            return self.frame(p, times[0], out, work, 1080)
        tmp = Path(work) / f"set-{Path(out).stem}"
        tmp.mkdir()
        try:
            for i, t in enumerate(times):
                self.frame(p, t, tmp / f"{i:02}.jpg", tmp, 640)
            wide = p["settings"]["width"] > p["settings"]["height"]
            cols = min(3 if wide else 5, len(times))
            self.run(["-y", "-framerate", 1, "-i", tmp / "%02d.jpg", "-vf", f"scale={480 if wide else 320}:-2,tile={cols}x{-(-len(times) // cols)}:padding=6", "-frames:v", 1, "-q:v", 3, out])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def frame(self, p, t, out, work, widest=1920):
        fps = p["settings"]["fps"]
        a = round(t * fps) / fps
        tag = Path(out).stem
        self.run([*(["-y"]), *self.graph(p, a, 1, work, tag), "-frames:v", 1, "-q:v", 2, "-s", self.small(p, widest), out], cwd=work)

    def small(self, p, widest):
        w, h = p["settings"]["width"], p["settings"]["height"]
        k = min(1, widest / w)
        return f"{round(w * k / 2) * 2}x{round(h * k / 2) * 2}"

    def pick_encoder(self):
        """Use Intel's hardware encoder when it really works on this machine."""
        if not self.encoder:
            _, e = self.run(["-f", "lavfi", "-i", "testsrc2=s=1280x720:d=0.5", "-pix_fmt", "nv12", "-c:v", "h264_qsv", "-global_quality", 20, "-f", "null", "-"], check=False)
            ok = re.search(r"frame=\s*1\d", e) and "Error" not in e
            self.encoder = "h264_qsv" if ok else "libx264"
        return self.encoder

    def export(self, p, out, progress, cancelled, loud=True):
        work = self.cache / ("export-" + hashlib.sha1(str(time.time()).encode()).hexdigest()[:8])
        work.mkdir()
        try:
            try:
                self._export(p, out, progress, cancelled, loud, work, self.pick_encoder())
            except RuntimeError:
                if self.encoder != "h264_qsv":
                    raise
                self.encoder = "libx264"        # hardware failed part-way: start again in software
                self._export(p, out, progress, cancelled, loud, work, "libx264")
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def _export(self, p, out, progress, cancelled, loud, work, enc):
        fps = p["settings"]["fps"]
        clips = list(p["clips"].values())
        fr = lambda t: round(t * fps)
        total = max(fr(c["start"] + c["dur"]) for c in clips)
        cuts = {0, total}
        for c in clips:
            if c["track"][0] in "VG":
                cuts |= {fr(c["start"]), fr(c["start"] + c["dur"])}
        cuts = sorted(cuts)
        q = (["-c:v", "h264_qsv", "-global_quality", 20, "-preset", "medium", "-pix_fmt", "nv12"] if enc == "h264_qsv"
             else ["-c:v", "libx264", "-crf", 18, "-preset", "veryfast", "-pix_fmt", "yuv420p"])
        names = []
        for i, (a, b) in enumerate(zip(cuts, cuts[1:])):
            name = f"s{i:04}.mp4"
            args = [*self.graph(p, a / fps, b - a, work, f"s{i:04}"), "-frames:v", b - a, *q, "-g", fps * 2, "-bf", 0,
                    "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                    "-video_track_timescale", fps * 1000, name]
            self.watch_run(args, work, lambda n, a=a: progress(.9 * (a + n) / total), cancelled)
            names.append(name)
        (work / "list.txt").write_text("".join(f"file '{n}'\n" for n in names))
        audio = self.mix(clips, work, cancelled)
        progress(.94)
        args = ["-y", "-f", "concat", "-i", "list.txt"]
        if audio:
            args += ["-i", audio, "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "192k", "-ar", 48000]
            af = "apad"
            if loud:
                _, e = self.run(["-i", audio, "-af", "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"], cwd=work)
                j = json.loads(e[e.rindex("{"):e.rindex("}") + 1])
                if "inf" not in j["input_i"] and float(j["input_i"]) > -60:
                    af = (f"loudnorm=I=-14:TP=-1.5:LRA=11:linear=true:measured_I={j['input_i']}:measured_TP={j['input_tp']}:"
                          f"measured_LRA={j['input_lra']}:measured_thresh={j['input_thresh']}:offset={j['target_offset']},apad")
            args += ["-af", af]
        self.run([*args, "-c:v", "copy", "-t", f(total / fps), "-movflags", "+faststart", "final.mp4"], cwd=work)
        if cancelled():
            raise Cancelled()
        shutil.move(str(work / "final.mp4"), out)
        progress(1)

    def watch_run(self, args, cwd, tick, cancelled):
        with open(Path(cwd) / "err.txt", "w+b") as err:
            p = subprocess.Popen([self.ff, "-hide_banner", "-v", "error", "-nostdin", "-y", "-progress", "pipe:1", *map(str, args)],
                                 stdout=subprocess.PIPE, stderr=err, cwd=cwd, creationflags=LOW)
            for line in p.stdout:
                if cancelled():
                    p.kill()
                    p.wait()
                    raise Cancelled()
                if line.startswith(b"frame="):
                    tick(int(line[6:].strip() or 0))
            if p.wait():
                err.seek(0)
                raise RuntimeError("FFmpeg: " + err.read().decode("utf8", "replace").strip()[-400:])

    def mix(self, clips, work, cancelled):
        """Mix in groups of 20 so long timelines don't open hundreds of files at once."""
        s = [c for c in clips if c["track"] not in ("C1", "G1") and c["volume"] > 0 and self.items.get(c["media"], {}).get("has_audio")]
        s.sort(key=lambda c: (c["track"], c["start"]))
        parts = []
        for g in range(0, len(s), 20):
            if cancelled():
                raise Cancelled()
            grp = s[g:g + 20]
            t0 = min(c["start"] for c in grp)
            args, chain = [], []
            for i, c in enumerate(grp):
                args += ["-ss", f(c["in"]), "-t", f(c["dur"] * c["speed"]), "-i", self.src(self.items[c["media"]])]
                fi, fo = max(.008, c["fade_in"]), max(.008, c["fade_out"])      # tiny fades stop clicks at cuts
                chain.append(f"[{i}:a:0]aresample=48000:first_pts=0,aformat=sample_fmts=fltp:channel_layouts=stereo,volume={c['volume']},{tempo(c['speed'])}"
                             f"afade=t=in:d={f(fi)},afade=t=out:st={f(max(0, c['dur'] - fo))}:d={f(fo)},"
                             f"adelay={round((c['start'] - t0) * 48000)}S:all=1[a{i}]")
            chain.append("".join(f"[a{i}]" for i in range(len(grp))) + f"amix=inputs={len(grp)}:normalize=0:dropout_transition=0[m]")
            name = f"m{g}.wav"
            self.run(["-y", *args, "-filter_complex", ";".join(chain), "-map", "[m]", "-c:a", "pcm_f32le", name], cwd=work, low=True)
            parts.append((name, t0))
        if not parts:
            return None
        args = [x for n, _ in parts for x in ("-i", n)]
        chain = [f"[{i}:a]adelay={round(t * 48000)}S:all=1[d{i}]" for i, (_, t) in enumerate(parts)]
        chain.append("".join(f"[d{i}]" for i in range(len(parts))) + f"amix=inputs={len(parts)}:normalize=0:dropout_transition=0[m]")
        self.run(["-y", *args, "-filter_complex", ";".join(chain), "-map", "[m]", "-c:a", "pcm_f32le", "mix.wav"], cwd=work, low=True)
        return "mix.wav"
