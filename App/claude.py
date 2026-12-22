#!/usr/bin/env python3
"""Claude's remote control for the running editor. Usage:
  claude.py state | frame T [T...] | review | design CLIP | shots MEDIA | beats MEDIA | sheet MEDIA [START END COUNT] | silences MEDIA | transcribe MEDIA | words MEDIA
  claude.py watch_reel LINK, then: reel LINK (repeat until status is ready)
  claude.py auto_captions [WORDS_PER_CAPTION] | export
  claude.py do "short note shown to the person" < ops.json      (a JSON list of edits)
Remembers the last revision seen, so the editor can protect anything the person changed since."""
import json
import os
import sys
import time
import uuid
from pathlib import Path

link = Path(__file__).resolve().parent / "link"
seen = link / "seen.txt"


class LinkError(Exception):
    pass


def ask(req, wait=300):
    name = f"{time.time_ns()}-{uuid.uuid4().hex[:4]}.json"
    tmp, box, out = link / "inbox" / (name + ".tmp"), link / "inbox" / name, link / "outbox" / name
    if not box.parent.exists():
        raise LinkError("The editor has never been started on this computer.")
    tmp.write_text(json.dumps(req), encoding="utf8")
    os.rename(tmp, box)
    t = time.time()
    while time.time() - t < wait:
        if out.exists():
            for _ in range(10):
                try:
                    return json.loads(out.read_text(encoding="utf8"))
                except ValueError:
                    time.sleep(.1)
        if time.time() - t > 12 and box.exists():
            os.rename(box, str(box) + ".expired")
            raise LinkError("The editor isn't running. Open it with Start Editor.")
        time.sleep(.1)
    raise LinkError("No answer yet. The editor may still be working; check state before trying again.")


def main():
    a = sys.argv[1:]
    if not a:
        sys.exit(__doc__)
    base, name = None, None
    if seen.exists():
        name, _, rev = seen.read_text(encoding="utf8").rpartition("|")
        base = int(rev)
    req = {"type": a[0], "base": base, "project": name}
    if a[0] == "do":
        req.update(ops=json.load(sys.stdin), note=" ".join(a[1:]))
    elif a[0] == "frame":
        req["t"] = [float(x) for x in a[1:]]
    elif a[0] == "auto_captions":
        req["per"] = int(a[1]) if len(a) > 1 else 4
    elif a[0] == "watch_reel":
        req["url"] = a[1]
    elif a[0] in ("reel", "design"):
        req["id"] = a[1]
    elif len(a) > 1:
        req["media"] = a[1]
        if a[0] == "sheet" and len(a) > 3:
            req.update(start=float(a[2]), end=float(a[3]), count=int(a[4]) if len(a) > 4 else 20)
    if a[0] in ("do", "auto_captions") and base is None:
        sys.exit("Read the state first.")
    r = ask(req, 900)
    if a[0] == "state" and r.get("ok"):
        # A different project than last time: its revision numbers are unrelated.
        if seen.exists() and seen.read_text(encoding="utf8").rpartition("|")[0] != r["name"]:
            r["you_changed"] = []
        seen.write_text(f"{r['name']}|{r['rev']}", encoding="utf8")
    print(json.dumps(r, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    try:
        main()
    except LinkError as e:
        sys.exit(str(e))
