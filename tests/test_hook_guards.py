#!/usr/bin/env python3
"""Corpus for two PreToolUse/PostToolUse hooks of the Claude layer: guard-bash.sh and ruff-post-edit.sh.

guard-bash.sh refuses a force push, but a lease-pinned one (--force-with-lease) is refused by the
remote once it has moved, so it passes; the bare flag is still refused wherever it ends the word.

ruff-post-edit.sh formats the Python files of the custom addons repo: in the base checkout
(src/<custom_repo_name>/) and in a pipeline worktree of it (.worktrees/<slug>/), which is where the
code is edited. The env's runtime and env-repo folders (.worktrees/_env, .worktrees/_envrepo) are
not the addons repo and are left alone. Both ruff calls pass --force-exclude, so a file the repo's
ruff config excludes (vendored code) is not rewritten because its path was named on the command
line. ruff is stubbed: the stub logs its arguments.

Run from the repo root: python3 tests/test_hook_guards.py (needs jinja2).
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import jinja2

ROOT = Path(__file__).resolve().parent.parent
HOOKS = ROOT / "template/.claude/hooks"
FORCE = "--" + "force"  # spelled apart, so a session's own guard does not read this file as a push

GUARD_CASES = [
    ("BLOCK", "bare force", f"git push {FORCE}"),
    ("BLOCK", "bare force with a remote", f"git push {FORCE} origin main"),
    ("BLOCK", "short force", "git push -f"),
    ("BLOCK", "short force with a remote", "git push -f origin main"),
    ("BLOCK", "hard reset", "git reset --hard HEAD~1"),
    ("BLOCK", "dropdb", "dropdb wt_x"),
    ("BLOCK", "drop database", "psql -c 'DROP DATABASE x'"),
    ("PASS", "lease", f"git push {FORCE}-with-lease"),
    ("PASS", "lease with a remote", f"git push {FORCE}-with-lease origin topic"),
    ("PASS", "lease pinned to a sha", f"git push {FORCE}-with-lease=topic:0123abc origin topic"),
    ("PASS", "lease and if-includes", f"git push {FORCE}-with-lease {FORCE}-if-includes origin topic"),
    ("PASS", "a note quoting the lease", f"kb append 7 'after the rebase: git push {FORCE}-with-lease'"),
    ("PASS", "plain push", "git push -u origin topic"),
]

ANSWERS = dict(custom_repo_name="acme-addons", dev_nix_profile_rel=".local/state/nix/profiles/acme")

fails = 0


def check(name, ok, detail=""):
    global fails
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  {detail}"))
    fails += not ok


def run_hook(script, payload, env=None):
    return subprocess.run(["bash", str(script)], input=json.dumps(payload), capture_output=True, text=True,
                          env=env, timeout=30)


def guard_cases():
    script = HOOKS / "guard-bash.sh"
    for expect, name, command in GUARD_CASES:
        r = run_hook(script, {"tool_name": "Bash", "tool_input": {"command": command}})
        want = 2 if expect == "BLOCK" else 0
        check(f"guard-bash {expect} {name}", r.returncode == want, f"exit {r.returncode}: {r.stderr.strip()}")


def ruff_cases():
    env_j = jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True)
    src = (HOOKS / "ruff-post-edit.sh.jinja").read_text()
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        script = tmp / "ruff-post-edit.sh"
        script.write_text(env_j.from_string(src).render(**ANSWERS))
        home = tmp / "home"
        stub = home / ANSWERS["dev_nix_profile_rel"] / "bin/ruff"
        stub.parent.mkdir(parents=True)
        log = tmp / "ruff.log"
        stub.write_text(f'#!/bin/bash\nprintf "%s\\n" "$*" >> "{log}"\n')
        stub.chmod(0o755)
        proj = tmp / "proj"
        cases = [
            ("RUN", "base checkout", proj / "src/acme-addons/acme_mod/models/a.py"),
            ("RUN", "pipeline worktree", proj / ".worktrees/t-1/acme_mod/models/a.py"),
            ("SKIP", "env runtime folder", proj / ".worktrees/_env/t-1/a.py"),
            ("SKIP", "env repo worktree", proj / ".worktrees/_envrepo/t-1/.claude/skills/x/a.py"),
            ("SKIP", "another repo", proj / "src/odoo/addons/sale/models/a.py"),
            ("SKIP", "a Claude worktree of the project", proj / ".claude/worktrees/w/tools/a.py"),
            ("SKIP", "not Python", proj / ".worktrees/t-1/acme_mod/views/a.xml"),
        ]
        for expect, name, path in cases:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x=1\n")
            log.unlink(missing_ok=True)
            r = run_hook(script, {"tool_name": "Edit", "tool_input": {"file_path": str(path)}},
                         env={**os.environ, "HOME": str(home)})
            calls = log.read_text().splitlines() if log.exists() else []
            if expect == "RUN":
                ok = r.returncode == 0 and len(calls) == 2 and all("--force-exclude" in c for c in calls)
            else:
                ok = r.returncode == 0 and not calls
            check(f"ruff-post-edit {expect} {name}", ok, f"exit {r.returncode}, calls {calls}, {r.stderr.strip()}")
        missing = proj / ".worktrees/t-1/acme_mod/models/gone.py"
        log.unlink(missing_ok=True)
        r = run_hook(script, {"tool_name": "Write", "tool_input": {"file_path": str(missing)}},
                     env={**os.environ, "HOME": str(home)})
        check("ruff-post-edit SKIP a file that is not there", r.returncode == 0 and not log.exists(),
              f"exit {r.returncode}")


guard_cases()
ruff_cases()
print(f"\n{'FAILED' if fails else 'passed'}: {fails} failure(s)")
sys.exit(1 if fails else 0)
