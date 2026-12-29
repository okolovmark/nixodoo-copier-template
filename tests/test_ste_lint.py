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
BASH_HOOK = Path("template/.claude/hooks/ste-lint-bash.sh").resolve()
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


def alert(line, match="word", check_name="STELite.Wordy", level="warning", message="m"):
    return {"Line": line, "Span": [1, 4], "Match": match, "Check": check_name, "Severity": level, "Message": message}


# 37 words, past inline markup, with short sentences of the same first word before it
LONG = """The order that the user opens from the *lead form* shows the ``date_planned`` of the delivery and the
expected date of the receipt next to each other at the top of the form so that nobody misses them."""
PARAGRAPH = f"""Title
=====

The list opens first. The form opens next.
{LONG}
The button saves it.
"""


# what each list item holds, by the words it starts with
for label, suffix, text, want in [
    ("rst items, one wrapped", ".rst", "* One\n  more\n* Two\n\nNo item\n", ["One more", "Two"]),
    ("a nested rst item is in both", ".rst", "* One\n\n  * Inner\n\n* Two\n", ["Inner", "One * Inner", "Two"]),
    ("a wrapped rst line that starts with a dash", ".rst", "A product on it\n- a kit too - counts.\n", []),
    ("numbered items", ".rst", "1. One\n#. Two\n", ["One", "Two"]),
    ("a Markdown item goes on unindented", ".md", "- One\nmore\n\nNo item\n", ["One more"]),
    ("nested HTML items", ".html", "<ul><li>One<ul><li>Inner</li></ul></li></ul><p>No</p>", ["Inner", "One<ul><li>Inner</li></ul>"]),
]:
    got = sorted(" ".join(text[a:b].split()) for a, b in ste_lint.item_spans(text, suffix))
    check(f"item_spans: {label}", got == sorted(want), f"got {got}")


def long_alert(line, count=37, match="The"):
    return alert(line, match, "STELite.SentenceLength", message=f"{count} words in this sentence, 25 at most.")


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

    # a long sentence Vale put on another sentence's line: its first word is all Vale looks up
    text = repo / "mod" / "readme" / "DESCRIPTION.rst"
    text.write_text(PARAGRAPH)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "description")

    def lint_after(label, new, vale_line, want, count=37):
        text.write_text(new)
        got = run([str(text)], {**env, "STUB_ALERTS": json.dumps({"DESCRIPTION.rst": [long_alert(vale_line, count)]})})
        where = f"DESCRIPTION.rst:{want}:" if want else "0 alert(s)"
        check(f"long sentence: {label}", got.returncode == (1 if want else 0) and where in got.stdout, got.stdout + got.stderr)
        return got

    lint_after("untouched, put on the changed line: no alert", PARAGRAPH.replace("opens next", "opens after it"), 4, None)
    r = lint_after("its second line changed, put on an untouched line: the alert, where it starts",
                   PARAGRAPH.replace("the receipt next", "the receipt right"), 4, 5)
    check("long sentence: an alert left out by another line is a count of none", "more on lines" not in r.stdout, r.stdout)
    lint_after("cut at the end and still long: the alert", PARAGRAPH.replace(" so that nobody misses them.", "."), 4, 5, 32)
    lint_after("untouched, its lines wrapped anew by a change before it: no alert",
               PARAGRAPH.replace("opens next.\n", "opens after it. ").replace("and the\nexpected", "and\nthe expected"), 4, None)
    lint_after("not found by its count: Vale's own line decides", PARAGRAPH.replace("opens next", "opens after it"), 4, 4, 99)
    git(repo, "checkout", "-q", "--", ".")

    # Vale never counts a sentence of a list item: the script does, beside the alerts it gives
    items = f"""Title
=====

* The first item is short. So is this. And this one is short too, and it stays below the limit of the rule.
* **Orders.** {LONG.replace(chr(10), chr(10) + "  ")}
"""
    text.write_text(items)
    r = run(["--all", str(text)], {**env, "STUB_ALERTS": "{}"})
    check("list items: the long sentence of an item, on its line, and no item for its length",
          "DESCRIPTION.rst:5:15 warning STELite.SentenceLength: 37 words" in r.stdout and "1 alert(s)" in r.stdout, r.stdout + r.stderr)
    text.write_text(items + f"\n{LONG}\n")
    r = run(["--all", str(text)], {**env, "STUB_ALERTS": json.dumps({"DESCRIPTION.rst": [long_alert(5)]})})
    check("list items: Vale's alert of a paragraph's sentence is not taken for the same words in an item",
          ":5:15 " in r.stdout and ":8:1 " in r.stdout and "2 alert(s)" in r.stdout, r.stdout + r.stderr)
    text.write_text(items)
    git(repo, "commit", "-qam", "items")
    text.write_text(items.replace("item is short", "item is brief"))
    r = run([str(text)], {**env, "STUB_ALERTS": "{}"})
    check("list items: an untouched one beside a change", r.returncode == 0 and "1 more on lines" in r.stdout, r.stdout + r.stderr)
    git(repo, "checkout", "-q", "--", ".")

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

    # the hook on a Bash command: the docs it names and wrote, from whatever folder it names them in
    def bash_context(command, cwd=repo, **event_fields):
        payload = {"tool_name": "Bash", "session_id": "s1", "cwd": str(cwd), "tool_input": {"command": command}, "duration_ms": 1000}
        got = subprocess.run(["bash", str(BASH_HOOK)], capture_output=True, text=True, env=env, input=json.dumps({**payload, **event_fields}))
        return got.stdout if got.returncode == 0 else f"exit {got.returncode}: {got.stderr}"

    for label, command, cwd in [
        ("an absolute path in a script", f"python3 - <<'E'\nimport pathlib\nf = pathlib.Path('{doc}')\nE", tmp),
        ("a relative path after cd", f"cd {repo}/mod && sed -i s/a/b/ readme/USAGE.rst", tmp),
        ("a path below a folder in a variable", f"R={repo}; W=$R/mod; sed -i s/a/b/ $W/readme/USAGE.rst", tmp),
        ("a path joined to a folder in a script", f"python3 - <<'E'\nw = Path(\"{repo}\")\nf = w / \"mod/readme/USAGE.rst\"\nE", tmp),
        ("a path from where the shell stands", "cat > mod/readme/USAGE.rst <<'E'\nx\nE", repo),
    ]:
        out = bash_context(command, cwd)
        check(f"hook on Bash: {label}", ":7:" in out and "additionalContext" in out, out)
    check("hook on Bash: quiet without a doc in the command", bash_context("ls mod") == "", bash_context("ls mod"))
    odd = f"cd ~nobody-here; cat ~nobody-here/readme/USAGE.rst /{'x' * 5000}/readme/USAGE.rst; sed -i s/a/b/ {doc}"
    check("hook on Bash: odd names beside the doc", ":7:" in bash_context(odd), bash_context(odd))
    os.utime(doc, (os.stat(doc).st_atime, os.stat(doc).st_mtime - 60))
    read = bash_context(f"cat {doc}")
    check("hook on Bash: quiet on a doc the command only read", read == "", read)
    slow = bash_context(f"sed -i s/a/b/ {doc} && sleep 90", duration_ms=90_000)
    check("hook on Bash: a doc written early in a long command", ":7:" in slow, slow)
    os.utime(doc)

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
        # Vale's own lines and counts on a long sentence past markup, in each format
        body = LONG.replace("*lead form*", "<b>lead form</b>").replace("``date_planned``", "<code>date_planned</code>")
        page = f"<h2>Title</h2>\n<p>The list opens first. The form opens next.\n{body}\nThe button saves it.</p>\n"
        for name, doc_text, line in (
            ("long.rst", PARAGRAPH, 5),
            ("long.md", PARAGRAPH.replace("``", "`").replace("Title\n=====", "# Title\n"), 5),
            ("long.html", page, 3),
        ):
            f = tmp / name
            f.write_text(doc_text)
            r = run(["--all", str(f)], env)
            check(f"long sentence past markup in {name}: its own line and word count",
                  f"{name}:{line}:1 warning STELite.SentenceLength: 37 words" in r.stdout and "1 alert(s)" in r.stdout,
                  r.stdout + r.stderr)
        clean = tmp / "clean.rst"
        clean.write_text("Title\n=====\n\nOpen the order. The scheduler sends the reminder at midnight.\n")
        r = run(["--all", "--min", "suggestion", str(clean)], env)
        check("short active sentences: no alert", r.returncode == 0 and "0 alert(s)" in r.stdout, r.stdout + r.stderr)

print(f"\n{len(failures)} failure(s)" if failures else "\nall passed")
sys.exit(1 if failures else 0)
