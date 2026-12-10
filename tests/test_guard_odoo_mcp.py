#!/usr/bin/env python3
"""Regression corpus for guard-odoo-mcp.py, and its wiring in settings.json.

With odoo_mcp_server set, production Odoo is that local MCP server, and an Odoo write (create,
write, unlink, execute, message_post, begin_upload with a `model`) through any other MCP server
is refused: the claude.ai Odoo connector every session carries may be signed in to another
company's Odoo. BLOCK = the hook must refuse it (exit 2). PASS = it must let it through.

Renders the hook and settings.json with jinja2; nothing else runs.
Run from the repo root: python3 tests/test_guard_odoo_mcp.py (needs jinja2).
"""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import jinja2

ROOT = Path(__file__).resolve().parent.parent
LAYER = ROOT / "template/{% if use_agent_layer %}.claude{% endif %}"
HOOK_SRC = LAYER / "hooks/{% if odoo_mcp_server %}guard-odoo-mcp.py{% endif %}.jinja"
SETTINGS_SRC = LAYER / "settings.json.jinja"

SERVER = "shop-odoo"
ANSWERS = dict(odoo_mcp_server=SERVER, odoo_mcp_profile="prod", odoo_prod_url="https://odoo.example.com",
               project_dir_var="ACME_PROJECT_DIR", custom_repo_name="acme-addons")
CONNECTOR = "mcp__0c1d2e3f-4a5b-6c7d-8e9f-a0b1c2d3e4f5"

CASES = [
    # an Odoo write through another server: the claude.ai connector (an id), a named one, another local one
    ("BLOCK", "connector create", f"{CONNECTOR}__create", {"model": "project.task", "values": {"name": "x"}}),
    ("BLOCK", "connector write", f"{CONNECTOR}__write", {"model": "project.task", "ids": [7], "values": {"stage_id": 3}}),
    ("BLOCK", "connector unlink", f"{CONNECTOR}__unlink", {"model": "project.task", "ids": [7]}),
    ("BLOCK", "connector execute", f"{CONNECTOR}__execute", {"model": "project.task", "method": "action_done", "args": [[7]]}),
    ("BLOCK", "connector message_post", f"{CONNECTOR}__message_post",
     {"model": "project.task", "res_id": 7, "body": "<p>x</p>"}),
    ("BLOCK", "connector begin_upload", f"{CONNECTOR}__begin_upload",
     {"model": "project.task", "res_id": 7, "filename": "a.png"}),
    ("BLOCK", "connector by name", "mcp__claude_ai_Odoo__write", {"model": "res.partner", "ids": [1], "values": {}}),
    ("BLOCK", "another local Odoo server", "mcp__other-odoo__create", {"model": "project.task", "values": {}}),
    ("BLOCK", "a server whose name holds this one", f"mcp__{SERVER}-old__write", {"model": "project.task"}),
    ("BLOCK", "a model that is no string", f"{CONNECTOR}__write", {"model": None}),
    ("BLOCK", "a model with digits and underscores", f"{CONNECTOR}__create", {"model": "l10n_au.report_line"}),

    # this project's server: everything passes
    ("PASS", "own create", f"mcp__{SERVER}__create", {"model": "project.task", "values": {"name": "x"}}),
    ("PASS", "own write", f"mcp__{SERVER}__write", {"model": "project.task", "ids": [7], "values": {}}),
    ("PASS", "own unlink", f"mcp__{SERVER}__unlink", {"model": "project.task", "ids": [7]}),
    ("PASS", "own execute", f"mcp__{SERVER}__execute", {"model": "project.task", "method": "read", "args": [[7]]}),
    ("PASS", "own message_post", f"mcp__{SERVER}__message_post", {"model": "project.task", "res_id": 7, "body": "x"}),
    ("PASS", "own connect", f"mcp__{SERVER}__connect", {"env_profile": "prod"}),

    # reads on any server
    ("PASS", "connector search_read", f"{CONNECTOR}__search_read", {"model": "project.task", "domain": []}),
    ("PASS", "connector read", f"{CONNECTOR}__read", {"model": "res.users", "ids": [2]}),
    ("PASS", "connector read_group", f"{CONNECTOR}__read_group", {"model": "project.task", "groupby": ["stage_id"]}),
    ("PASS", "connector get_connection_status", f"{CONNECTOR}__get_connection_status", {}),

    # a write tool of another kind of server: no `model`
    ("PASS", "a create without model", "mcp__notes__create", {"title": "x", "body": "y"}),
    ("PASS", "a write without model", "mcp__files__write", {"path": "/tmp/x", "content": "y"}),
    ("PASS", "a create with an LLM's model", "mcp__images__create", {"model": "dall-e-3", "prompt": "x"}),
    ("PASS", "an execute with a dotted LLM model", "mcp__llm__execute", {"model": "gpt-4.1", "input": "x"}),
    ("PASS", "a tool that merely starts with create", f"{CONNECTOR}__create_draft", {"model": "project.task"}),
    ("PASS", "a tool that merely ends with write", "mcp__kb__write_journal", {"model": "x.y"}),
    ("PASS", "no input at all", f"{CONNECTOR}__write", None),

    # not an MCP tool
    ("PASS", "Bash", "Bash", {"command": "echo model"}),
    ("PASS", "Write", "Write", {"file_path": "/tmp/x", "content": "model"}),
]

fails = 0


def check(name, ok, detail=""):
    global fails
    if not ok:
        fails += 1
        print(f"FAIL  {name}" + (f"\n      {detail}" if detail else ""))


def env():
    return jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True)


def run(hook, data):
    proc = subprocess.run([sys.executable, str(hook)], input=data, capture_output=True, text=True, timeout=30)
    if proc.returncode not in (0, 2):
        return f"CRASH({proc.returncode})", proc
    return ("BLOCK" if proc.returncode == 2 else "PASS"), proc


def main():
    tmp = Path(tempfile.mkdtemp(prefix="guard-odoo-mcp-"))
    hook = tmp / "guard-odoo-mcp.py"
    hook.write_text(env().from_string(HOOK_SRC.read_text()).render(**ANSWERS))

    for expected, name, tool, tool_input in CASES:
        payload = {"tool_name": tool, "hook_event_name": "PreToolUse"}
        if tool_input is not None:
            payload["tool_input"] = tool_input
        got, proc = run(hook, json.dumps(payload))
        check(f"{expected}: {name}", got == expected, f"{tool} -> {got}; stderr: {proc.stderr.strip()[:200]}")
        if got == "BLOCK":
            check(f"{name}: the refusal names the configured server and its tool",
                  f"'{SERVER}' only" in proc.stderr and f"mcp__{SERVER}__{tool.rsplit('__', 1)[1]}" in proc.stderr,
                  proc.stderr)
            check(f"{name}: the refusal names the first call and the host",
                  f'mcp__{SERVER}__connect(env_profile="prod")' in proc.stderr and "odoo.example.com" in proc.stderr,
                  proc.stderr)

    for name, data in (("garbled input", "{not json"), ("a list", "[]"), ("empty input", "")):
        got, proc = run(hook, data)
        check(f"{name}: passes, no crash", got == "PASS", proc.stderr)

    # settings.json: valid JSON in every combination, the guard wired only with the server, its matcher
    # covering every write tool the hook refuses and nothing the hook could not see
    for kb in (False, True):
        for entire in (False, True):
            for server in ("", SERVER):
                answers = {**ANSWERS, "use_kb": kb, "use_entire": entire, "odoo_mcp_server": server}
                label = f"settings kb={kb} entire={entire} server={server or '-'}"
                text = env().from_string(SETTINGS_SRC.read_text()).render(**answers)
                try:
                    settings = json.loads(text)
                except ValueError as exc:
                    check(f"{label}: valid JSON", False, str(exc))
                    continue
                entries = [e for e in settings["hooks"]["PreToolUse"]
                           if any("guard-odoo-mcp.py" in h["command"] for h in e["hooks"])]
                if not server:
                    check(f"{label}: no guard", entries == [], entries)
                    continue
                check(f"{label}: one guard entry", len(entries) == 1, entries)
                if len(entries) != 1:
                    continue
                entry = entries[0]
                check(f"{label}: the command runs the hook from the project root",
                      entry["hooks"] == [{"type": "command",
                                          "command": "python3 \"$CLAUDE_PROJECT_DIR\"/.claude/hooks/guard-odoo-mcp.py"}],
                      entry["hooks"])
                matcher = re.compile(entry["matcher"])
                for _, name, tool, _ in (c for c in CASES if c[0] == "BLOCK"):
                    check(f"{label}: the matcher reaches {name}", matcher.fullmatch(tool) is not None, tool)
                for tool in ("Bash", "Edit", "Write", f"{CONNECTOR}__search_read", f"{CONNECTOR}__read"):
                    check(f"{label}: the matcher leaves {tool} alone", matcher.fullmatch(tool) is None, tool)

    # the hook renders only with a server: copier drops a file whose name renders empty
    name = HOOK_SRC.name.removesuffix(".jinja")
    check("file name: empty without a server", jinja2.Template(name).render(odoo_mcp_server="") == "")
    check("file name: guard-odoo-mcp.py with one",
          jinja2.Template(name).render(odoo_mcp_server=SERVER) == "guard-odoo-mcp.py")

    for path in tmp.iterdir():
        path.unlink()
    tmp.rmdir()
    total = len(CASES)
    print(f"{'FAIL' if fails else 'ok'}: guard-odoo-mcp corpus, {total} tool calls, {fails} failure(s)")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    os.chdir(ROOT)
    main()
