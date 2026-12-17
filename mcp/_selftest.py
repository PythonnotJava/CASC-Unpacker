"""Smoke test: spawn mcp/server.py over stdio and call a few tools."""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable

proc = subprocess.Popen([PY, os.path.join(HERE, "server.py")],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")


def send(obj):
    proc.stdin.write(json.dumps(obj) + "\n")
    proc.stdin.flush()


def read_until(ident):
    while True:
        line = proc.stdout.readline()
        if not line:
            raise SystemExit("server closed: " + proc.stderr.read()[-2000:])
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            print("non-json:", line[:200])
            continue
        if msg.get("id") == ident:
            return msg


send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
      "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                 "clientInfo": {"name": "selftest", "version": "1.0"}}})
init = read_until(1)
print("INIT:", json.dumps(init)[:300])
send({"jsonrpc": "2.0", "method": "notifications/initialized"})

send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
tools = read_until(2)
names = [t["name"] for t in tools["result"]["tools"]]
print("TOOLS:", names)

calls = [
    ("viewer_status", {}),
    ("describe_library", {}),
    ("resolve_path", {"path": "units\\undead\\acolyte\\acolyte.mdx"}),
    ("resolve_path", {"path": "acolyte"}),
    ("search_files", {"query": "grunt", "kind": "model", "limit": 3}),
    ("search_files", {"query": "grunt", "kind": "model", "limit": 2, "root": "hd"}),
    ("search_files", {"query": "acolyte.mdx", "kind": "model", "limit": 3}),
    ("list_files", {"path": "War3.w3mod/Units/Undead/Acolyte"}),
    ("model_info", {"path": "War3.w3mod/Units/Undead/Acolyte/Acolyte.mdx"}),
    ("read_text", {"path": "War3.w3mod/CustomKeys.txt", "max_chars": 80}),
    ("get_image", {"path": "War3.w3mod/Textures/Acolyte.dds"}),
    ("viewer_show", {"path": "War3.w3mod/Units/Undead/Acolyte/Acolyte.mdx"}),
]
i = 3
for name, args in calls:
    send({"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": name, "arguments": args}})
    msg = read_until(i)
    i += 1
    res = msg.get("result") or msg.get("error")
    txt = json.dumps(res, ensure_ascii=False)
    print(f"--- {name}: {txt[:400]}")

proc.terminate()
