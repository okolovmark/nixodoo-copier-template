#!/usr/bin/env python3
"""Vale with the STE-lite style (references/ste-lite.md), on the lines a change touched.

    python3 ste-lint.py [--base REF | --all] [--min warning|suggestion] FILE...
    python3 ste-lint.py --hook          (PostToolUse: the tool call's JSON on stdin)
    python3 ste-lint.py --setup         (build Vale now)

Lines checked: by default those the working tree changed against HEAD; with --base REF, those
changed since the merge base of REF and HEAD, committed or not; with --all, every line. A file git
does not track is checked whole. Exit 1 when an alert at or above --min (default warning) is on a
checked line, 0 when none is, 3 when Vale cannot run.

Vale is the template's `vale` package (Vale with docutils' rst2html on its PATH), built the first
time from the template version the project is on and kept at ~/.local/state/ste-lint/vale.
STE_LINT_VALE names another binary.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG = HERE.parent / "vale" / ".vale.ini"
PROJECT = HERE.parents[3]
STATE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "ste-lint"
LINK = STATE / "vale"
LEVELS = {"suggestion": 0, "warning": 1, "error": 2}
# what the hook checks: readme fragments and release notes
DOC_FILE = re.compile(r"/readme/[^/]+\.(?:rst|md)$|_release_notes/notes/[^/]+\.html$")
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", re.M)


class Unavailable(Exception):
    pass


def flake_ref():
    answers = PROJECT / ".copier-answers.yml"
    ref = ""
    if answers.is_file():
        found = re.search(r"^_commit:\s*(\S+)", answers.read_text(), re.M)
        ref = found.group(1) if found and re.fullmatch(r"v\d+\.\d+\.\d+", found.group(1)) else ""
    return f"github:okolovmark/nixodoo-copier-template{'/' + ref if ref else ''}#vale"


def vale_binary(build=True):
    if os.environ.get("STE_LINT_VALE"):
        return os.environ["STE_LINT_VALE"]
    flake = flake_ref()
    ref_file = STATE / "vale.ref"
    binary = LINK / "bin" / "vale"
    if binary.exists() and ref_file.is_file() and ref_file.read_text().strip() == flake:
        return str(binary)
    if not build:
        raise Unavailable(f"Vale is not built yet: run `python3 {Path(__file__)} --setup` once")
    STATE.mkdir(parents=True, exist_ok=True)
    print(f"ste-lint: building {flake}, kept at {LINK}", file=sys.stderr)
    done = subprocess.run(["nix", "build", flake, "--out-link", str(LINK)], stdout=sys.stderr)
    if done.returncode != 0 or not binary.exists():
        raise Unavailable(f"Vale did not build ({flake})")
    ref_file.write_text(flake + "\n")
    return str(binary)


def git(folder, *args):
    return subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True)


def changed_lines(path, base):
    """The lines of `path` to check: a set, or None for the whole file."""
    folder = path.parent
    if git(folder, "ls-files", "--error-unmatch", "--", path.name).returncode != 0:
        return None
    if base:
        merge_base = git(folder, "merge-base", base, "HEAD")
        if merge_base.returncode != 0:
            raise Unavailable(f"no merge base of {base} and HEAD in {folder}")
        since = merge_base.stdout.strip()
    else:
        since = "HEAD"
    diff = git(folder, "diff", "-U0", "--no-ext-diff", since, "--", path.name)
    if diff.returncode != 0:
        raise Unavailable(diff.stderr.strip() or f"git diff failed in {folder}")
    return lines_of(diff.stdout)


def lines_of(diff):
    """The new-side line numbers a unified diff with no context adds or changes."""
    lines = set()
    for match in HUNK.finditer(diff):
        start, count = int(match.group(1)), int(match.group(2) or 1)
        lines.update(range(start, start + count))
    return lines


def run_vale(binary, files, minimum):
    try:
        done = subprocess.run(
            [binary, "--config", str(CONFIG), "--output", "JSON", "--minAlertLevel", minimum, *map(str, files)],
            capture_output=True,
            text=True,
        )
    except OSError as error:
        raise Unavailable(f"Vale did not start: {error}") from error
    try:
        return json.loads(done.stdout or "{}")
    except json.JSONDecodeError as error:
        raise Unavailable((done.stderr or done.stdout).strip()[:500] or "Vale printed no JSON") from error


def lint(files, base=None, every=False, minimum="warning", build=True):
    """(alerts on checked lines, count of alerts on other lines), alerts as (path, alert) pairs."""
    paths = [Path(f).resolve() for f in files]
    report = run_vale(vale_binary(build), paths, minimum)
    keep, other = [], 0
    for path in paths:
        alerts = report.get(str(path), [])
        wanted = None if every else changed_lines(path, base)
        for alert in alerts:
            first = alert.get("Line", 0)
            last = first + alert.get("Match", "").count("\n")
            if wanted is None or wanted.intersection(range(first, last + 1)):
                keep.append((path, alert))
            else:
                other += 1
    return keep, other


def render(alerts, other):
    out = []
    for path, alert in alerts:
        span = alert.get("Span") or [0]
        out.append(f"{path}:{alert.get('Line')}:{span[0]} {alert.get('Severity')} {alert.get('Check')}: {alert.get('Message')}")
    if other:
        out.append(f"{other} more on lines this change did not touch (fixed when a change touches them; --all lists them)")
    return out


def hook():
    event = json.load(sys.stdin)
    path = (event.get("tool_input") or {}).get("file_path") or ""
    if not DOC_FILE.search(path) or not Path(path).is_file():
        return 0
    try:
        alerts, _ = lint([path], build=False)
    except Unavailable as error:
        marker = Path("/tmp") / f".ste-lint-unavailable-{re.sub(r'[^A-Za-z0-9-]', '', str(event.get('session_id')))}"
        if marker.exists():
            return 0
        marker.touch()
        message = f"ste-lint: {error}"
    else:
        if not alerts:
            return 0
        message = "\n".join(
            [f"ste-lint: {len(alerts)} STE-lite alert(s) on the lines just written (style skill, references/ste-lite.md):"]
            + render(alerts, 0)
        )
    json.dump({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": message}}, sys.stdout)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("files", nargs="*")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--base", help="check the lines changed since the merge base of BASE and HEAD")
    scope.add_argument("--all", action="store_true", help="check every line")
    parser.add_argument("--min", choices=sorted(LEVELS, key=LEVELS.get), default="warning")
    parser.add_argument("--hook", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--setup", action="store_true", help="build Vale now")
    args = parser.parse_args()
    if args.hook:
        return hook()
    try:
        if args.setup:
            print(vale_binary())
            return 0
        if not args.files:
            parser.error("name the files to check")
        alerts, other = lint(args.files, args.base, args.all, args.min)
    except Unavailable as error:
        print(f"ste-lint: {error}", file=sys.stderr)
        return 3
    for line in render(alerts, other):
        print(line)
    print(f"ste-lint: {len(alerts)} alert(s) at {args.min} or above on {len(args.files)} file(s)")
    return 1 if alerts else 0


if __name__ == "__main__":
    sys.exit(main())
