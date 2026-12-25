#!/bin/bash
# Keep the ctx_* MCP tools and session memory; caveman owns output condensing, so drop the
# PreToolUse deny/redirect hook and ctx-* skills, discard PostToolUse's stdout (it still indexes
# and captures, but never swaps output for a stub) and replace the server's ctx_execute steering.
set -euo pipefail
python3 <<'PY'
import json, pathlib, re, sys

def fail(msg):
    sys.exit(f"patch: {msg}")

path = pathlib.Path("hooks/claude-code.json")
d = json.loads(path.read_text())
hooks = d["hooks"]
if hooks.pop("PreToolUse", None) is None:
    fail("no PreToolUse hook in hooks/claude-code.json; check what upstream moved")
for event in ("PostToolUse", "PostToolUseFailure"):
    for group in hooks.get(event, []):
        for h in group["hooks"]:
            if not h["command"].endswith("--agent claude-code"):
                fail(f"{event} hook command changed upstream: {h['command']}")
            h["command"] += " >/dev/null"
if "PostToolUse" not in hooks:
    fail("no PostToolUse hook in hooks/claude-code.json")
path.write_text(json.dumps(d, indent=2) + "\n")

if "skills" in json.loads(pathlib.Path(".claude-plugin/plugin.json").read_text()):
    fail("plugin.json lists skills again; drop the key as well as skills/")

server = pathlib.Path("server.mjs")
s = server.read_text()
text = ("context-mode keeps this session's tool output and events in a local index. "
        "ctx_search finds earlier output, ctx_resume sums up earlier work in this session, "
        "and ctx_execute runs code in a sandbox.")
s, n = re.subn(r'\nvar INSTRUCTIONS = "(?:[^"\\\n]|\\.)*";\n',
               lambda m: "\nvar INSTRUCTIONS = " + json.dumps(text) + ";\n", s)
if n != 1:
    fail(f"server.mjs INSTRUCTIONS found {n} times, want 1")
server.write_text(s)

# ctx_upgrade prints the host's update command; point it at this marketplace.
old = "claude plugin marketplace update context-mode && claude plugin update context-mode@context-mode"
new = "claude plugin marketplace update maktab && claude plugin update context-mode@maktab"
hits = 0
for f in pathlib.Path(".").rglob("*.mjs"):
    t = f.read_text()
    if old in t:
        f.write_text(t.replace(old, new))
        hits += 1
if hits == 0:
    fail("ctx_upgrade's claude-code update command moved upstream")
PY
rm -rf skills
