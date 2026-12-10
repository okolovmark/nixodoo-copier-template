#!/usr/bin/env python3
"""Blast-radius classifier for Odoo addons changes.

Tags a change set by how much damage it can do on a live database:
  high   -- code that creates/mutates business documents (journal entries,
            stock moves, payslips), raw SQL writes (a cr.execute with a statement
            that is not a read: SELECT ... FOR UPDATE locks rows, it writes
            nothing; SELECT ... INTO and EXPLAIN ANALYZE of a write do),
            stored-field definitions (schema change + recompute on update),
            migration scripts
  medium -- other server-side .py, security rules, data records, manifests
  low    -- views, reports, static assets, docs, tests, translations

Usage (content-aware, preferred -- scans the changed lines):
  blast-radius.py --repo <addons-repo> --range <base>..<head>
Usage (path-only, e.g. from a PR file list, one path per line):
  blast-radius.py --files-from - < changed_files.txt

Extra high-risk models: env BLAST_HIGH_MODELS=my.model,other.model

Output: one "MODULE <name>: <tier> -- <reasons>" line per touched module,
a module the range adds or removes included (its manifest is looked up at both
ends of the range, not in the working tree), then
"BLAST_RADIUS=<high|medium|low>" (max across modules) for scripting.
Always exits 0; parse the last line.
"""
import argparse
import os
import re
import subprocess
import sys
from collections import defaultdict

TIERS = {"low": 0, "medium": 1, "high": 2}

HIGH_MODELS = {
    "account.move", "account.move.line", "account.payment",
    "account.partial.reconcile", "account.bank.statement",
    "stock.move", "stock.move.line", "stock.quant", "stock.valuation.layer",
    "hr.payslip", "hr.payslip.line", "hr.payslip.run",
}
HIGH_MODELS |= {
    m.strip() for m in os.environ.get("BLAST_HIGH_MODELS", "").split(",") if m.strip()
}

MODEL_RE = re.compile(r"['\"](%s)['\"]" % "|".join(re.escape(m) for m in sorted(HIGH_MODELS)))
SQL_EXEC_RE = re.compile(r"\b_?cr\.execute\s*\(")
SQL_WRITE_KW_RE = re.compile(r"\b(INSERT|UPDATE|DELETE|ALTER|TRUNCATE)\b", re.I)
# Row locks of a read: SELECT ... FOR [NO KEY] UPDATE / FOR [KEY] SHARE write nothing.
ROW_LOCK_RE = re.compile(r"\bFOR\s+(?:NO\s+KEY\s+)?UPDATE\b|\bFOR\s+(?:KEY\s+)?SHARE\b", re.I)
# The statement as a literal right after execute(, bare or inside SQL(...) / sql.SQL(...).
SQL_LITERAL_RE = re.compile(r"""\s*(?:[\w.]*SQL\s*\(\s*)?[rRbBuUfF]{0,2}("{3}|'{3}|"|')""")
# Statements that only read (a WITH is judged by what its parts do; a SELECT ... INTO
# creates a table).
SQL_READ_LEAD_RE = re.compile(r"[\s(]*(SELECT|SHOW|VALUES|TABLE)\b", re.I)
SELECT_INTO_RE = re.compile(r"\bINTO\b", re.I)
# EXPLAIN plans a statement; with ANALYZE it runs it.
EXPLAIN_RE = re.compile(r"[\s(]*EXPLAIN\b(\s*\([^)]*\))?(\s+(ANALYZE|VERBOSE|COSTS|BUFFERS|SETTINGS|WAL|TIMING"
                        r"|SUMMARY|FORMAT\s+\w+)\b)*", re.I)
EXEC_LINES = 15  # how far a multi-line execute( call is followed
STORED_FIELD_RE = re.compile(r"\bstore\s*=\s*True\b")

LOW_DIR_RE = re.compile(r"^(views|report|reports|static|readme|demo|doc|docs|tests|i18n)/")
LOW_FILE_RE = re.compile(r"(^README\.(rst|md)$|\.pot?$|\.md$|\.rst$|\.html$|\.scss$|\.css$|\.js$)")


def classify_path(relpath):
    """Tier from the path alone. Returns (tier, reason) or None for ignorable."""
    if "/migrations/" in "/" + relpath or relpath.startswith("migrations/"):
        return "high", "migration script"
    if LOW_DIR_RE.match(relpath) or LOW_FILE_RE.search(os.path.basename(relpath)):
        return "low", None
    if relpath.startswith("security/"):
        return "medium", "security change"
    if relpath.startswith("data/"):
        return "medium", "data records"
    if os.path.basename(relpath) == "__manifest__.py":
        return "medium", "manifest change"
    if relpath.endswith(".py"):
        return "medium", "server-side code"
    if relpath.endswith(".xml"):
        return "medium", "xml outside views/ (may be data)"
    return "low", None


def execute_call(lines, index, start):
    """The text of the execute( call opening at lines[index][start:], followed over the
    next lines until its parentheses balance (at most EXEC_LINES lines)."""
    text, depth = "", 1
    for line in lines[index:index + EXEC_LINES]:
        piece = line[start:] if not text else "\n" + line
        start = 0
        for pos, char in enumerate(piece):
            depth += {"(": 1, ")": -1}.get(char, 0)
            if depth == 0:
                return text + piece[:pos]
        text += piece
    return text


def statement_writes(statement):
    """Whether one SQL statement writes, judged by its first keyword: a read stays a read
    whatever its row locks or string values say, but a SELECT ... INTO creates a table and
    an EXPLAIN ANALYZE runs the statement it explains."""
    explain = EXPLAIN_RE.match(statement)
    if explain:
        if not re.search(r"\bANALYZE\b", explain.group(0), re.I):
            return False  # a plan only
        statement = statement[explain.end():]
    lead = SQL_READ_LEAD_RE.match(statement)
    if lead:
        return lead.group(1).upper() == "SELECT" and bool(SELECT_INTO_RE.search(statement))
    return bool(SQL_WRITE_KW_RE.search(ROW_LOCK_RE.sub(" ", statement)))


def is_sql_write(call):
    """Whether an execute( call writes. A literal is judged statement by statement (it may
    hold several, split on ";"). A statement held in a variable is judged by the write
    keywords on the call itself."""
    literal = SQL_LITERAL_RE.match(call)
    if literal:
        quote = literal.group(1)
        end = call.find(quote, literal.end())
        statement = call[literal.end():end if end >= 0 else None]
        return any(statement_writes(part) for part in statement.split(";") if part.strip())
    return bool(SQL_WRITE_KW_RE.search(ROW_LOCK_RE.sub(" ", call)))


def scan_changed_lines(lines):
    """Content markers that raise a .py file to high. Returns list of reasons."""
    reasons = set()
    for index, line in enumerate(lines):
        if MODEL_RE.search(line):
            reasons.add("touches %s" % ", ".join(sorted(set(MODEL_RE.findall(line)))))
        if STORED_FIELD_RE.search(line):
            reasons.add("stored field definition changed (schema/recompute on update)")
        for call in SQL_EXEC_RE.finditer(line):
            if is_sql_write(execute_call(lines, index, call.end())):
                reasons.add("raw SQL write")
    return sorted(reasons)


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", repo] + list(args),
        check=True, capture_output=True, text=True,
    ).stdout


def range_ends(range_):
    """(base, head) of a git range A..B or A...B; a single revision R, which git diffs
    against the working tree, as (R, HEAD)."""
    for sep in ("...", ".."):
        if sep in range_:
            base, head = range_.split(sep, 1)
            return base or "HEAD", head or "HEAD"
    return range_, "HEAD"


def has_manifest(repo, module, revs):
    """Whether `module` is an addon at any of `revs`: at the head for a module the range
    adds, at the base for one it removes."""
    return any(
        subprocess.run(["git", "-C", repo, "cat-file", "-e", "%s:%s/__manifest__.py" % (rev, module)],
                       capture_output=True).returncode == 0
        for rev in revs
    )


def changed_lines(repo, range_, path):
    """Added/removed lines of one file in the range (diff hunk content)."""
    out = git(repo, "diff", "-U0", range_, "--", path)
    lines = []
    for ln in out.splitlines():
        if ln.startswith(("+++", "---")):
            continue
        if ln.startswith(("+", "-")):
            lines.append(ln[1:])
    return lines


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", help="addons git repo (enables content scan)")
    ap.add_argument("--range", dest="range_", help="git range, e.g. origin/16.0..HEAD")
    ap.add_argument("--files-from", help="file with changed paths, '-' for stdin")
    args = ap.parse_args()

    added = set()
    if args.repo and args.range_:
        files, statuses = [], {}
        for row in git(args.repo, "diff", "--name-status", "--no-renames", args.range_).splitlines():
            status, _, path = row.partition("\t")
            if path:
                files.append(path)
                statuses[path] = status
        added = {path.split("/", 1)[0] for path, status in statuses.items()
                 if status == "A" and path.count("/") == 1 and path.endswith("/__manifest__.py")}
        ends = range_ends(args.range_)
        addon = {}
        content_mode = True
    elif args.files_from:
        src = sys.stdin if args.files_from == "-" else open(args.files_from)
        files = [ln.strip() for ln in src if ln.strip()]
        content_mode = False
    else:
        ap.error("need --repo + --range, or --files-from")

    modules = defaultdict(lambda: {"tier": "low", "reasons": set()})
    for path in files:
        parts = path.split("/", 1)
        if len(parts) < 2:
            continue  # repo-root file (CI config, README) -- not a module
        module, relpath = parts
        if content_mode:
            if module not in addon:
                addon[module] = has_manifest(args.repo, module, ends)
            if not addon[module]:
                continue  # not an addon dir
        tier, reason = classify_path(relpath)
        entry = modules[module]
        if module in added:
            entry["reasons"].add("new module (install with -i)")
        if reason:
            entry["reasons"].add(reason)
        if TIERS[tier] > TIERS[entry["tier"]]:
            entry["tier"] = tier
        if content_mode and relpath.endswith(".py") and "tests/" not in relpath:
            for r in scan_changed_lines(changed_lines(args.repo, args.range_, path)):
                entry["reasons"].add(r)
                entry["tier"] = "high"

    if not modules:
        print("BLAST_RADIUS=low")
        return
    overall = "low"
    for module in sorted(modules):
        entry = modules[module]
        reasons = "; ".join(sorted(entry["reasons"])) or "cosmetic surfaces only"
        if not content_mode:
            reasons += " (path-only scan)"
        print("MODULE %s: %s -- %s" % (module, entry["tier"], reasons))
        if TIERS[entry["tier"]] > TIERS[overall]:
            overall = entry["tier"]
    print("BLAST_RADIUS=%s" % overall)


if __name__ == "__main__":
    main()
