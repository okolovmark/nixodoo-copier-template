#!/usr/bin/env python3
"""Decision records in production Odoo, read through kb (ADR 0006), and the kb setup behind them.

- kb-setup: `kb scope add`, then `kb scope glossary <scope>`, then `kb status`; never `kb scope adr`,
  Odoo issues the keys; a kb without `kb scope glossary` gets one line and the setup goes on. Run
  on a stub kb.
- domain-modeling: a record is a project.decision.record in production Odoo, read through kb, with
  the project roles that may accept one; the glossary is read through kb with its _Areas_.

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

print(f"{'FAIL' if failures else 'ok'}: decision records corpus, {len(failures)} failure(s)")
sys.exit(1 if failures else 0)
