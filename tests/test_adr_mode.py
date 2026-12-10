#!/usr/bin/env python3
"""adr_mode: where a project's decision records live, and what each mode renders.

- copier.yml: odoo needs use_kb and tickets_mcp odoo, kb needs use_kb; adr_key_prefix is the
  ticket prefix in upper case unless answered, and refuses what kb cannot take as a key prefix.
- kb-setup: in git mode `kb scope adr <scope> <prefix> --git`, in kb mode without --git, in odoo
  mode nothing; in every mode `kb scope glossary <scope>`; a kb without `kb scope adr` or
  `kb scope glossary` gets one line each and the setup goes on. Run on a stub kb.
- domain-modeling: each mode tells where a record is written; adr-number.sh and its section in git
  mode only; reading through kb wherever kb is.

Usage: uv run --no-project --with jinja2 --with pyyaml python tests/test_adr_mode.py
"""

import os
import pathlib
import re
import subprocess
import sys
import tempfile

import jinja2
import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
os.chdir(ROOT)
ENV = jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True,
                         loader=jinja2.FileSystemLoader("."))
ENV.filters["regex_search"] = lambda value, pattern: re.search(pattern, value)   # copier's filter
COPIER = yaml.safe_load((ROOT / "copier.yml").read_text())
KB_SETUP = "template/nix/scripts/{% if use_kb %}kb-setup.sh{% endif %}.jinja"
SKILLS = "template/{% if use_agent_layer %}.claude{% endif %}/skills"
DOMAIN = f"{SKILLS}/domain-modeling/SKILL.md.jinja"
NUMBER = f"{SKILLS}/domain-modeling/scripts/{{% if adr_mode == 'git' %}}adr-number.sh{{% endif %}}"

failures = []


def check(what, cond, detail=""):
    print(f"  {'ok  ' if cond else 'FAIL'} {what}")
    if not cond:
        failures.append(what)
        if detail:
            print(f"       {detail}")


def default_of(question, values):
    return ENV.from_string(COPIER[question]["default"]).render(**values)


def validator_of(question, values):
    return ENV.from_string(COPIER[question]["validator"]).render(**values).strip()


def render(path, **answers):
    base = dict(project_name="acme-odoo-16", project_dir_var="ACME_DIR", ticket_prefix="ACME",
                adr_key_prefix="ACME", use_kb=True, tickets_mcp="odoo", odoo_channel="Odoo connector",
                odoo_mcp="", project_member_access=False)
    base.update(answers)
    base.setdefault("adr_where", default_of("adr_where", base))
    return ENV.get_template(path).render(**base)


print("copier.yml")
for mode, values, refused in (
    ("odoo", dict(use_kb=True, tickets_mcp="odoo"), False),
    ("odoo", dict(use_kb=False, tickets_mcp="odoo"), True),
    ("odoo", dict(use_kb=True, tickets_mcp="none"), True),
    ("kb", dict(use_kb=True, tickets_mcp="none"), False),
    ("kb", dict(use_kb=False, tickets_mcp="none"), True),
    ("git", dict(use_kb=False, tickets_mcp="none"), False),
):
    said = validator_of("adr_mode", dict(adr_mode=mode, **values))
    check(f"adr_mode {mode} with {values}: {'refused' if refused else 'taken'}", bool(said) == refused, said)
check("adr_key_prefix: the ticket prefix in upper case", default_of("adr_key_prefix", dict(ticket_prefix="shop")) == "SHOP")
for prefix, ok in (("SHOP", True), ("KB2", True), ("shop", False), ("2KB", False), ("SH-OP", False)):
    said = validator_of("adr_key_prefix", dict(adr_key_prefix=prefix, use_kb=True, adr_mode="git"))
    check(f"adr_key_prefix {prefix}: {'taken' if ok else 'refused'}", (said == "") == ok, said)
check("adr_key_prefix: not checked in odoo mode",
      validator_of("adr_key_prefix", dict(adr_key_prefix="", use_kb=True, adr_mode="odoo")) == "")
check("adr_where: through kb with kb", "kb search --kind adr" in default_of(
    "adr_where", dict(use_kb=True, project_dir_var="ACME_DIR")))
check("adr_where: the files without kb", default_of(
    "adr_where", dict(use_kb=False, project_dir_var="ACME_DIR")) == "`$ACME_DIR/docs/adr/`")

print("adr-number.sh")
for mode in ("git", "odoo", "kb"):
    name = ENV.from_string(NUMBER.rsplit("/", 1)[1]).render(adr_mode=mode)
    check(f"{mode}: {'adr-number.sh' if mode == 'git' else 'no file'}", name == ("adr-number.sh" if mode == "git" else ""), name)
check("the script is still there", pathlib.Path(NUMBER).is_file())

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
    for mode, expected in (("git", 'scope adr acme-odoo-16 ACME --git'), ("kb", "scope adr acme-odoo-16 ACME"),
                           ("odoo", None)):
        script = tmp / f"kb-setup-{mode}.sh"
        script.write_text(render(KB_SETUP, adr_mode=mode))
        syntax = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
        check(f"{mode}: bash -n", syntax.returncode == 0, syntax.stderr)
        for old in (False, True):
            log = tmp / f"log-{mode}-{old}"
            env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", KB_LOG=str(log), HOME=str(tmp))
            if old:
                env["KB_OLD"] = "1"
            proc = subprocess.run(["bash", str(script)], cwd=project, env=env, capture_output=True, text=True)
            calls = log.read_text().splitlines() if log.exists() else []
            label = f"{mode}{' (old kb)' if old else ''}"
            check(f"{label}: exit 0", proc.returncode == 0, proc.stderr)
            check(f"{label}: scope add, then status", calls[0].startswith("scope add acme-odoo-16 ")
                  and calls[-1] == "status", calls)
            writes = [c for c in calls if c.startswith("scope adr") and not c.endswith("--help")]
            if expected is None or old:
                check(f"{label}: no prefix written", writes == [], calls)
            else:
                check(f"{label}: {expected}", writes == [expected], calls)
            said = "kb-setup: this kb cannot key decision records yet: nix run .#kb-setup -- --upgrade"
            check(f"{label}: the upgrade line {'printed' if old and expected else 'absent'}",
                  (said in proc.stdout) == bool(old and expected), proc.stdout)
            glossary = [c for c in calls if c.startswith("scope glossary") and not c.endswith("--help")]
            check(f"{label}: {'no glossary source' if old else 'scope glossary acme-odoo-16'}",
                  glossary == ([] if old else ["scope glossary acme-odoo-16"]), calls)
            if not old and expected:
                check(f"{label}: the glossary after the prefix",
                      calls.index(expected) < calls.index("scope glossary acme-odoo-16"), calls)
            said = "kb-setup: this kb cannot read the glossary yet: nix run .#kb-setup -- --upgrade"
            check(f"{label}: the glossary upgrade line {'printed' if old else 'absent'}",
                  (said in proc.stdout) == old, proc.stdout)

print("domain-modeling")
for mode, use_kb in (("git", True), ("git", False), ("odoo", True), ("kb", True)):
    text = render(DOMAIN, adr_mode=mode, use_kb=use_kb)
    label = f"{mode}{'' if use_kb else ' without kb'}"
    check(f"{label}: no jinja left", "{%" not in text and "{{" not in text)
    check(f"{label}: Writing a record", "## Writing a record" in text)
    check(f"{label}: adr-number.sh only in git mode", ("adr-number.sh" in text) == (mode == "git"))
    check(f"{label}: the glossary through kb only with kb", ("kb search --kind term" in text) == use_kb)
    check(f"{label}: _Areas_ in the format only with kb", ("_Areas_:" in text) == use_kb)
    check(f"{label}: reading through kb with kb", ("kb search --kind adr" in text) == use_kb)
    check(f"{label}: where it is written", {
        "git": "`$ACME_DIR/docs/adr/NNNN-slug.md`",
        "odoo": "`project.decision.record` in production Odoo",
        "kb": "kb records of kind `adr`",
    }[mode] in text, text[:900])
odoo = render(DOMAIN, adr_mode="odoo", project_member_access=True)
check("odoo with project_member_access: the project roles named", "Editor or Admin role" in odoo)
check("odoo without it: no roles", "Editor or Admin role" not in render(DOMAIN, adr_mode="odoo"))
git = render(DOMAIN, adr_mode="git", use_kb=False)
check("git without kb: no areas key (kb's alone)", "areas:" not in git and "modules: []" in git)
check("kb: the key the scope issues", "`ACME-ADR-<n>`" in render(DOMAIN, adr_mode="kb"))

print(f"{'FAIL' if failures else 'ok'}: adr_mode corpus, {len(failures)} failure(s)")
sys.exit(1 if failures else 0)
