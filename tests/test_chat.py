"""Chat panel test: python tests/test_chat.py "path to Claude Editor" [real]
Default uses a stand-in for Claude Code. "real" uses the installed Claude Code, signed out, to check the options and tools it is given."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root / "App"))
if sys.argv[2:] == ["real"]:
    from chat import Chat
    c = Chat(tempfile.mkdtemp(), lambda: None)
    c.open("t")
    c.check()
    print("found:", c.exe(), "setup:", c.setup)
    assert c.exe() and c.setup == "signed_out"
    r = subprocess.run(c.command(), input=b"hello", capture_output=True, timeout=150, cwd=c.work)
    out = r.stdout.decode("utf8", "replace")
    print(out[-3000:], r.stderr.decode("utf8", "replace")[-1000:])
    init = next(json.loads(x) for x in out.splitlines() if '"subtype":"init"' in x)
    print("tools:", init["tools"], init["mcp_servers"])
    assert init["mcp_servers"][0]["status"] == "connected" and "mcp__claude-editor__edit_timeline" in init["tools"]
    assert not {"Bash", "PowerShell", "Read", "Write", "Edit", "WebFetch"} & set(init["tools"])
    c.busy = True
    c.add("you", "hello")
    c.run("hello")
    print(c.d["messages"])
    assert c.d["messages"][-1]["by"] == "error" and not c.busy
    print("REAL OK")
    sys.exit()

fake = Path(tempfile.mkdtemp())
shutil.copy(Path(__file__).with_name("fake_claude.py"), fake)
if os.name == "nt":
    (fake / "claude.cmd").write_text(f'@"{sys.executable}" "{fake}\\fake_claude.py" %*\r\n')
else:
    (fake / "claude").write_text(f'#!/bin/sh\nexec "{sys.executable}" "{fake}/fake_claude.py" "$@"\n')
    (fake / "claude").chmod(0o755)
srv = subprocess.Popen([sys.executable, str(root / "App" / "server.py"), "--no-browser"], env={**os.environ, "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}"})


def post(path, **b):
    r = urllib.request.Request("http://127.0.0.1:8790" + path, json.dumps(b).encode(), {"X-Editor": "1"})
    return json.load(urllib.request.urlopen(r))


def chat():
    with urllib.request.urlopen("http://127.0.0.1:8790/events") as r:
        while True:
            if r.readline().strip() == b"event: chat":
                return json.loads(r.readline()[6:])


def until(test, limit=40):
    for _ in range(limit * 2):
        c = chat()
        if test(c):
            return c
        time.sleep(.5)
    raise AssertionError(c)


try:
    time.sleep(6)
    until(lambda c: c["setup"] == "signed_out")
    (fake / "signed-in").touch()
    post("/api/chat/check")
    until(lambda c: c["setup"] == "ready")
    post("/api/chat/new")
    for text in ("it's \"quoted\" & 100% हिन्दी", "again"):
        post("/api/chat/send", text=text, context="Playhead at 1s.")
        last = until(lambda c: not c["busy"])["messages"][-1]
        print(last)
        assert "Edit worked: True" in last["text"] and text in last["text"]
    assert "Resumed: True" in last["text"]
    post("/api/chat/send", text="slow")
    time.sleep(4)
    post("/api/chat/stop")
    c = until(lambda c: not c["busy"], 15)
    assert "Stopped" in c["messages"][-1]["text"]
    post("/api/chat/send", text="fail")
    assert until(lambda c: not c["busy"])["messages"][-1] == {"by": "error", "text": "You've hit your session limit"}
    print("CHAT OK")
finally:
    srv.terminate()
    srv.wait()
