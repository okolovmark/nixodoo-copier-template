#!/usr/bin/env python3
"""Decision records in production Odoo, read through kb (ADR 0006), and the kb setup behind them.

- kb-setup: `kb scope add`, then `kb scope glossary <scope>`, then `kb status`; never `kb scope adr`,
  Odoo issues the keys; a kb without `kb scope glossary` gets one line and the setup goes on. A
  project sharing another's kb scope (kb_scope) adds its checkout to that scope, after checking
  that kb can hold a second directory and that the checkout is in no other scope. Run on a stub kb.
- domain-modeling: a record is a project.decision.record in production Odoo, read through kb, with
  the project roles that may accept one; the glossary is read through kb with its _Areas_.
- every skill and agent that reads decision records names kb adr check and says an unreadable copy
  is "decision records unavailable", never "none".

Usage: uv run --no-project --with jinja2 python tests/test_decision_records.py
"""

import os
import pathlib
import subprocess
import sys
import tempfile

import jinja2

ROOT = pathlib.Path(__file__).resolve().parent.parent
os.chdir(ROOT)
ENV = jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True,
                         loader=jinja2.FileSystemLoader("."))
KB_SETUP = "template/nix/scripts/kb-setup.sh.jinja"
SKILLS = "template/.claude/skills"
DOMAIN = f"{SKILLS}/domain-modeling/SKILL.md.jinja"

failures = []


def check(what, cond, detail=""):
    print(f"  {'ok  ' if cond else 'FAIL'} {what}")
    if not cond:
        failures.append(what)
        if detail:
            print(f"       {detail}")


def render(path, **answers):
    base = dict(project_name="acme-odoo-16", project_dir_var="ACME_DIR", odoo_channel="Odoo connector", odoo_mcp="")
    base.update(answers)
    base.setdefault("kb_scope", base["project_name"])
    return ENV.get_template(path).render(**base)


print("kb-setup")
STUB = """#!/usr/bin/env bash
echo "$*" >> "$KB_LOG"
if [ "$1" = "scope" ] && [ "$3" = "--help" ] && [ -n "$KB_OLD" ]; then exit 2; fi
exit 0
"""
with tempfile.TemporaryDirectory() as tmp:
    tmp = pathlib.Path(tmp)
    bin_dir = tmp / "bin"
    bin_dir.mkdir()
    for name, body in (("kb", STUB), ("kb-setup", "#!/usr/bin/env bash\nexit 0\n")):
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    project = tmp / "acme-odoo-16"
    project.mkdir()
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    (project / ".copier-answers.yml").write_text("project_name: acme-odoo-16\n")   # the checkout guard
    script = tmp / "kb-setup.sh"
    script.write_text(render(KB_SETUP))
    syntax = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
    check("bash -n", syntax.returncode == 0, syntax.stderr)
    for old in (False, True):
        log = tmp / f"log-{old}"
        env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", KB_LOG=str(log), HOME=str(tmp))
        if old:
            env["KB_OLD"] = "1"
        proc = subprocess.run(["bash", str(script)], cwd=project, env=env, capture_output=True, text=True)
        calls = log.read_text().splitlines() if log.exists() else []
        label = "old kb" if old else "kb"
        check(f"{label}: exit 0", proc.returncode == 0, proc.stderr)
        check(f"{label}: scope add, then status", calls[0].startswith("scope add acme-odoo-16 ")
              and calls[-1] == "status", calls)
        check(f"{label}: no decision record prefix written (Odoo issues the keys)",
              not [c for c in calls if c.startswith("scope adr")], calls)
        glossary = [c for c in calls if c.startswith("scope glossary") and not c.endswith("--help")]
        check(f"{label}: {'no glossary source' if old else 'scope glossary acme-odoo-16'}",
              glossary == ([] if old else ["scope glossary acme-odoo-16"]), calls)
        said = "kb-setup: this kb cannot read the glossary yet: nix run .#kb-setup -- --upgrade"
        check(f"{label}: the glossary upgrade line {'printed' if old else 'absent'}",
              (said in proc.stdout) == old, proc.stdout)

print("kb-setup: a kb scope shared with the project this one replaces")
SHARED_STUB = """#!/usr/bin/env bash
echo "$*" >> "$KB_LOG"
case "$*" in
  "scope add --help") echo "Usage: kb scope add [OPTIONS] NAME [PATH]"; [ -n "$KB_OLD" ] || echo "  --primary  Make PATH primary"
    [ -z "$KB_LONG_HELP" ] || printf '  --option%s  An option after it\n' $(seq 9000) ;;
  "scope which "*) if [ -n "$KB_WHICH" ]; then echo "$KB_WHICH"; else exit 3; fi ;;
esac
exit 0
"""
with tempfile.TemporaryDirectory() as tmp:
    tmp = pathlib.Path(tmp)
    bin_dir = tmp / "bin"
    bin_dir.mkdir()
    for name, body in (("kb", SHARED_STUB), ("kb-setup", "#!/usr/bin/env bash\nexit 0\n")):
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    project = tmp / "acme-odoo-20"
    project.mkdir()
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    (project / ".copier-answers.yml").write_text("project_name: acme-odoo-20\n")   # the checkout guard
    script = tmp / "kb-setup.sh"
    script.write_text(render(KB_SETUP, project_name="acme-odoo-20", kb_scope="acme-odoo-16"))
    check("shared: bash -n", subprocess.run(["bash", "-n", str(script)]).returncode == 0)
    check("shared: the default render keeps its one scope add, no check",
          "scope which" not in render(KB_SETUP) and "--primary" not in render(KB_SETUP))

    def setup(**extra):
        log = tmp / "log"
        log.unlink(missing_ok=True)
        env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", KB_LOG=str(log), HOME=str(tmp), **extra)
        proc = subprocess.run(["bash", str(script)], cwd=project, env=env, capture_output=True, text=True)
        return proc, (log.read_text().splitlines() if log.exists() else [])

    for which in ("", "acme-odoo-16"):
        proc, calls = setup(KB_WHICH=which)
        adds = [c for c in calls if c.startswith("scope add ") and not c.endswith("--help")]
        check(f"shared, checkout {'new' if not which else 'there already'}: one scope add into the shared scope,"
              " no --primary or --force", proc.returncode == 0 and adds == [f"scope add acme-odoo-16 {project}"],
              (proc.stderr, calls))
        check(f"shared, checkout {'new' if not which else 'there already'}: its glossary, then status",
              "scope glossary acme-odoo-16" in calls and calls[-1] == "status", calls)
    proc, calls = setup(KB_LONG_HELP="1")
    check("shared, --primary at the top of a help longer than a pipe's buffer: found", proc.returncode == 0,
          proc.stderr)
    proc, calls = setup(KB_OLD="1")
    check("shared, kb without several directories: stops before any scope add, naming --upgrade",
          proc.returncode == 1 and "nix run .#kb-setup -- --upgrade" in proc.stderr
          and not [c for c in calls if c.startswith("scope add ") and not c.endswith("--help")], (proc.stderr, calls))
    proc, calls = setup(KB_WHICH="acme-odoo-20")
    check("shared, checkout in its own scope from before: not moved, the way to move it said",
          proc.returncode == 1 and f"kb scope remove acme-odoo-20 {project}" in proc.stderr
          and not [c for c in calls if c.startswith("scope add ") and not c.endswith("--help")], (proc.stderr, calls))

print("domain-modeling")
for server in ("", "shop-odoo"):
    text = render(DOMAIN, **(dict(odoo_channel="`shop-odoo` MCP server", odoo_mcp="mcp__shop-odoo__")
                             if server else {}))
    label = f"through {server}" if server else "through the connector"
    check(f"{label}: no jinja left", "{%" not in text and "{{" not in text)
    check(f"{label}: Writing a record", "## Writing a record" in text)
    check(f"{label}: written to production Odoo", "`project.decision.record` in production Odoo" in text, text[:900])
    check(f"{label}: no numbering script", "adr-number.sh" not in text)
    check(f"{label}: read through kb", "kb search --kind adr" in text)
    check(f"{label}: the glossary through kb", "kb search --kind term" in text)
    check(f"{label}: _Areas_ in the glossary format", "_Areas_:" in text)
    check(f"{label}: the project roles named", "Editor or Admin role" in text)
    check(f"{label}: the tools named", f"`{'mcp__shop-odoo__' if server else ''}create` `project.decision.record`" in text)

print("an unreadable copy is said, never read as none")
# Every paragraph of a skill or an agent that reads decision records (kb search --kind adr) names
# kb adr check and what an unavailable copy means, so an empty search is never taken for "none".
readers = []
for path in sorted(pathlib.Path("template/.claude").rglob("*")):
    if path.suffix not in (".jinja", ".md") or not path.is_file():
        continue
    for i, paragraph in enumerate(path.read_text().split("\n\n")):
        if "--kind adr" in paragraph:
            readers.append(path)
            check(f"{path.relative_to('template/.claude')} paragraph {i}: kb adr check, decision records unavailable",
                  "kb adr check" in paragraph and "decision records unavailable" in paragraph, paragraph[:300])
for expected in ("agents/dev.md.jinja", "agents/review.md.jinja", "agents/verify.md.jinja",
                 "skills/code-patterns/SKILL.md.jinja", "skills/pre-pr-checklist/SKILL.md.jinja",
                 "skills/pipeline/references/phase-0-memory.md.jinja", "skills/domain-modeling/SKILL.md.jinja"):
    check(f"{expected}: reads decision records", pathlib.Path("template/.claude", expected) in readers)
grill = pathlib.Path(f"{SKILLS}/grill/SKILL.md.jinja").read_text()
check("grill: an unavailable copy reported, never taken for none",
      "decision records kb says are unavailable are reported as such, never taken for none" in grill)
pipeline = pathlib.Path(f"{SKILLS}/pipeline/references/phase-1-task.md.jinja").read_text()
check("pipeline: the task start's kb context needs kb adr check before 'none apply'",
      "No decision record in the list\n     counts only once `kb adr check` passes" in pipeline)
text = render(DOMAIN)
check("domain-modeling: the rule rendered",
      'say "decision records unavailable" and leave that judgement open, never "no decision record covers it"'
      in text)

print(f"{'FAIL' if failures else 'ok'}: decision records corpus, {len(failures)} failure(s)")
sys.exit(1 if failures else 0)
