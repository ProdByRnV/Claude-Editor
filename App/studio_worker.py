"""The heavy picture work, run as a separate low-priority program so the editor stays smooth.
python studio_worker.py finish|shots|beats JOB.json"""
import json
import os
import subprocess
import sys
from pathlib import Path

job = json.loads(Path(sys.argv[2]).read_text(encoding="utf8"))
if job.get("lib"):
    sys.path.insert(0, job["lib"])
import cv2  # noqa: E402
import numpy as np  # noqa: E402

cv2.setNumThreads(job.get("threads", 3))
HIDE = 0x08004000 if os.name == "nt" else 0
FF = job["ffmpeg"]


def say(x):
    print(f"@{x:.3f}", flush=True)


def reader(vf, size, start=0, dur=None, pix="bgr24"):
    """Yield frames from FFmpeg."""
    ch = 1 if pix == "gray" else 3
    n = size[0] * size[1] * ch
    src = ["-loop", "1", "-framerate", "30"] if job.get("still") else []
    args = [FF, "-v", "error", "-nostdin", "-ss", f"{start:.6f}", *(["-t", f"{dur:.6f}"] if dur else []), *src, "-i", job["src"],
            "-map", "0:v:0", "-vf", vf, "-f", "rawvideo", "-pix_fmt", pix, "-"]
    p = subprocess.Popen(args, stdout=subprocess.PIPE, creationflags=HIDE, bufsize=n)
    try:
        while True:
            d = p.stdout.read(n)
            if len(d) < n:
                return
            yield np.frombuffer(d, np.uint8).reshape(size[1], size[0], ch) if ch == 3 else np.frombuffer(d, np.uint8).reshape(size[1], size[0])
    finally:
        p.stdout.close()
        p.kill()
        p.wait()


def smooth(x, a, b):
    x = np.clip((x - a) / (b - a), 0, 1)
    return x * x * (3 - 2 * x)


def lab(im):
    return cv2.cvtColor(im.astype(np.float32) / 255, cv2.COLOR_BGR2LAB)


# ---- colour
def reading(frames):
    """What plain, bright, uncoloured areas look like in this shot, and how light and dark it runs."""
    x = lab(np.concatenate(frames))
    L, ch = x[..., 0], np.hypot(x[..., 1], x[..., 2])
    m = (L > np.percentile(L, 45)) & (ch < np.percentile(ch, 60))
    if m.sum() < 50:
        m = L > np.percentile(L, 45)
    a, b = float(np.median(x[m][:, 1])), float(np.median(x[m][:, 2]))
    return {"neutral": [round(a, 2), round(b, 2)], "sure": round(float(1 - smooth(np.hypot(a, b), 9, 18)), 2),
            "low": float(np.percentile(L, .3)), "high": float(np.percentile(L, 99)), "mid": float(np.median(L))}


def grade(im, look, r):
    x = lab(im)
    L, a, b = x[..., 0], x[..., 1], x[..., 2]
    na, nb = look.get("neutral") or r["neutral"]
    sure = 1 if look.get("neutral") else r["sure"]
    k = look["match"] * sure
    warm = look["warmth"] * 15
    da, db = np.clip(-na * k - .4 * k, -8, 8), np.clip(-nb * k, -14, 14) + warm * (1 if k > .3 else .5)
    a, b = a + da, b + db
    if k > .3 and warm > 1:         # window light on plain cloth or paper turns blue: settle only those areas
        sl, sa, sb = (cv2.resize(v, None, fx=.25, fy=.25, interpolation=cv2.INTER_AREA) for v in (L, a, b))
        t = smooth(warm - sb, 0, 6) * (1 - smooth(np.hypot(sa, sb), 5, 11)) * smooth(sl, 45, 62)
        t = cv2.resize(cv2.GaussianBlur(t.astype(np.float32), (0, 0), 2), (L.shape[1], L.shape[0]))
        b = b + (warm * .8 - b) * .65 * t
    centre = warm if k > .3 else 0
    a, b = a * look["color"], centre + (b - centre) * look["color"]
    lo, hi = r["low"] - 9, r["high"] + 5
    lo, hi = max(-5, min(lo, 25)), min(105, max(hi, 70))
    line = np.linspace(0, 100, 4097, dtype=np.float32)
    t = np.clip((line - lo) / (hi - lo), 0, 1)
    mid = float(np.clip((r["mid"] - lo) / (hi - lo), .12, .88))
    want = float(np.clip(mid + look["bright"] * .32 * smooth(np.float32(mid), 0, .55), .08, .84))
    t = t ** (np.log(want) / np.log(mid))
    c = look["contrast"]
    t = t + c * (t * t * (3 - 2 * t) - t) if c >= 0 else t + c * .5 * (t - .55)
    base = 9 - 6 * max(0, c)
    curve = base + (97 - base) * t
    L = curve[np.clip(L * 40.96, 0, 4096).astype(np.uint16)].astype(np.float32)
    if look["glow"]:
        s = cv2.GaussianBlur(cv2.resize(np.clip(L - 78, 0, 30), None, fx=.125, fy=.125), (0, 0), 10)
        L = L + look["glow"] * cv2.resize(s, (L.shape[1], L.shape[0]))
    if look["crisp"]:
        L = L + look["crisp"] * (L - cv2.GaussianBlur(L, (0, 0), 1.6))
    out = cv2.cvtColor(np.dstack([np.clip(L, 0, 100), a, b]).astype(np.float32), cv2.COLOR_LAB2BGR)
    return np.clip(out * 255 + .5, 0, 255).astype(np.uint8)


# ---- movement
def camera_path(size, start, dur, fps):
    w, h = size[0] // 2 // 2 * 2, size[1] // 2 // 2 * 2
    path, prev = [np.zeros(4)], None
    for g in reader(f"{job['vf']},scale={w}:{h}", (w, h), start, dur, "gray"):
        if prev is not None:
            step = np.zeros(4)
            p = cv2.goodFeaturesToTrack(prev, 400, .01, 10)
            if p is not None and len(p) > 12:
                q, ok, _ = cv2.calcOpticalFlowPyrLK(prev, g, p, None, winSize=(31, 31))
                ok = ok.ravel() == 1
                if ok.sum() > 12:
                    M, _ = cv2.estimateAffinePartial2D(p[ok], q[ok])
                    if M is not None:
                        c = np.array([w / 2, h / 2])
                        move = M[:, :2] @ c + M[:, 2] - c
                        step = np.array([move[0] * 2, move[1] * 2, np.arctan2(M[1, 0], M[0, 0]), np.log(max(1e-3, np.hypot(M[0, 0], M[1, 0])))])
            path.append(path[-1] + step)
        prev = g
    P = np.array(path)
    t = np.arange(len(P)) / fps
    if len(P) < 4:
        return np.zeros_like(P)
    if t[-1] <= 3:                  # a short shot becomes one clean camera move
        u = np.linspace(-1, 1, len(P))
        S = np.stack([np.polyval(np.polyfit(u, P[:, i], 2), u) for i in range(4)], 1)
    else:
        n = int(.75 * fps)
        kern = np.exp(-.5 * (np.arange(-2 * n, 2 * n + 1) / n) ** 2)
        kern /= kern.sum()
        pad = np.concatenate([2 * P[0] - P[1:2 * n + 1][::-1], P, 2 * P[-1] - P[-2 * n - 1:-1][::-1]]) if len(P) > 2 * n + 1 else np.pad(P, ((2 * n, 2 * n), (0, 0)), "edge")
        S = np.stack([np.convolve(pad[:, i], kern, "same") for i in range(4)], 1)[2 * n:2 * n + len(P)]
    lim = np.array([size[0] * .055, size[1] * .045, .03, .04])
    return np.clip(S - P, -lim, lim) * job["steady"]


def finish():
    W, H = job["size"]
    fps, out_fps, speed = job["fps"], job["out_fps"], job["speed"]
    start, count = job["in"], job["frames"]
    need = (count - 1) / out_fps * speed + 2.5 / fps
    vf = job["vf"]
    say(.01)
    small = (W // 8 // 2 * 2, H // 8 // 2 * 2)
    look, r = job.get("look"), None
    if look:
        r = reading(list(reader(f"{vf},fps={max(1, min(fps, 8 / max(need, .1))):.4f},scale={small[0]}:{small[1]}", small, start, need))[:12])
    fix = camera_path((W, H), start, need, fps) if job["steady"] else None
    say(.12)
    push = job.get("push") or [1, 1]
    zoom = 1 + .10 * job["steady"]
    enc = subprocess.Popen([FF, "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(out_fps), "-i", "-",
                            "-filter_complex", "[0:v]scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,split[a][b];[b]scale='if(gt(iw,ih),-2,min(540,iw))':'if(gt(iw,ih),min(540,ih),-2)'[c]",
                            "-map", "[c]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-g", "10", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                            "-color_range", "tv", "-movflags", "+faststart", "-f", "mp4", job["view"], "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "14", "-g", "15",
                            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv", "-movflags", "+faststart", "-f", "mp4", job["out"]],
                           stdin=subprocess.PIPE, creationflags=HIDE)
    src = reader(vf, (W, H), start, need)
    dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
    half = (W // 2, H // 2)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    a, i, b, flow = next(src, None), 0, None, None
    if a is None:
        raise SystemExit("No picture at this point in the file")
    b = next(src, None)

    def warp(im, n, j):
        z = zoom * (push[0] + (push[1] - push[0]) * (lambda u: u * u * (3 - 2 * u) * .35 + u * .65)(j / max(1, count - 1)))
        d = np.zeros(4)
        if fix is not None:
            lo, hi, k = min(int(n), len(fix) - 1), min(int(n) + 1, len(fix) - 1), n - int(n)
            d = fix[lo] * (1 - k) + fix[hi] * k
        if z == 1 and not d.any():
            return im
        s = np.exp(d[3]) * z
        c, k = np.cos(d[2]) * s, np.sin(d[2]) * s
        M = np.array([[c, -k, 0], [k, c, 0]])
        M[:, 2] = [W / 2 + d[0] * z - c * W / 2 + k * H / 2, H / 2 + d[1] * z - k * W / 2 - c * H / 2]
        return cv2.warpAffine(im, M, (W, H), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT)

    def tween(p, q, t):
        nonlocal flow
        if flow is None:
            g, k = (cv2.resize(cv2.cvtColor(v, cv2.COLOR_BGR2GRAY), half, interpolation=cv2.INTER_AREA) for v in (p, q))
            f, back = dis.calc(g, k, None), dis.calc(k, g, None)
            seen = cv2.remap(k, xx[:half[1], :half[0]] + f[..., 0], yy[:half[1], :half[0]] + f[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            miss = float(np.abs(seen.astype(np.float32) - g).mean()) / max(6.0, float(np.abs(k.astype(np.float32) - g).mean()))
            flow = (miss < .9, cv2.resize(f, (W, H)) * 2, cv2.resize(back, (W, H)) * 2)
        ok, f, back = flow
        if not ok:                                  # the shot changes too much to invent a frame between
            return p if t < .5 else q
        u = cv2.remap(p, xx - t * f[..., 0], yy - t * f[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        v = cv2.remap(q, xx - (1 - t) * back[..., 0], yy - (1 - t) * back[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        return cv2.addWeighted(u, 1 - t, v, t, 0)

    for j in range(count):
        at = j / out_fps * speed * fps
        n = int(at + 1e-6)
        while i < n and b is not None:
            a, b, i, flow = b, next(src, None), i + 1, None
        t = at - i
        if b is not None and speed < 1 and .06 < t < .94:
            im = warp(tween(a, b, t), i + t, j)
        else:
            near, k = (b, i + 1) if b is not None and t > .5 else (a, i)
            im = warp(near, k, j)
        if look:
            im = grade(im, look, r)
        try:
            enc.stdin.write(im.tobytes())
        except OSError:
            break
        if j % 5 == 0:
            say(.12 + .87 * j / count)
    enc.stdin.close()
    if enc.wait():
        raise SystemExit("The finished shot could not be saved")
    Path(job["out"] + ".json").write_text(json.dumps({"reading": r}))


# ---- finding the good moments
def shots():
    w, h = job["size"]
    fps, step = 10, .5
    rows, prev = [], None
    for n, im in enumerate(reader(f"{job['vf']},fps={fps},scale={w}:{h}", (w, h))):
        g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
        move = shake = 0
        if prev is not None:
            p = cv2.goodFeaturesToTrack(prev, 150, .01, 8)
            if p is not None and len(p) > 8:
                q, ok, _ = cv2.calcOpticalFlowPyrLK(prev, g, p, None)
                d = (q - p)[ok == 1]
                if len(d) > 8:
                    m = np.median(d, axis=0)
                    move, shake = float(np.hypot(*m)) / w * 100 * fps, m / w * 100 * fps
        rows.append((n / fps, float(cv2.Laplacian(g, cv2.CV_64F).var()), move, *(shake if isinstance(shake, np.ndarray) else (0, 0)), float(g.mean()) / 2.55))
        prev = g
    if not rows:
        raise SystemExit("No picture found")
    R = np.array(rows)
    top = np.percentile(R[:, 1], 95) or 1
    table = []
    for t in np.arange(0, R[-1, 0] + .01, step):
        k = R[(R[:, 0] >= t) & (R[:, 0] < t + step)]
        if len(k):
            table.append([round(float(t), 2), round(100 * float(k[:, 1].min()) / top), round(float(k[:, 2].mean())), round(float(k[:, 5].mean()))])
    found = []
    for span in (2.0, 1.2, .8):
        for t in np.arange(0, max(.01, R[-1, 0] - span + .1), .1):
            k = R[(R[:, 0] >= t) & (R[:, 0] <= t + span)]
            if len(k) < 3:
                continue
            jerk = float(np.abs(np.diff(k[:, 3:5], axis=0)).mean())
            worst = float(np.percentile(k[:, 1], 10)) / top
            found.append((worst * 100 - .35 * float(k[:, 2].mean()) - .5 * jerk + 14 * span, float(t), span, worst, float(k[:, 2].mean())))
    best = []
    for s, t, span, worst, move in sorted(found, reverse=True):
        if worst > .22 and all(t + span <= x["start"] + .05 or t >= x["start"] + x["dur"] - .05 for x in best):
            best.append({"start": round(t, 2), "dur": span, "sharp": round(100 * worst), "move": round(move), "score": round(s)})
        if len(best) == 8:
            break
    Path(job["out"]).write_text(json.dumps({"sharpness": round(top), "every_half_second": table, "best": best}))


def beats():
    rate, hop = 22050, 512
    p = subprocess.run([FF, "-v", "error", "-nostdin", "-i", job["src"], "-vn", "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"], stdout=subprocess.PIPE, creationflags=HIDE)
    x = np.frombuffer(p.stdout, np.float32)
    if len(x) < rate * 2:
        raise SystemExit("There isn't enough sound here to find a beat")
    n = (len(x) - 2048) // hop
    win = np.hanning(2048).astype(np.float32)
    prev, flux = None, np.zeros(n)
    for i in range(n):
        m = np.log1p(30 * np.abs(np.fft.rfft(x[i * hop:i * hop + 2048] * win)))
        if prev is not None:
            flux[i] = np.maximum(0, m - prev).sum()
        prev = m
    k = np.ones(43) / 43
    on = np.maximum(0, flux - np.convolve(flux, k, "same"))
    on /= on.max() or 1
    fr = rate / hop
    lags = np.arange(int(fr * 60 / 180), int(fr * 60 / 55))
    ac = np.array([(on[:-g] * on[g:]).sum() for g in lags]) * np.exp(-.5 * (np.log2(60 * fr / lags / 110) / .8) ** 2)
    lag = float(lags[ac.argmax()])
    fine = np.linspace(lag - 1, lag + 1, 81)
    grid = np.arange(n)

    def fit(g):
        ph = np.linspace(0, g, 24, endpoint=False)
        s = [np.interp(np.arange(q, n, g), grid, on).sum() for q in ph]
        return max(s), ph[int(np.argmax(s))]
    lag = max(fine, key=lambda g: fit(g)[0])
    phase = fit(lag)[1]
    out = []
    for q in np.arange(phase, n, lag):
        a = max(0, int(q - lag * .12))
        w = on[a:int(q + lag * .12) + 2]
        j = a + int(w.argmax()) if len(w) and w.max() > .15 else q
        out.append([round(float(j) / fr + 1024 / rate, 3), round(float(w.max()) if len(w) else 0, 2)])
    Path(job["out"]).write_text(json.dumps({"bpm": round(60 * fr / lag, 1), "beats": out[:800]}))


{"finish": finish, "shots": shots, "beats": beats}[sys.argv[1]]()
