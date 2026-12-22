"""Timeline model. Every change, from the person or from Claude, goes through Project.apply."""
import copy
import uuid

TRACKS = ["C1", "G1", "V4", "V3", "V2", "V1", "A1", "A2"]
VIDEO_TRACKS = ["V1", "V2", "V3", "V4"]          # bottom to top; G1 designs go above them, C1 captions on top
PROPS = {"volume": (0, 1), "fade_in": (0, 30), "fade_out": (0, 30), "scale": (0.05, 8),
         "x": (-2, 2), "y": (-2, 2), "opacity": (0, 1), "speed": (0.1, 8), "steady": (0, 1)}
DEFAULTS = {"volume": 1, "fade_in": 0, "fade_out": 0, "scale": 1, "x": 0, "y": 0, "opacity": 1, "fit": "contain",
            "speed": 1, "steady": 0, "look": None, "push": None, "box": None, "enter": None, "exit": None}
CAPTION = {"size": 5.5, "pos": 86, "color": "#ffffff", "upper": False, "font": "Arial", "outline": True}
LOOK = {"match": (0, 1), "warmth": (-1, 1), "bright": (-1, 1), "contrast": (-1, 1), "color": (0, 2), "glow": (0, 1), "crisp": (0, 1)}
LOOKS = {"natural": {"match": .9, "warmth": .35, "bright": .35, "contrast": .2, "color": 1.25, "glow": .22, "crisp": .22},
         "clean": {"match": .9, "warmth": .1, "bright": .35, "contrast": .2, "color": 1.15, "glow": 0, "crisp": .22},
         "warm": {"match": .9, "warmth": .65, "bright": .3, "contrast": .2, "color": 1.25, "glow": .25, "crisp": .2},
         "rich": {"match": .9, "warmth": .35, "bright": .15, "contrast": .5, "color": 1.4, "glow": .12, "crisp": .3},
         "soft": {"match": .9, "warmth": .35, "bright": .45, "contrast": .05, "color": 1.1, "glow": .55, "crisp": .1}}


class EditError(Exception):
    def __init__(self, msg, code="invalid"):
        super().__init__(msg)
        self.code = code


def new_id():
    return uuid.uuid4().hex[:6]


def num(v, name):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or abs(v) > 1e6:
        raise EditError(f"{name} must be a number")
    return float(v)


def used(c):
    """Seconds of footage a clip uses."""
    return c["dur"] * c.get("speed", 1)


def upgrade(d):
    """Projects from earlier versions don't have the newer settings."""
    def fill(c):
        if isinstance(c, dict) and "media" in c:
            for k, v in DEFAULTS.items():
                c.setdefault(k, v)
    d["settings"]["caption"] = {**CAPTION, **d["settings"]["caption"]}
    for c in d["clips"].values():
        fill(c)
    for e in d["history"]:
        for side in ("before", "after"):
            for k, c in e[side].items():
                fill(c)
                if k == "@settings" and c:
                    c["caption"] = {**CAPTION, **c["caption"]}
    return d


def look_of(v):
    if v is None or v == "none":
        return None
    if isinstance(v, str):
        if v not in LOOKS:
            raise EditError(f"Looks are: {', '.join(LOOKS)}")
        return dict(LOOKS[v])
    if not isinstance(v, dict):
        raise EditError("look is a name, or settings such as warmth and bright")
    out = dict(LOOKS[v.get("base", "natural")]) if v.get("base", "natural") in LOOKS else dict(LOOKS["natural"])
    for k, x in v.items():
        if k in LOOK:
            lo, hi = LOOK[k]
            out[k] = round(min(hi, max(lo, num(x, k))), 3)
        elif k == "neutral" and (x is None or isinstance(x, (list, tuple)) and len(x) == 2):
            if x:
                out[k] = [round(num(i, k), 2) for i in x]
        elif k != "base":
            raise EditError(f"Can't set look {k}")
    return out


def pair(v, name, n, lo, hi):
    if v is None:
        return None
    if not isinstance(v, (list, tuple)) or len(v) != n:
        raise EditError(f"{name} needs {n} numbers")
    v = [round(num(i, name), 4) for i in v]
    if any(not lo <= i <= hi for i in v):
        raise EditError(f"{name} values go from {lo} to {hi}")
    return v


def motion(v, name):
    if v is None:
        return None
    if not isinstance(v, dict) or v.get("from") not in ("left", "right", "top", "bottom"):
        raise EditError(f'{name} looks like {{"from": "left", "dur": 0.6}}')
    return {"from": v["from"], "dur": round(min(3, max(.1, num(v.get("dur", .6), "dur"))), 3)}


def blank(name, width=1920, height=1080, fps=30):
    return {"name": name, "settings": {"width": width, "height": height, "fps": fps, "caption": dict(CAPTION)},
            "clips": {}, "rev": 0, "touch": {}, "locks": [], "history": [], "log": []}


class Project:
    def __init__(self, data):
        self.d = data
        self.holds = {}          # clip id -> time the person's drag expires

    # ---- helpers
    @property
    def fps(self):
        return self.d["settings"]["fps"]

    def snap(self, t):
        return round(round(t * self.fps) / self.fps, 6)

    def end(self, c):
        return self.snap(c["start"] + c["dur"])

    def length(self):
        return max([self.end(c) for c in self.d["clips"].values()] or [0])

    def on(self, s, track):
        return sorted((c for c in s["clips"].values() if c["track"] == track), key=lambda c: c["start"])

    def get(self, s, cid):
        if cid not in s["clips"]:
            raise EditError(f"Clip {cid} is not on the timeline any more", "missing")
        return s["clips"][cid]

    # ---- the one way in
    def apply(self, author, op, media, base=None, now=0):
        s = {"clips": copy.deepcopy(self.d["clips"]), "settings": copy.deepcopy(self.d["settings"])}
        fn = getattr(self, "op_" + str(op.get("op")), None)
        if not fn:
            raise EditError(f"Unknown edit: {op.get('op')}")
        label, extra = fn(s, op, media)
        before, after = {}, {}
        for k in set(self.d["clips"]) | set(s["clips"]):
            a, b = self.d["clips"].get(k), s["clips"].get(k)
            if a != b:
                if b is not None:
                    b["by"] = author
                before[k], after[k] = copy.deepcopy(a), copy.deepcopy(b)
        if s["settings"] != self.d["settings"]:
            before["@settings"], after["@settings"] = copy.deepcopy(self.d["settings"]), copy.deepcopy(s["settings"])
        if not after:
            return {"label": "No change", "rev": self.d["rev"], **extra}
        self.guard(author, before, base, now)
        self.check(s, media, [k for k in after if k != "@settings" and after[k]])
        after = {k: copy.deepcopy(s["settings"] if k == "@settings" else s["clips"].get(k)) for k in after}
        h = self.d["history"]
        h[:] = [e for e in h if not (e["undone"] and e["author"] == author)]
        self.commit(author, after, label)
        h.append({"id": new_id(), "author": author, "label": label, "before": before, "after": after,
                  "undone": 0, "rev": self.d["rev"]})
        del h[:-300]
        return {"label": label, "rev": self.d["rev"], "changed": [k for k in after], **extra}

    def guard(self, author, before, base, now):
        for k, old in before.items():
            if old is None:
                continue
            if k in self.d["locks"]:
                raise EditError(f"Clip {k} is locked" if author == "claude" else "A clip this would change is locked. Unlock it first.", "locked")
            if author == "claude":
                if self.holds.get(k, 0) > now:
                    raise EditError(f"The person is moving clip {k} right now", "conflict")
                if base is not None and self.d["touch"].get(k, 0) > base:
                    raise EditError(f"The person changed {k} since you last looked; their version stays", "conflict")

    def commit(self, author, values, label):
        self.d["rev"] += 1
        rev = self.d["rev"]
        for k, v in values.items():
            if k == "@settings":
                self.d["settings"] = copy.deepcopy(v)
            elif v is None:
                self.d["clips"].pop(k, None)
                if k in self.d["locks"]:
                    self.d["locks"].remove(k)
            else:
                self.d["clips"][k] = copy.deepcopy(v)
            if author == "you":
                self.d["touch"][k] = rev
        self.d["log"].append({"rev": rev, "by": author, "label": label, "ids": list(values)[:20]})
        del self.d["log"][:-200]

    def check(self, s, media, ids):
        tracks = set()
        for k in ids:
            c = s["clips"][k]
            c["start"], c["dur"] = self.snap(c["start"]), self.snap(c["dur"])
            if c["start"] < 0:
                raise EditError("A clip can't start before 0")
            if c["dur"] < 0.99 / self.fps:
                raise EditError("A clip must be at least one frame long")
            tracks.add(c["track"])
            if "media" not in c:
                continue
            c["in"] = self.snap(c["in"])
            m = media.get(c["media"])
            if c["in"] < 0:
                raise EditError("There is no footage before the start of the file")
            if m and m["kind"] != "image" and c["in"] + used(c) > m["duration"] + 1.5 / self.fps * max(1, c["speed"]):
                raise EditError(f"{m['name']} is only {m['duration']:.2f}s long; this clip would need footage up to {c['in'] + used(c):.2f}s")
        self.no_overlap(s, tracks)

    def no_overlap(self, s, tracks):
        for t in tracks:
            row = self.on(s, t)
            for a, b in zip(row, row[1:]):
                if a["start"] + a["dur"] > b["start"] + 0.5 / self.fps:
                    raise EditError(f"Clips {a['id']} and {b['id']} would overlap on {t}", "overlap")

    # ---- undo and redo, kept separate for each author
    def undo(self, who, target, redo=False, base=None, now=0):
        if who == "claude" and target != "claude":
            raise EditError("Claude can only undo its own edits")
        word = "redo" if redo else "undo"
        pool = [e for e in self.d["history"] if e["author"] == target and bool(e["undone"]) == redo]
        if not pool:
            raise EditError(f"Nothing to {word}")
        e = max(pool, key=lambda e: e["undone"]) if redo else pool[-1]
        frm, to = (e["before"], e["after"]) if redo else (e["after"], e["before"])
        for k, v in frm.items():
            cur = self.d["settings"] if k == "@settings" else self.d["clips"].get(k)
            if cur != v:
                other = "Claude" if target == "you" else "you"
                raise EditError(f"Can't {word} \"{e['label']}\": {other} changed the same clip afterwards. "
                                "Undo that later change first.", "conflict")
        self.guard(who, frm, base, now)
        s = {"clips": copy.deepcopy(self.d["clips"])}
        for k, v in to.items():
            if k == "@settings":
                continue
            s["clips"].pop(k, None)
            if v is not None:
                s["clips"][k] = v
        try:
            self.no_overlap(s, TRACKS)
        except EditError:
            raise EditError(f"Can't {word} \"{e['label']}\": another clip is in that space now.", "conflict")
        label = f"{word.capitalize()}: {e['label']}"
        self.commit(who, to, label)
        e["undone"] = 0 if redo else self.d["rev"]
        return {"label": label, "rev": self.d["rev"], "changed": list(to)}

    def lock(self, cid, on):
        self.get(self.d, cid)
        if on and cid not in self.d["locks"]:
            self.d["locks"].append(cid)
        if not on and cid in self.d["locks"]:
            self.d["locks"].remove(cid)

    # ---- edits: each returns (label, extra result fields)
    def fresh(self, s, op, key="id"):
        cid = op.get(key) or new_id()
        if not isinstance(cid, str) or not cid.replace("_", "").replace("-", "").isalnum() or len(cid) > 24:
            raise EditError("Clip ids are letters, digits, - and _ only")
        if cid in s["clips"]:
            raise EditError(f"Clip id {cid} is already used")
        return cid

    def props(self, c, p):
        if c["track"] == "G1" and set(p) - {"fade_in", "fade_out"}:
            raise EditError("A design can only be moved, trimmed or faded here. To change how it looks, make the design again.")
        for k, v in p.items():
            if k in PROPS:
                lo, hi = PROPS[k]
                c[k] = round(min(hi, max(lo, num(v, k))), 4)
            elif k == "fit" and v in ("contain", "cover"):
                c["fit"] = v
            elif k == "look":
                c[k] = look_of(v)
            elif k == "push":
                c[k] = pair(v, "push", 2, 1, 2)
            elif k == "box":
                c[k] = pair(v, "box", 4, 0, 1)
                if c[k] and (c[k][2] < .03 or c[k][3] < .03 or c[k][0] + c[k][2] > 1.001 or c[k][1] + c[k][3] > 1.001):
                    raise EditError("box is [left, top, width, height] as parts of the frame, and must stay inside it")
            elif k in ("enter", "exit"):
                c[k] = motion(v, k)
            elif k == "text" and c["track"] == "C1":
                c["text"] = str(v)[:500]
            else:
                raise EditError(f"Can't set {k}={v}")

    def place(self, s, c, insert):
        """Put c on its track. With insert, make room by pushing later clips right."""
        row = [o for o in self.on(s, c["track"]) if o["id"] != c["id"]]
        if insert:
            tol = 0.5 / self.fps
            for o in row:
                if c["start"] < self.end(o) - tol and c["start"] + c["dur"] > o["start"] + tol:
                    c["start"] = o["start"] if c["start"] < o["start"] + o["dur"] / 2 else self.end(o)
                    break
            edge = self.snap(c["start"] + c["dur"])
            for o in row:
                if o["start"] >= c["start"] - tol:
                    if o["start"] < edge:
                        o["start"] = edge
                    edge = max(edge, self.end(o))
        s["clips"][c["id"]] = c

    def op_add(self, s, op, media):
        m = media.get(op.get("media"))
        if not m or m["folder"] != "Source" or m["kind"] == "file":
            raise EditError("Only files in the Source folder can go on the timeline")
        if not m.get("duration") and m["kind"] != "image":
            raise EditError(f"{m['name']} is still being read")
        track = op.get("track") or ("A1" if m["kind"] == "audio" else "V1")
        if track not in TRACKS or track in ("C1", "G1") or (m["kind"] == "audio" and track[0] == "V") \
                or (track[0] == "A" and not m.get("has_audio")):
            raise EditError(f"{m['name']} can't go on {track}")
        start = op.get("start")
        if start is None:
            start = max([self.end(c) for c in self.on(s, track)] or [0])
        in_ = num(op.get("in", 0), "in")
        speed = min(8, max(.1, num((op.get("props") or {}).get("speed", 1), "speed")))
        if op.get("dur") is not None:
            dur = num(op["dur"], "dur")
        else:
            dur = 4 if m["kind"] == "image" else int((m["duration"] - in_) / speed * self.fps + 1e-6) / self.fps
        c = {"id": self.fresh(s, op), "track": track, "media": m["id"], "start": self.snap(max(0, num(start, "start"))),
             "in": self.snap(in_), "dur": self.snap(dur), **DEFAULTS}
        self.props(c, op.get("props") or {})
        self.place(s, c, op.get("insert"))
        return f"Add {m['name']}", {"id": c["id"]}

    def caption(self, s, op):
        text = str(op.get("text", "")).strip()[:500]
        if not text:
            raise EditError("A caption needs text")
        return {"id": self.fresh(s, op), "track": "C1", "start": self.snap(max(0, num(op.get("start"), "start"))),
                "dur": self.snap(num(op.get("dur", 2), "dur")), "text": text}

    def op_caption(self, s, op, media):
        c = self.caption(s, op)
        self.place(s, c, op.get("insert"))
        return f"Caption \"{c['text'][:24]}\"", {"id": c["id"]}

    def op_captions(self, s, op, media):
        if op.get("replace"):
            for c in self.on(s, "C1"):
                del s["clips"][c["id"]]
        items = op.get("items") or []
        for it in items:
            c = self.caption(s, it)
            s["clips"][c["id"]] = c
        return f"{'Replace' if op.get('replace') else 'Add'} captions ({len(items)})", {}

    def op_design(self, s, op, media):
        """The page itself is stored by the server; the timeline keeps its fingerprint."""
        old = s["clips"].get(op.get("id") or "")
        name = str(op.get("name") or "Design")[:60]
        if old and old["track"] == "G1":
            old.update(design=op["design"], name=name)
            old.pop("skip", None)
            old.pop("total", None)
            for k in ("start", "dur"):
                if op.get(k) is not None:
                    old[k] = self.snap(num(op[k], k))
            return f"Redesign {name}", {"id": old["id"]}
        c = {"id": self.fresh(s, op), "track": "G1", "design": op["design"], "name": name, "start": self.snap(max(0, num(op.get("start"), "start"))),
             "dur": self.snap(num(op.get("dur", 3), "dur")), "fade_in": 0, "fade_out": 0}
        self.place(s, c, op.get("insert"))
        return f"Design {name}", {"id": c["id"]}

    def op_move(self, s, op, media):
        items = op.get("items") or [op]
        for it in items:
            c = self.get(s, it.get("id"))
            track = it.get("track") or c["track"]
            if track != c["track"]:
                m = media.get(c.get("media")) or {}
                if track not in TRACKS or {"C1", "G1"} & {track, c["track"]} or (track[0] == "V" and m.get("kind") == "audio") \
                        or (track[0] == "A" and not m.get("has_audio")):
                    raise EditError(f"That clip can't go on {track}")
                c["track"] = track
            if it.get("start") is not None:
                c["start"] = self.snap(max(0, num(it["start"], "start")))
            if len(items) == 1:
                self.place(s, c, op.get("insert"))
        return ("Move clip" if len(items) == 1 else f"Move {len(items)} clips"), {}

    def op_trim(self, s, op, media):
        c = self.get(s, op.get("id"))
        for k in ("start", "in", "dur"):
            if op.get(k) is not None and (k != "in" or "media" in c):
                c[k] = num(op[k], k)
        return "Trim clip", {}

    def split(self, s, c, at, nid=None):
        at = self.snap(at)
        if not c["start"] + 0.5 / self.fps < at < self.end(c) - 0.5 / self.fps:
            raise EditError("The split point must be inside the clip")
        r = copy.deepcopy(c)
        r["id"] = nid or new_id()
        left = self.snap(at - c["start"])
        r["start"], r["dur"] = at, self.snap(c["dur"] - left)
        c["dur"] = left
        if c["track"] != "C1":
            c["fade_out"], r["fade_in"] = 0, 0
        if c["track"] == "G1":
            r["total"] = c["total"] = c.get("total", self.snap(left + r["dur"]))
            r["skip"] = self.snap(c.get("skip", 0) + left)
        if "media" in c:
            r["in"] = self.snap(c["in"] + left * c["speed"])
            c["exit"], r["enter"] = None, None
            if c["push"]:
                m = round(c["push"][0] + (c["push"][1] - c["push"][0]) * left / (left + r["dur"]), 4)
                c["push"], r["push"] = [c["push"][0], m], [m, c["push"][1]]
        s["clips"][r["id"]] = r
        return r

    def op_split(self, s, op, media):
        c = self.get(s, op.get("id"))
        r = self.split(s, c, num(op.get("at"), "at"), self.fresh(s, op, "new_id"))
        return "Split clip", {"id": r["id"]}

    def cut(self, s, a, b, tracks):
        a, b = self.snap(a), self.snap(b)
        tol = 0.5 / self.fps
        for t in tracks:
            for c in self.on(s, t):
                if c["start"] + tol < a < self.end(c) - tol:
                    c = self.split(s, c, a)
                if c["start"] + tol < b < self.end(c) - tol:
                    c = self.split(s, c, b)
            for c in self.on(s, t):
                if c["start"] >= a - tol and self.end(c) <= b + tol:
                    del s["clips"][c["id"]]
                elif c["start"] >= b - tol:
                    c["start"] = self.snap(c["start"] - (b - a))

    def op_cut_range(self, s, op, media):
        a, b = num(op.get("start"), "start"), num(op.get("end"), "end")
        if not 0 <= a < b:
            raise EditError("The end must be after the start")
        tracks = op.get("tracks") or ["V1", "V2", "V3", "V4", "G1", "C1"]
        if any(t not in TRACKS for t in tracks):
            raise EditError("Unknown track")
        self.cut(s, a, b, tracks)
        return f"Cut {b - a:.1f}s and close the gap", {}

    def op_delete(self, s, op, media):
        ids = op.get("ids") or [op.get("id")]
        clips = sorted((self.get(s, i) for i in ids), key=lambda c: -c["start"])
        for c in clips:
            if not op.get("ripple"):
                s["clips"].pop(c["id"], None)
            elif c["id"] in s["clips"]:
                self.cut(s, c["start"], self.end(c), ["V1", "V2", "V3", "V4", "G1", "C1"] if c["track"] == "V1" else [c["track"]])
        n = len(ids)
        return ("Delete clip" if n == 1 else f"Delete {n} clips") + (" and close the gap" if op.get("ripple") else ""), {}

    def op_set(self, s, op, media):
        p = op.get("props") or {}
        for i in op.get("ids") or [op.get("id")]:
            c = self.get(s, i)
            self.props(c, p)
            m = media.get(c.get("media"))
            if "speed" in p and m and m["kind"] != "image":         # keep inside the file by shortening the clip
                c["dur"] = min(c["dur"], int((m["duration"] - c["in"]) / c["speed"] * self.fps + 1e-6) / self.fps)
        return "Change " + ", ".join(k.replace("_", " ") for k in p), {}

    def op_settings(self, s, op, media):
        st = s["settings"]
        for k in ("width", "height"):
            if op.get(k) is not None:
                v = int(num(op[k], k))
                if v % 2 or not 128 <= v <= 3840:
                    raise EditError("Width and height must be even, from 128 to 3840")
                st[k] = v
        cap = op.get("caption") or {}
        for k, v in cap.items():
            if k in ("size", "pos"):
                st["caption"][k] = min(20 if k == "size" else 98, max(2, num(v, k)))
            elif k == "color" and isinstance(v, str) and len(v) == 7 and v[0] == "#" and \
                    all(ch in "0123456789abcdefABCDEF" for ch in v[1:]):
                st["caption"][k] = v
            elif k in ("upper", "outline"):
                st["caption"][k] = bool(v)
            elif k == "font" and isinstance(v, str) and len(v) < 40 and v.replace(" ", "").isalnum():
                st["caption"][k] = v
            else:
                raise EditError(f"Can't set caption {k}")
        return ("Caption style" if cap else f"Canvas {st['width']}x{st['height']}"), {}
