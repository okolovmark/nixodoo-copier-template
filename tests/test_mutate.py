#!/usr/bin/env python3
"""Corpus for the testing skill's mutate.py: verdicts, refusals, and the file put back every time.

Run from the repo root: python3 tests/test_mutate.py (needs jinja2).

mutate.py is rendered into a scratch project whose wt-test.sh is a stub: it reports a failing test
when the mutated file holds the stub's marker, a pass, a broken load, 0 tests or a hang, as
STUB_MODE says, and logs its arguments.
"""

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import jinja2

SOURCE = Path("template/.claude/skills/testing/scripts/mutate.py.jinja")
# pipeline-gates reads these as an Odoo test run: a mutant's output must carry neither
GATE_SUMMARY = re.compile(r"(\d+) failed, (\d+) error\(s\) of (\d+) tests")
GATE_RESULT = re.compile(r"odoo\.tests\.result")
failures = []


def check(label, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'} {label}" + ("" if ok else f": {detail}"))
    if not ok:
        failures.append(label)


STUB = r"""#!/usr/bin/env bash
echo "$@" >> "$STUB_ARGS"
case "$STUB_MODE" in
  marker)
    if grep -q "$STUB_MARKER" "$STUB_FILE"; then
      echo "ERROR: null value in column \"amount\" violates not-null constraint"
      echo "2026-01-01 1 ERROR wt odoo.addons.mod.tests.test_x: FAIL: TestX.test_limit"
      echo "2026-01-01 1 INFO wt odoo.tests.result: 1 failed, 0 error(s) of 5 tests when loading database 'wt'"
    else
      echo "2026-01-01 1 INFO wt odoo.tests.result: 0 failed, 0 error(s) of 5 tests when loading database 'wt'"
    fi ;;
  pass) echo "2026-01-01 1 INFO wt odoo.tests.result: 0 failed, 0 error(s) of 5 tests when loading database 'wt'" ;;
  broken) echo "Traceback (most recent call last):"; echo "SyntaxError: invalid syntax"; exit 1 ;;
  zero) echo "2026-01-01 1 INFO wt odoo.tests.result: 0 failed, 0 error(s) of 0 tests when loading database 'wt'"
        echo "ERROR: the run executed 0 tests" >&2; exit 3 ;;
  hang) trap 'exit 143' TERM; sleep 60 & wait ;;
esac
"""

SOURCE_PY = b"class X:\n    def f(self, amount):\n        if amount > 1000:\n            return True\n        return False\n"


def setup(tmp):
    project = tmp / "proj"
    scripts = project / ".claude" / "skills" / "testing" / "scripts"
    scripts.mkdir(parents=True)
    env = jinja2.Environment(keep_trailing_newline=True)
    (scripts / "mutate.py").write_text(env.from_string(SOURCE.read_text()).render(project_dir_var="MUTATE_TEST_PROJECT"))
    wt_scripts = project / ".claude" / "skills" / "worktree-env" / "scripts"
    wt_scripts.mkdir(parents=True)
    (wt_scripts / "wt-test.sh").write_text(STUB)
    module = project / ".worktrees" / "s1" / "mod"
    (module / "models").mkdir(parents=True)
    (module / "views").mkdir()
    (module / "__manifest__.py").write_text("{'name': 'mod'}\n")
    (module / "models" / "x.py").write_bytes(SOURCE_PY)
    (module / "views" / "x.xml").write_bytes(b'<odoo>\r\n  <field name="a" groups="base.group_system"/>\r\n</odoo>')
    (project / ".worktrees" / "_env" / "s1").mkdir(parents=True)
    return project, scripts / "mutate.py", module


def run(script, project, args, mode, marker="", file="", background=False):
    env = {**os.environ, "MUTATE_TEST_PROJECT": "", "STUB_MODE": mode, "STUB_MARKER": marker,
           "STUB_FILE": str(file), "STUB_ARGS": str(project / "stub-args.log")}
    command = [sys.executable, "-I", str(script), *args]
    if background:
        return subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    return subprocess.run(command, env=env, capture_output=True, text=True)


def clean_after(label, project, path, original, result):
    pending = project / ".worktrees" / "_env" / "s1" / "mutation" / "pending.json"
    backups = list((project / ".worktrees" / "_env" / "s1" / "mutation").glob("*.orig"))
    check(f"{label}: the file is back byte for byte", path.read_bytes() == original)
    check(f"{label}: no manifest or backup left", not pending.exists() and not backups, f"{pending.exists()} {backups}")
    out = result.stdout + result.stderr
    check(f"{label}: no line the gate reads as a test run", not GATE_SUMMARY.search(out) and not GATE_RESULT.search(out), out)


with tempfile.TemporaryDirectory() as tmp:
    project, script, module = setup(Path(tmp))
    py = module / "models" / "x.py"
    xml = module / "views" / "x.xml"
    xml_original = xml.read_bytes()
    args_log = project / "stub-args.log"

    r = run(script, project, ["s1", "mod/models/x.py:3", ">", ">=", "--tests", "/mod:TestX", "--id", "M1"],
            "marker", marker="amount >= 1000", file=py)
    check("KILLED: a test fails on the mutant, exit 0",
          r.returncode == 0 and "MUTANT M1 KILLED: 1 of 5 tests failing (TestX.test_limit)" in r.stdout, r.stdout + r.stderr)
    clean_after("KILLED", project, py, SOURCE_PY, r)
    last_args = args_log.read_text().splitlines()[-1]
    check("a Python mutant runs without -u", last_args == "s1 --test-enable --test-tags /mod:TestX", last_args)

    r = run(script, project, ["s1", "mod/models/x.py:4", "True", "False", "--tests", "/mod:TestX", "--id", "M2"], "pass")
    check("SURVIVED: every test passes, exit 1",
          r.returncode == 1 and "MUTANT M2 SURVIVED: 5 tests ran, none failing" in r.stdout, r.stdout + r.stderr)
    clean_after("SURVIVED", project, py, SOURCE_PY, r)

    r = run(script, project, ["s1", "mod/models/x.py:3", "if", "iff", "--tests", "/mod:TestX", "--id", "M3"], "broken")
    check("STILLBORN: no summary, exit 2", r.returncode == 2 and "MUTANT M3 STILLBORN" in r.stdout, r.stdout + r.stderr)
    clean_after("STILLBORN", project, py, SOURCE_PY, r)

    r = run(script, project, ["s1", "mod/models/x.py:3", "1000", "1001", "--tests", "/mod:TestY", "--id", "M4"], "zero")
    check("NO-TESTS: 0 tests, exit 2", r.returncode == 2 and "MUTANT M4 NO-TESTS" in r.stdout, r.stdout + r.stderr)
    clean_after("NO-TESTS", project, py, SOURCE_PY, r)

    r = run(script, project, ["s1", "mod/models/x.py:3", "1000", "999", "--tests", "/mod:TestX", "--id", "M5", "--timeout", "2"], "hang")
    check("TIMEOUT: exit 2", r.returncode == 2 and "MUTANT M5 TIMEOUT" in r.stdout, r.stdout + r.stderr)
    clean_after("TIMEOUT", project, py, SOURCE_PY, r)

    r = run(script, project, ["s1", "mod/views/x.xml:2", ' groups="base.group_system"', "", "--tests", "/mod:TestX", "--id", "M6"],
            "pass")
    last_args = args_log.read_text().splitlines()[-1]
    check("an XML mutant runs with -u <module>", last_args == "s1 -u mod --test-enable --test-tags /mod:TestX", last_args)
    clean_after("XML with CRLF and no final newline", project, xml, xml_original, r)

    p = run(script, project, ["s1", "mod/models/x.py:3", ">", "<", "--tests", "/mod:TestX", "--id", "M7"], "hang", background=True)
    time.sleep(1.5)
    check("while it runs, the mutant is in the file", b"amount < 1000" in py.read_bytes())
    p.send_signal(signal.SIGTERM)
    out, err = p.communicate(timeout=120)
    sig = subprocess.CompletedProcess(p.args, p.returncode, out, err)
    check("TERM: exit 143", p.returncode == 143 and "INTERRUPTED" in err, f"{p.returncode} {out} {err}")
    clean_after("TERM", project, py, SOURCE_PY, sig)

    # refusals: nothing is touched
    for label, args in [
        ("text three times on the line", ["s1", "mod/models/x.py:3", "0", "1"]),
        ("text not on the line", ["s1", "mod/models/x.py:3", "<=", ">"]),
        ("a line past the end", ["s1", "mod/models/x.py:99", "a", "b"]),
        ("a file outside the worktree", ["s1", "../../outside.py:1", "a", "b"]),
        ("no such session", ["s9", "mod/models/x.py:3", ">", ">="]),
        ("the same text", ["s1", "mod/models/x.py:3", ">", ">"]),
    ]:
        r = run(script, project, [*args, "--tests", "/mod:TestX"], "pass")
        check(f"refused: {label}, exit 4", r.returncode == 4 and "refused" in r.stderr, r.stdout + r.stderr)
    r = run(script, project, ["s1", "mod/models/x.py:3", ">", ">=", "--tests", "mod:TestX"], "pass")
    check("refused: a selector without its leading /", r.returncode == 4, r.stderr)
    check("refusals left the file alone", py.read_bytes() == SOURCE_PY)

    # an interrupted run (SIGKILL) leaves its manifest: the next mutant waits, --restore puts the file back
    folder = project / ".worktrees" / "_env" / "s1" / "mutation"
    (folder / "M8-x.py.orig").write_bytes(SOURCE_PY)
    (folder / "pending.json").write_text(json.dumps({"file": str(py.resolve()), "backup": str(folder / "M8-x.py.orig"), "id": "M8"}))
    py.write_bytes(SOURCE_PY.replace(b">", b"<"))
    r = run(script, project, ["s1", "mod/models/x.py:4", "True", "False", "--tests", "/mod:TestX"], "pass")
    check("a pending mutant refuses the next one", r.returncode == 4 and "--restore" in r.stderr, r.stderr)
    r = run(script, project, ["s1", "--restore"], "pass")
    check("--restore puts the file back", r.returncode == 0 and py.read_bytes() == SOURCE_PY, r.stdout + r.stderr)
    r = run(script, project, ["s1", "--restore"], "pass")
    check("--restore with nothing pending", r.returncode == 0 and "no mutant pending" in r.stdout, r.stdout)

print(f"\n{len(failures)} failure(s)" if failures else "\nall passed")
sys.exit(1 if failures else 0)
