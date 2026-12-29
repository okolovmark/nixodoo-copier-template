#!/usr/bin/env python3
"""The layout of the skills in a generated project.

A skill is read in two steps: SKILL.md when it is invoked, a file of its references/ when the work
gets there. After a compaction only the start of SKILL.md comes back, so it stays short and names
every file with the rest.

- SKILL.md is under 500 lines, rendered (the length Anthropic's skill docs advise).
- every relative link of a skill's or an agent's Markdown leads to a file of the project, and its
  anchor to a heading of that file: an answer that leaves a file out leaves its links out too.
- every file of references/ is named in the skill's own Markdown.
- the phase files pipeline-gates names (PHASE_FILES) are the pipeline skill's, all in its index.
- a project without the Teams skills (status_mcp none) has no step that runs one of them.
- a project without a production host has no deploy and no prod-ops skill, and neither its skills'
  Markdown and scripts nor its agents send the reader there.

Usage: python3 tests/test_skill_layout.py <generated project>
"""

import pathlib
import re
import sys

MAX_LINES = 500
LINK = re.compile(r"\[[^\]\n]*\]\(([^)\s]+)\)")

if len(sys.argv) != 2:
    sys.exit(__doc__)
CLAUDE = pathlib.Path(sys.argv[1]).resolve() / ".claude"
TEAMS_SKILLS = ("my-status", "teams-message")
failures = []


def check(what, cond, detail=""):
    if cond:
        return
    print(f"  FAIL {what}{': ' + detail if detail else ''}")
    failures.append(what)


def prose(path):
    """The file's lines outside code blocks, code spans blanked."""
    out, fence = [], None
    for line in path.read_text().splitlines():
        mark = re.match(r"\s*(`{3,}|~{3,})", line)
        if mark and (fence is None or mark[1].startswith(fence)):
            fence = None if fence else mark[1]
        elif fence is None:
            out.append(re.sub(r"`[^`]*`", "", line))
    return out


def anchors(path):
    """GitHub's anchor of each heading, from the text as written (code spans kept)."""
    out, fence = set(), False
    for line in path.read_text().splitlines():
        if re.match(r"\s*(`{3,}|~{3,})", line):
            fence = not fence
        elif not fence and re.match(r"#+ ", line):
            text = re.sub(r"[^\w\- ]", "", line.lstrip("#").strip().lower())
            out.add(text.replace(" ", "-"))
    return out


skills = sorted(CLAUDE.glob("skills/*/SKILL.md"))
check("the project has skills", bool(skills), str(CLAUDE))
links = 0
for skill in skills:
    lines = len(skill.read_text().splitlines())
    check(f"{skill.parent.name}: SKILL.md under {MAX_LINES} lines", lines < MAX_LINES, f"{lines} lines")
    texts = [p for p in skill.parent.rglob("*.md")]
    for ref in sorted(skill.parent.glob("references/*.md")):
        named = any(ref.name in p.read_text() for p in texts if p != ref)
        check(f"{skill.parent.name}: references/{ref.name} is named in the skill", named)
for page in sorted([*CLAUDE.glob("skills/**/*.md"), *CLAUDE.glob("agents/*.md")]):
    for target in LINK.findall("\n".join(prose(page))):
        if re.match(r"[a-z][a-z+.-]*:|/|<", target):
            continue
        links += 1
        name, _, anchor = target.partition("#")
        where = page if not name else (page.parent / name)
        label = f"{page.relative_to(CLAUDE)} -> {target}"
        check(f"{label}: the file exists", where.exists())
        if anchor and where.is_file():
            check(f"{label}: the heading exists", anchor in anchors(where))

left_out = [name for name in TEAMS_SKILLS if not (CLAUDE / "skills" / name).is_dir()]
for page in sorted([*CLAUDE.glob("skills/**/*.md"), *CLAUDE.glob("agents/*.md"), CLAUDE.parent / "CLAUDE.md"]):
    named = [name for name in left_out if name in page.read_text()]
    check(f"{page.relative_to(CLAUDE.parent)} names no Teams skill the project lacks", not named, ", ".join(named))

PROD_SKILLS = {"deploy": r"\bdeploy`? skill\b|skills/deploy/", "prod-ops": r"\bprod-ops\b"}
for name, pattern in PROD_SKILLS.items():
    if (CLAUDE / "skills" / name).is_dir():
        continue
    for page in sorted([*CLAUDE.glob("skills/**/*.md"), *CLAUDE.glob("skills/*/scripts/*"), *CLAUDE.glob("agents/*.md")]):
        if page.is_file():
            check(f"{page.relative_to(CLAUDE)} names no {name} skill, which the project lacks",
                  not re.search(pattern, page.read_text(errors="replace")))

gates = CLAUDE / "skills/pipeline-gates/hooks/gates.ts"
block = re.search(r"PHASE_FILES = \[(.*?)\]", gates.read_text(), re.S)
phases = re.findall(r"'([^']+)'", block[1]) if block else []
check("pipeline-gates names a file for each of the 8 phases", len(phases) == 8, str(phases))
index = (CLAUDE / "skills/pipeline/SKILL.md").read_text()
for number, name in enumerate(phases):
    check(f"Phase {number}: {name} exists", (CLAUDE / "skills/pipeline/references" / name).is_file())
    check(f"Phase {number}: {name} is in the pipeline's index", f"references/{name}" in index)
    check(f"Phase {number}: the file is that phase's", name.startswith(f"phase-{number}-"))

print(f"{'FAIL' if failures else 'ok'}: skill layout, {len(skills)} skills, {links} relative links, {len(failures)} failure(s)")
sys.exit(1 if failures else 0)
