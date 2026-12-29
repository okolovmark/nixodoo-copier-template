#!/usr/bin/env python3
"""Vale with the STE-lite style (references/ste-lite.md), on the lines a change touched.

    python3 ste-lint.py [--base REF | --all] [--min warning|suggestion] FILE...
    python3 ste-lint.py --hook          (PostToolUse of Edit, Write and Bash: the call's JSON on stdin)
    python3 ste-lint.py --setup         (build Vale now)

Lines checked: by default those the working tree changed against HEAD; with --base REF, those
changed since the merge base of REF and HEAD, committed or not; with --all, every line. A file git
does not track is checked whole. A long sentence counts as changed when its text is not in the
version compared with: one that only shares a line with a change keeps its words. Exit 1 when an
alert at or above --min (default warning) is on a checked line, 0 when none is, 3 when Vale
cannot run.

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
import time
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
# Vale names a long sentence by its first word alone and looks that word up in the source: past
# inline markup it takes another sentence's. The rule's message starts with the count of words,
# which with the first word tells the sentence (sentence_at).
SENTENCE_CHECK = "STELite.SentenceLength"
WORD = re.compile(r"\w+")
# what Vale counts no word of, per format, then the marks around words in any of them
UNCOUNTED = {
    ".rst": r"``.+?``|:\w+:(?=`)",
    ".md": r"`[^`]+`|\]\([^)\s]*\)",
    ".html": r"<(code|tt|pre)\b.*?</\1\s*>",
}
MARKUP = r"<[^<>]*>|&#?\w+;|[`*]"
# Vale reads the words of a list item as one block, never its sentences: this script counts those, by
# the limit and in the words of the same rule. An item starts at its marker and ends before the first
# line indented no further; in HTML it is what <li> holds.
SENTENCE_RULE = CONFIG.parent / "styles" / "STELite" / "SentenceLength.yml"
ITEM = re.compile(r"[ \t]*(?:[-*+]|\d+[.)]|#\.)[ \t]+(?=\S)")
SENTENCE_STOP = re.compile(r"[.!?][\"')\]]*(?=\s|$)|\n[ \t]*\n")
BLOCK_TAG = re.compile(r"</?(?:p|li|ul|ol|div|h\d|t[dhr]|table|section|br|dt|dd|blockquote)\b", re.I)
SENTENCE_END = re.compile(r"[.!?]|\n\s*\n")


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


def change_of(path, base):
    """What to check of `path`: (the lines changed, the text before the change), or None for the whole file."""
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
    return lines_of(diff.stdout), git(folder, "show", f"{since}:./{path.name}").stdout


def lines_of(diff):
    """The new-side line numbers a unified diff with no context adds or changes."""
    lines = set()
    for match in HUNK.finditer(diff):
        start, count = int(match.group(1)), int(match.group(2) or 1)
        lines.update(range(start, start + count))
    return lines


def counted(text, suffix):
    """`text` with what Vale counts no word of blanked, every other character where it was."""

    def blank(match):
        spaces = re.sub(r"[^\n]", " ", match.group())
        return "." + spaces[1:] if BLOCK_TAG.match(match.group()) else spaces

    uncounted = UNCOUNTED.get(suffix)
    if uncounted:
        text = re.sub(uncounted, blank, text, flags=re.S | re.I)
    return re.sub(MARKUP, blank, text)


def sentence_at(alert, plain, words, places, taken):
    """(start, end) of a long-sentence alert's sentence in the source, or None: the one of as many
    words that starts with the word Vale matched, the nearest to Vale's line. `places` holds
    the indexes of each word in `words`, `taken` the starts already given to an alert."""
    count = re.match(r"\d+", alert.get("Message", ""))
    if not count:
        return None
    count, found = int(count.group()), []
    for i in places.get(alert.get("Match"), ()):
        word = words[i]
        if word.start() in taken or i + count > len(words):
            continue
        end = words[i + count - 1].end()
        after = words[i + count].start() if i + count < len(words) else len(plain)
        stop = SENTENCE_END.search(plain, end, after)
        if stop:
            end = stop.end()
        elif after < len(plain):
            continue
        before = words[i - 1].end() if i else 0
        starts = i == 0 or bool(SENTENCE_END.search(plain, before, word.start()))
        line = plain.count("\n", 0, word.start()) + 1
        found.append((not starts, abs(line - alert.get("Line", 0)), word.start(), end))
    if not found:
        return None
    taken.add(min(found)[2])
    return min(found)[2:]


def item_spans(text, suffix):
    """(start, end) of what each list item holds; a nested item is in its parent's span and in one of its own."""
    if suffix == ".html":
        opened, spans = [], []
        for tag in re.finditer(r"<(/?)li\b[^>]*>", text, re.I):
            if not tag.group(1):
                opened.append(tag.end())
            elif opened:
                spans.append((opened.pop(), tag.start()))
        return spans
    opened, spans, at, after_blank = [], [], 0, True
    for line in text.splitlines(keepends=True):
        if line.strip():
            indent = len(line) - len(line.lstrip())
            mark = ITEM.match(line)
            # in rst a line inside a paragraph that starts with a dash is no item
            if mark and suffix == ".rst" and not after_blank and indent not in [i for i, _ in opened]:
                mark = None
            # in Markdown an item's paragraph may go on unindented
            if mark or after_blank or suffix != ".md":
                while opened and opened[-1][0] >= indent:
                    spans.append((opened.pop()[1], at))
            if mark:
                opened.append((indent, at + mark.end()))
        after_blank = not line.strip()
        at += len(line)
    return spans + [(start, at) for _, start in opened]


def item_alerts(text, plain, suffix):
    """The long sentences of the list items, as Vale's rule would report them."""
    rule = SENTENCE_RULE.read_text()
    most = int(re.search(r"^max:\s*(\d+)", rule, re.M).group(1))
    message = re.search(r'^message:\s*"(.*)"', rule, re.M).group(1)
    spans, found = item_spans(text, suffix), {}
    # a nested item starts a sentence of its own; in HTML its tag is a stop already
    starts = [] if suffix == ".html" else [text.rfind("\n", 0, start) + 1 for start, _ in spans]
    for start, end in spans:
        stops = {stop.end() for stop in SENTENCE_STOP.finditer(plain, start, end)}
        cuts = sorted({start, end, *stops, *(at for at in starts if start < at < end)})
        for a, b in zip(cuts, cuts[1:]):
            words = list(WORD.finditer(plain, a, b))
            if len(words) > most:
                first = words[0]
                column = first.start() - text.rfind("\n", 0, first.start())
                found[first.start()] = {
                    "Check": SENTENCE_CHECK,
                    "Severity": "warning",
                    "Match": first.group(),
                    "Line": text.count("\n", 0, first.start()) + 1,
                    "Span": [column, column + len(first.group()) - 1],
                    "Message": message.replace("%s", str(len(words))),
                    "Sentence": (first.start(), b),
                }
    return [found[at] for at in sorted(found)]


def flat(text):
    return " ".join(text.split())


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
        change = None if every else change_of(path, base)
        text = path.read_text(errors="replace")
        plain = counted(text, path.suffix)
        listed = item_alerts(text, plain, path.suffix) if LEVELS[minimum] <= LEVELS["warning"] else []
        # Vale's own alerts are of no list item
        words, places, taken = list(WORD.finditer(plain)), {}, {alert["Sentence"][0] for alert in listed}
        for i, word in enumerate(words):
            places.setdefault(word.group(), []).append(i)
        lines, before = change or (set(), "")
        before = flat(before)
        for alert in [*alerts, *listed]:
            sentence = alert.get("Sentence")
            if sentence is None and alert.get("Check") == SENTENCE_CHECK:
                sentence = sentence_at(alert, plain, words, places, taken)
            if sentence:
                start, end = sentence
                column = start - (plain.rfind("\n", 0, start) + 1) + 1
                alert["Line"] = plain.count("\n", 0, start) + 1
                alert["Span"] = [column, column + len(alert["Match"]) - 1]
            first = alert.get("Line", 0)
            last = first + alert.get("Match", "").count("\n")
            if change is None:
                touched = True
            elif sentence:
                touched = flat(text[start:end]) not in before
            else:
                touched = bool(lines.intersection(range(first, last + 1)))
            if touched:
                keep.append((path, alert))
            else:
                other += 1
    keep.sort(key=lambda each: (paths.index(each[0]), each[1].get("Line", 0)))
    return keep, other


def render(alerts, other):
    out = []
    for path, alert in alerts:
        span = alert.get("Span") or [0]
        out.append(f"{path}:{alert.get('Line')}:{span[0]} {alert.get('Severity')} {alert.get('Check')}: {alert.get('Message')}")
    if other:
        out.append(f"{other} more on lines this change did not touch (fixed when a change touches them; --all lists them)")
    return out


def written_docs(event):
    """The readme fragments and release notes a Bash command names and wrote: those that changed while
    it ran. A name counts from every folder the command stands in, enters or names."""
    command = (event.get("tool_input") or {}).get("command") or ""
    values = {}
    for name, value in re.findall(r"""(?:^|[\s;&|(])([A-Za-z_]\w*)=["']?([^\s"';&|]+)""", command):
        values[name] = re.sub(r"\$\{?(\w+)\}?", lambda m: values.get(m.group(1), m.group()), value)
    command = re.sub(r"\$\{?(\w+)\}?", lambda m: values.get(m.group(1), m.group()), command)
    # os.path, not Path: any text of a command may come through here, and these raise on none of it
    here = event.get("cwd") or os.getcwd()
    folders = [here]
    for folder in re.findall(r"""\bcd\s+["']?([^\s"';&|]+)""", command):
        here = os.path.join(here, os.path.expanduser(folder))
        folders.append(here)
    folders += re.findall(r"""(?<![\w.$~/])/[^\s"'`;&|()<>:,=]+""", command)
    names = re.findall(r"""[^\s"'`;&|()<>=,]+\.(?:rst|md|html)\b""", command)
    since = time.time() - (event.get("duration_ms") or 120_000) / 1000 - 5
    docs = {}
    for name in dict.fromkeys(names):
        for folder in dict.fromkeys(folders):
            path = os.path.normpath(os.path.join(folder, os.path.expanduser(name)))
            if DOC_FILE.search(path) and os.path.isfile(path) and os.path.getmtime(path) >= since:
                docs[path] = None
    return [Path(path) for path in docs]


def hook():
    event = json.load(sys.stdin)
    if event.get("tool_name") == "Bash":
        docs = written_docs(event)
    else:
        path = (event.get("tool_input") or {}).get("file_path") or ""
        docs = [Path(path)] if DOC_FILE.search(path) and Path(path).is_file() else []
    if not docs:
        return 0
    try:
        alerts, _ = lint(docs, build=False)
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
