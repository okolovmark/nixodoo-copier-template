#!/usr/bin/env python3
"""Corpus for the style skill's ste-lint.py: which lines it checks, its exits and its hook.

Run from the repo root: python3 tests/test_ste_lint.py

A stub Vale answers the line-selection, exit and hook cases. The STE-lite rule cases run the
real style and need a Vale with rst2html on its PATH (`nix build .#vale`): STE_LINT_VALE names
it, else they are skipped.
"""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path("template/.claude/skills/style/scripts/ste-lint.py").resolve()
REAL_VALE = os.environ.get("STE_LINT_VALE", "")
failures = []


def check(label, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'} {label}" + ("" if ok else f": {detail}"))
    if not ok:
        failures.append(label)


spec = importlib.util.spec_from_file_location("ste_lint", SCRIPT)
ste_lint = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ste_lint)

# --- the lines a unified diff with no context adds or changes
for label, diff, want in [
    ("one changed line", "@@ -1 +1 @@\n-a\n+b\n", {1}),
    ("two added lines", "@@ -3,0 +4,2 @@\n+a\n+b\n", {4, 5}),
    ("a deletion adds none", "@@ -5,2 +4,0 @@\n-a\n-b\n", set()),
    ("two hunks", "@@ -1 +1 @@\n-a\n+b\n@@ -9,0 +10 @@\n+c\n", {1, 10}),
]:
    got = ste_lint.lines_of(diff)
    check(f"lines_of: {label}", got == want, f"got {got}")

# --- the files the hook checks
for path, want in [
    ("/w/mod/readme/USAGE.rst", True),
    ("/w/mod/readme/DESCRIPTION.md", True),
    ("/w/mod/readme/flow.puml", False),
    ("/w/mod/README.rst", False),
    ("/w/mod/static/description/index.html", False),
    ("/w/x_release_notes/notes/key_12.html", True),
    ("/w/mod/views/notes/form.html", False),
]:
    check(f"hook file {'yes' if want else 'no '} {path}", bool(ste_lint.DOC_FILE.search(path)) == want)

STUB = """#!/usr/bin/env python3
import json, os, sys
files = [a for a in sys.argv[1:] if a.startswith("/")]
canned = json.loads(os.environ["STUB_ALERTS"])
out = {}
for f in files:
    name = os.path.basename(f)
    if name in canned:
        out[f] = canned[name]
print(json.dumps(out))
"""


def alert(line, match="word", check_name="STELite.SentenceLength", level="warning"):
    return {"Line": line, "Span": [1, 4], "Match": match, "Check": check_name, "Severity": level, "Message": "m"}


def run(args, env, stdin=None, cwd=None):
    return subprocess.run(
        [sys.executable, "-I", str(SCRIPT), *args], capture_output=True, text=True, env=env, input=stdin, cwd=cwd
    )


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", *args], check=True, capture_output=True)


with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    stub = tmp / "vale"
    stub.write_text(STUB)
    stub.chmod(0o755)
    repo = tmp / "repo"
    (repo / "mod" / "readme").mkdir(parents=True)
    doc = repo / "mod" / "readme" / "USAGE.rst"
    doc.write_text("".join(f"line {n}\n" for n in range(1, 9)))
    git(repo, "init", "-q", "-b", "main")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "init")
    lines = doc.read_text().splitlines()
    lines[5] = "line 6 changed"
    doc.write_text("\n".join(lines) + "\n")
    canned = {"USAGE.rst": [alert(1), alert(6), alert(5, "a\nb", "STELite.Passive", "suggestion")], "NEW.rst": [alert(2)]}
    env = {**os.environ, "STE_LINT_VALE": str(stub), "STUB_ALERTS": json.dumps(canned), "XDG_STATE_HOME": str(tmp / "state")}

    r = run([str(doc)], env)
    check("default: the alert on the changed line, and one spanning into it",
          r.returncode == 1 and ":6:" in r.stdout and ":5:" in r.stdout and ":1:" not in r.stdout, r.stdout + r.stderr)
    check("default: the untouched lines are a count", "1 more on lines this change did not touch" in r.stdout, r.stdout)

    r = run(["--all", str(doc)], env)
    check("--all: every alert", r.returncode == 1 and all(f":{n}:" in r.stdout for n in (1, 5, 6)), r.stdout)

    new = repo / "mod" / "readme" / "NEW.rst"
    new.write_text("one\ntwo\n")
    r = run([str(new)], env)
    check("an untracked file is checked whole", r.returncode == 1 and ":2:" in r.stdout, r.stdout + r.stderr)
    new.unlink()

    git(repo, "checkout", "-q", "-b", "feature")
    git(repo, "commit", "-qam", "change line 6")
    r = run([str(doc)], env)
    check("default after the commit: nothing uncommitted, exit 0", r.returncode == 0 and "0 alert(s)" in r.stdout, r.stdout + r.stderr)
    r = run(["--base", "main", str(doc)], env)
    check("--base main: the committed change", r.returncode == 1 and ":6:" in r.stdout and ":1:" not in r.stdout, r.stdout + r.stderr)
    r = run(["--base", "no-such-ref", str(doc)], env)
    check("--base an unknown ref: exit 3", r.returncode == 3 and "no merge base" in r.stderr, r.stdout + r.stderr)

    r = run([str(doc)], {**env, "STE_LINT_VALE": str(tmp / "missing")})
    check("a Vale that does not start: exit 3", r.returncode == 3 and "did not start" in r.stderr, r.stdout + r.stderr)

    # the hook: the lines just written, as context for the agent
    lines[6] = "line 7 changed"
    doc.write_text("\n".join(lines) + "\n")
    canned["USAGE.rst"] = [alert(1), alert(7)]
    env["STUB_ALERTS"] = json.dumps(canned)
    event = {"tool_name": "Edit", "session_id": "s1", "tool_input": {"file_path": str(doc)}}
    r = run(["--hook"], env, json.dumps(event))
    try:
        context = json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]
    except (ValueError, KeyError):
        context = ""
    check("hook: the alert of the line written, as additionalContext",
          r.returncode == 0 and ":7:" in context and ":1:" not in context, r.stdout + r.stderr)
    code = {**event, "tool_input": {"file_path": str(repo / "mod" / "models" / "x.py")}}
    r = run(["--hook"], env, json.dumps(code))
    check("hook: quiet on a code file", r.returncode == 0 and r.stdout == "", r.stdout)

    # the hook never builds Vale: it says so once per session, then stays quiet
    unbuilt = {k: v for k, v in env.items() if k != "STE_LINT_VALE"}
    session = {**event, "session_id": f"ste-lint-test-{os.getpid()}"}
    first = run(["--hook"], unbuilt, json.dumps(session))
    second = run(["--hook"], unbuilt, json.dumps(session))
    Path(f"/tmp/.ste-lint-unavailable-ste-lint-test-{os.getpid()}").unlink(missing_ok=True)
    check("hook without Vale: one message", "--setup" in first.stdout and first.returncode == 0, first.stdout + first.stderr)
    check("hook without Vale: quiet the second time", second.stdout == "" and second.returncode == 0, second.stdout)

# --- the STE-lite rules themselves, on the real Vale
RULES = [
    ("SentenceLength", "The order that the user opens from the lead form shows the delivery date and the expected date "
     "next to each other at the top of the form so that nobody misses them.", "STELite.SentenceLength"),
    ("Wordy", "In order to see the date, open the order.", "STELite.Wordy"),
    ("Filler", "The button basically opens the order.", "STELite.Filler"),
    ("Hedge", "The date is probably wrong.", "STELite.Hedge"),
    ("Passive", "The order is created at midnight.", "STELite.Passive"),
]
if not REAL_VALE:
    print("SKIP the STE-lite rule cases: STE_LINT_VALE names no Vale (nix build .#vale)")
else:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        env = {**os.environ, "STE_LINT_VALE": REAL_VALE, "XDG_STATE_HOME": str(tmp / "state")}
        for name, text, want in RULES:
            for suffix, body in ((".rst", f"Title\n=====\n\n{text}\n"), (".html", f"<h2>Title</h2>\n<p>{text}</p>\n")):
                f = tmp / f"{name}{suffix}"
                f.write_text(body)
                r = run(["--all", "--min", "suggestion", str(f)], env)
                check(f"rule {name} fires in {suffix}", r.returncode == 1 and want in r.stdout, r.stdout + r.stderr)
        clean = tmp / "clean.rst"
        clean.write_text("Title\n=====\n\nOpen the order. The scheduler sends the reminder at midnight.\n")
        r = run(["--all", "--min", "suggestion", str(clean)], env)
        check("short active sentences: no alert", r.returncode == 0 and "0 alert(s)" in r.stdout, r.stdout + r.stderr)

print(f"\n{len(failures)} failure(s)" if failures else "\nall passed")
sys.exit(1 if failures else 0)
