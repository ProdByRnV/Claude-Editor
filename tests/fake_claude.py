"""A stand-in for Claude Code in tests: same options and output shape, no account and no AI."""
import json
import os
import subprocess
import sys
import time

a = sys.argv[1:]
flag = os.path.join(os.path.dirname(os.path.abspath(__file__)), "signed-in")
if a[:2] == ["auth", "status"]:
    ok = os.path.exists(flag)
    print(json.dumps({"loggedIn": ok, "authMethod": "claude.ai" if ok else "none"}))
    sys.exit(0 if ok else 1)
prompt = sys.stdin.buffer.read().decode("utf8")
opt = {k: a[a.index(k) + 1] for k in ("--tools", "--mcp-config", "--allowedTools", "--permission-mode", "--system-prompt-file")}
assert opt["--tools"] == "" and opt["--permission-mode"] == "dontAsk" and "--strict-mcp-config" in a
assert "cut_range" in open(opt["--system-prompt-file"], encoding="utf8").read()
sid = a[a.index("--resume") + 1] if "--resume" in a else "11111111-2222-3333-4444-555555555555"


def out(**m):
    print(json.dumps({"session_id": sid, "parent_tool_use_id": None, **m}), flush=True)


def say(text):
    out(type="stream_event", event={"type": "content_block_start", "content_block": {"type": "text", "text": ""}})
    for w in text.split(" "):
        out(type="stream_event", event={"type": "content_block_delta", "delta": {"type": "text_delta", "text": w + " "}})
        time.sleep(.03)
    out(type="assistant", message={"content": [{"type": "text", "text": text}]})


s = json.load(open(opt["--mcp-config"], encoding="utf8"))["mcpServers"]["claude-editor"]
p = subprocess.Popen([s["command"], *s["args"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
n = 0


def use(tool, **k):
    global n
    n += 1
    out(type="assistant", message={"content": [{"type": "tool_use", "id": str(n), "name": "mcp__claude-editor__" + tool, "input": k}]})
    p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": n, "method": "tools/call", "params": {"name": tool, "arguments": k}}).encode() + b"\n")
    p.stdin.flush()
    r = json.loads(json.loads(p.stdout.readline())["result"]["content"][0]["text"])
    out(type="user", message={"content": []})
    return r


out(type="system", subtype="init", mcp_servers=[{"name": "claude-editor", "status": "connected"}])
if "fail" in prompt:
    say("You've hit your session limit")
    out(type="result", subtype="success", is_error=True, result="You've hit your session limit")
    sys.exit(1)
say("I'll look at the timeline first.")
t = use("get_timeline")
if "slow" in prompt:
    time.sleep(60)
m = next(x for x in t["media"] if x["folder"] == "Source")
r = use("edit_timeline", note="Adding your clip", ops=[{"op": "add", "media": m["id"], "dur": 2}])
say(f"Added {m['name']} at the end. Edit worked: {r['ok']}. Resumed: {'--resume' in a}. Heard: {prompt}")
out(type="result", subtype="success", is_error=False, result="done")
