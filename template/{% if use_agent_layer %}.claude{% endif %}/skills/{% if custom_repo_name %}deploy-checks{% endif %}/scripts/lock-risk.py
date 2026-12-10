#!/usr/bin/env python3
"""What a module update of a change set would run under an exclusive lock.

A live service holds locks on the tables it reads; a statement that needs an
AccessExclusiveLock waits behind them and ends in a lock timeout or a deadlock,
and the update fails half-way. The deploy runs such an update with the service
stopped (deploy skill, Step 2b). This lists what calls for that:

  migration DDL   a line the range adds to a migration or a hooks.py that runs
                  DROP TABLE, DROP COLUMN, ALTER TABLE, TRUNCATE or LOCK TABLE
  field removed   a stored field the range takes out of a model: at the end of
                  the update Odoo drops its column (ALTER TABLE ... DROP COLUMN).
                  A field another file of the repo still defines on the same
                  model is not listed; one defined outside the repo (an override
                  of a core field taken out) cannot be seen here, and is listed
  mixin extended  a module of the update that extends a widely inherited model
                  itself (mail.thread, base, ...): its update re-initializes
                  every table inheriting it while the registry holds only the
                  modules loaded before it, and drops the NOT NULL of each
                  column a later module owns, one ALTER TABLE per column

Usage:
  lock-risk.py --repo <addons repo> --range <base>..<head> [--modules a,b,...]

--modules is the planned -u list (the mixin check reads those modules at the
range's head); without it, the modules the range touches. Extra models to treat
as widely inherited: env LOCK_RISK_MIXINS=my.mixin,other.mixin

Output: one "LOCK_RISK <module>: <reason>" line per finding, sorted, then
"STEP_2B=<yes|no>" last. Always exits 0; parse the last line.
"""
import argparse
import ast
import os
import re
import subprocess
from collections import defaultdict

MIXINS = {
    "base", "mail.thread", "mail.activity.mixin", "mail.thread.cc", "mail.thread.blacklist",
    "mail.thread.phone", "mail.alias.mixin", "portal.mixin", "rating.mixin", "image.mixin",
    "avatar.mixin", "utm.mixin", "website.published.mixin", "website.seo.metadata",
    "sequence.mixin", "analytic.mixin",
}
MIXINS |= {m.strip() for m in os.environ.get("LOCK_RISK_MIXINS", "").split(",") if m.strip()}

DDL_RE = re.compile(r"\b(DROP\s+TABLE|DROP\s+COLUMN|ALTER\s+TABLE|TRUNCATE|LOCK\s+TABLE)\b", re.I)
NO_COLUMN = {"One2many", "Many2many"}  # no column of their own on the model's table
IN_ATTACHMENTS = {"Binary", "Image"}  # a column only with attachment=False
# What a new field of these types cannot do without: one that lacks it only changes the
# attributes of a field another module defines (an override, or selection_add).
FIRST_ARG = {"Many2one": "comodel_name", "One2many": "comodel_name", "Many2many": "comodel_name",
             "Selection": "selection"}


def git(repo, *args):
    return subprocess.run(["git", "-C", repo] + list(args), check=True, capture_output=True,
                          text=True).stdout


def show(repo, rev, path):
    """The file at `rev`, or None where it does not exist."""
    proc = subprocess.run(["git", "-C", repo, "show", "%s:%s" % (rev, path)], capture_output=True, text=True)
    return proc.stdout if proc.returncode == 0 else None


def grep_files(repo, rev, pattern, *pathspecs):
    """Paths at `rev` whose content matches the extended regex `pattern`."""
    proc = subprocess.run(["git", "-C", repo, "grep", "-l", "-E", pattern, rev, "--"] + list(pathspecs),
                          capture_output=True, text=True)
    return [line.split(":", 1)[1] for line in proc.stdout.splitlines() if ":" in line]


def range_ends(repo, range_):
    """(base, head) commits of a range A..B or A...B (whose base is the merge base)."""
    if "..." in range_:
        left, right = range_.split("...", 1)
        right = right or "HEAD"
        return git(repo, "merge-base", left or "HEAD", right).strip(), right
    left, right = range_.split("..", 1)
    return left or "HEAD", right or "HEAD"


def is_test(path):
    return "/tests/" in "/" + path


def is_ddl_path(path):
    return "/migrations/" in "/" + path or os.path.basename(path) == "hooks.py"


def string_or_list(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, (ast.List, ast.Tuple)):
        return [e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
    return None


def field_column(call):
    """(is a field definition, has a column of its own) of an assigned value. A field
    override that only changes attributes has no column of its own."""
    if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
            and isinstance(call.func.value, ast.Name) and call.func.value.id == "fields"):
        return False, False
    kwargs = {kw.arg: kw.value for kw in call.keywords if kw.arg}

    def true(name):
        return isinstance(kwargs.get(name), ast.Constant) and bool(kwargs[name].value)

    if call.func.attr in FIRST_ARG and not call.args and FIRST_ARG[call.func.attr] not in kwargs:
        return True, False
    if call.func.attr in NO_COLUMN or true("company_dependent"):
        return True, False
    if call.func.attr in IN_ATTACHMENTS and not (
            isinstance(kwargs.get("attachment"), ast.Constant) and kwargs["attachment"].value is False):
        return True, False
    store = kwargs.get("store")
    if isinstance(store, ast.Constant):
        return True, bool(store.value)
    return True, not ("compute" in kwargs or "related" in kwargs)


def model_classes(source):
    """One dict per Odoo model class in `source`: its model, whether it defines that model
    (`_name`) or extends it, whether it is transient, its fields {name: has a column}, its
    line. [] for a file that does not parse."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        attrs, fields = {}, {}
        for stmt in node.body:
            if not (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
                    and isinstance(stmt.targets[0], ast.Name)):
                continue
            name = stmt.targets[0].id
            if name in ("_name", "_inherit"):
                attrs[name] = string_or_list(stmt.value)
            else:
                is_field, column = field_column(stmt.value)
                if is_field:
                    fields[name] = column
        own = attrs.get("_name") if isinstance(attrs.get("_name"), str) else None
        inherit = attrs.get("_inherit")
        parents = [inherit] if isinstance(inherit, str) else list(inherit or [])
        model = own or (parents[0] if parents else None)
        if not model:
            continue
        found.append({
            "model": model,
            "defines": bool(own) and own not in parents,
            "extends": model if (not own or own in parents) else None,
            "transient": any(getattr(b, "attr", getattr(b, "id", None)) == "TransientModel" for b in node.bases),
            "fields": fields,
            "line": node.lineno,
        })
    return found


def migration_ddl(repo, range_, paths):
    hits = []
    for path in sorted(p for p in paths if is_ddl_path(p)):
        for line in git(repo, "diff", "-U0", range_, "--", path).splitlines():
            if line.startswith("+") and not line.startswith("+++") and DDL_RE.search(line):
                hits.append((path.split("/", 1)[0], "migration DDL in %s: %s" % (path, " ".join(line[1:].split()))))
                break  # one line per file says enough
    return hits


def removed_fields(repo, base, head, statuses):
    """Stored fields of non-transient models that the changed files define at `base` and
    no file of the repo defines at `head`."""
    before, after = {}, defaultdict(set)
    for path, status in statuses.items():
        if not path.endswith(".py") or is_test(path) or is_ddl_path(path):
            continue
        if status != "A":
            for cls in model_classes(show(repo, base, path) or ""):
                for name, column in cls["fields"].items():
                    if column and not cls["transient"]:
                        before.setdefault((cls["model"], name), path)
        if status != "D":
            for cls in model_classes(show(repo, head, path) or ""):
                after[cls["model"]].update(cls["fields"])
    gone = {key: where for key, where in before.items() if key[1] not in after[key[0]]}
    if not gone:
        return []
    # still defined on that model by another file of the repo?
    names = sorted({name for _model, name in gone})
    pattern = r"^\s+(%s)\s*=\s*fields\." % "|".join(re.escape(n) for n in names)
    for path in grep_files(repo, head, pattern, "*.py"):
        for cls in model_classes(show(repo, head, path) or ""):
            for name in cls["fields"]:
                gone.pop((cls["model"], name), None)
    defined = {}

    def defined_at(rev, model):
        if (rev, model) not in defined:
            defined[rev, model] = any(
                cls["defines"] and cls["model"] == model
                for path in grep_files(repo, rev, r"_name\s*=\s*['\"]%s['\"]" % re.escape(model), "*.py")
                for cls in model_classes(show(repo, rev, path) or ""))
        return defined[rev, model]

    hits = []
    for (model, name), path in sorted(gone.items()):
        if defined_at(head, model):
            effect = "the update drops its column"
        elif defined_at(base, model):
            continue  # the model itself is gone: Odoo keeps its table and columns
        else:
            effect = "the update drops its column, unless a module outside this repo defines the field too"
        hits.append((path.split("/", 1)[0], "field %s.%s removed (%s): %s" % (model, name, path, effect)))
    return hits


def mixin_extensions(repo, head, modules):
    pattern = r"['\"](%s)['\"]" % "|".join(re.escape(m) for m in sorted(MIXINS))
    hits = []
    for module in sorted(modules):
        for path in sorted(grep_files(repo, head, pattern, "%s/*.py" % module)):
            if is_test(path):
                continue
            for cls in model_classes(show(repo, head, path) or ""):
                if cls["extends"] in MIXINS:
                    hits.append((module, "extends %s (%s:%d): its update re-initializes every model"
                                         " inheriting it" % (cls["extends"], path, cls["line"])))
    return hits


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", required=True, help="addons git repo")
    ap.add_argument("--range", dest="range_", required=True, help="git range, e.g. origin/16.0..HEAD")
    ap.add_argument("--modules", default="", help="the planned -u list, comma-separated")
    args = ap.parse_args()
    if ".." not in args.range_:
        ap.error("--range takes <base>..<head>")

    base, head = range_ends(args.repo, args.range_)
    statuses = {}
    for row in git(args.repo, "diff", "--name-status", "--no-renames", args.range_).splitlines():
        status, _, path = row.partition("\t")
        if path:
            statuses[path] = status[0]
    modules = [m.strip() for m in args.modules.split(",") if m.strip()]
    if not modules:
        modules = sorted({p.split("/", 1)[0] for p in statuses if "/" in p
                          and show(args.repo, head, "%s/__manifest__.py" % p.split("/", 1)[0]) is not None})

    hits = migration_ddl(args.repo, args.range_, statuses)
    hits += removed_fields(args.repo, base, head, statuses)
    hits += mixin_extensions(args.repo, head, modules)
    for module, reason in sorted(set(hits)):
        print("LOCK_RISK %s: %s" % (module, reason))
    print("STEP_2B=%s" % ("yes" if hits else "no"))


if __name__ == "__main__":
    main()
