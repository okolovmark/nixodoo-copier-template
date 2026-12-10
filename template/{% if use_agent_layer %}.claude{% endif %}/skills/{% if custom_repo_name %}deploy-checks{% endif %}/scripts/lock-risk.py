#!/usr/bin/env python3
"""What a module update of a change set would run under an exclusive lock.

A live service holds locks on the tables it reads; a statement that needs an
AccessExclusiveLock waits behind them and ends in a lock timeout or a deadlock,
and the update fails half-way. The deploy runs such an update with the service
stopped (deploy skill, Step 2b). This lists what calls for that:

  DDL             a line a range adds to a migration (migrations/ or upgrades/),
                  a hook (hooks.py, hooks/, the module's __init__.py) that runs
                  DROP TABLE, DROP COLUMN, DROP INDEX, ALTER TABLE, TRUNCATE or
                  LOCK TABLE, or calls a helper that does (openupgrade's
                  rename_fields, rename_columns, ...; odoo.tools.sql's
                  rename_column, set_not_null, convert_column, ...)
  field removed   a stored field a range takes out of a model: at the end of
                  the update Odoo drops its column (ALTER TABLE ... DROP COLUMN).
                  A field another file of the repo still defines on the same
                  model is not listed; one defined outside the repo (an override
                  of a core field taken out) cannot be seen here, and is listed
  init SQL        a model of a listed module whose init() or _auto_init() (or a
                  method of its class they call) runs DDL or a bulk UPDATE,
                  DELETE or INSERT: it runs on every update of the module
  mixin extended  a listed module that extends a widely inherited model itself
                  (mail.thread, base, ...): its update or install re-initializes
                  every table inheriting it while the registry holds only the
                  modules loaded before it, and drops the NOT NULL of each
                  column a later module owns, one ALTER TABLE per column

The listed modules are the -u list (--modules) and the -i list (--install);
without either, the modules the ranges touch. An update also updates every
installed module that depends on an updated one (Odoo's button_upgrade): such a
dependent that extends a widely inherited model is a LOCK_RISK_NOTE, a warning
that does not set STEP_2B, since whether it is installed is the database's to
say. Dependents come from the manifests of the repo and of each --also
directory (an addons directory such as the project's symlink farm).

Usage:
  lock-risk.py --repo <addons repo> --range <base>..<head> [--range ...]
               [--modules a,b] [--install c] [--also <addons dir>]...

Several --range: each is checked, and a module is read at the head of the last
range that touches it (else of the last range). Extra models to treat as widely
inherited: env LOCK_RISK_MIXINS=my.mixin,other.mixin

Output: one "LOCK_RISK <module>: <reason>" line per finding, sorted, then one
"LOCK_RISK_NOTE <module>: <reason>" line per dependent, then "STEP_2B=<yes|no>"
last. A check that could not run prints "LOCK_RISK_ERROR <why>" and
"STEP_2B=unknown". Always exits 0; parse the last line.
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

DDL_RE = re.compile(r"\b(DROP\s+TABLE|DROP\s+COLUMN|DROP\s+INDEX|ALTER\s+TABLE|TRUNCATE|LOCK\s+TABLE)\b", re.I)
# Helpers that run DDL: openupgradelib's, and odoo.tools.sql's.
DDL_HELPER_RE = re.compile(
    r"(?<!def )\b(rename_columns|rename_fields|rename_tables|drop_columns|add_fields|copy_columns"
    r"|lift_constraints|remove_tables_fks|rename_column|rename_table|set_not_null|drop_not_null"
    r"|convert_column|convert_column_translatable|create_column|drop_constraint|add_constraint"
    r"|add_foreign_key|drop_foreign_key|fix_foreign_key|drop_index)\s*\(")
BULK_WRITE_RE = re.compile(r"\b(UPDATE\s+\"?\w+\"?\s+SET|DELETE\s+FROM|INSERT\s+INTO)\b", re.I)
INIT_METHODS = ("init", "_auto_init")
NO_COLUMN = {"One2many", "Many2many"}  # no column of their own on the model's table
IN_ATTACHMENTS = {"Binary", "Image"}  # a column only with attachment=False
# What a new field of these types cannot do without: one that lacks it (and is no stored
# related or computed field) only changes the attributes of a field another module
# defines (an override, or selection_add).
FIRST_ARG = {"Many2one": "comodel_name", "One2many": "comodel_name", "Many2many": "comodel_name",
             "Selection": "selection"}


def git(repo, *args, stdin=None):
    return subprocess.run(["git", "-C", repo] + list(args), check=True, capture_output=True, text=True,
                          input=stdin).stdout


class GitTree:
    """An addons repo at a revision."""

    def __init__(self, repo, rev):
        self.repo, self.rev = repo, rev

    def read(self, path):
        proc = subprocess.run(["git", "-C", self.repo, "show", "%s:%s" % (self.rev, path)],
                              capture_output=True, text=True)
        return proc.stdout if proc.returncode == 0 else None

    def grep(self, pattern, *pathspecs):
        """Paths whose content matches the extended regex `pattern`."""
        proc = subprocess.run(["git", "-C", self.repo, "grep", "-l", "-E", pattern, self.rev, "--"]
                              + list(pathspecs), capture_output=True, text=True)
        return [line.split(":", 1)[1] for line in proc.stdout.splitlines() if ":" in line]

    def module_files(self, module, pattern):
        return self.grep(pattern, "%s/*.py" % module)

    def manifests(self):
        """{module: manifest text} of every addon at the top of the tree."""
        paths = [p for p in git(self.repo, "ls-tree", "-r", "--name-only", self.rev).splitlines()
                 if p.count("/") == 1 and p.endswith("/__manifest__.py")]
        if not paths:
            return {}
        out = subprocess.run(["git", "-C", self.repo, "cat-file", "--batch"], check=True, capture_output=True,
                             input="".join("%s:%s\n" % (self.rev, p) for p in paths).encode()).stdout
        texts, pos = {}, 0
        for path in paths:
            header_end = out.index(b"\n", pos)
            size = int(out[pos:header_end].split()[2])
            texts[path.split("/", 1)[0]] = out[header_end + 1:header_end + 1 + size].decode("utf-8", "replace")
            pos = header_end + 1 + size + 1
        return texts


class DirTree:
    """An addons directory on disk: one module per subdirectory (a symlink farm will do)."""

    def __init__(self, path):
        self.path = path

    def read(self, path):
        try:
            with open(os.path.join(self.path, path), encoding="utf-8", errors="replace") as handle:
                return handle.read()
        except OSError:
            return None

    def module_files(self, module, pattern):
        regex, found = re.compile(pattern), []
        root = os.path.join(self.path, module)
        for folder, _dirs, files in os.walk(root, followlinks=True):
            for name in files:
                if name.endswith(".py"):
                    rel = os.path.relpath(os.path.join(folder, name), self.path)
                    if regex.search(self.read(rel) or ""):
                        found.append(rel)
        return found

    def manifests(self):
        texts = {}
        for module in sorted(os.listdir(self.path)) if os.path.isdir(self.path) else ():
            text = self.read(os.path.join(module, "__manifest__.py"))
            if text is not None:
                texts[module] = text
        return texts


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
    """A migration, an upgrade script or a hook: the files whose added lines run as SQL."""
    parts = path.split("/")
    return (any(part in ("migrations", "upgrades", "hooks") for part in parts[1:-1])
            or parts[-1] == "hooks.py" or (len(parts) == 2 and parts[1] == "__init__.py"))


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

    def constant(name, value):
        return isinstance(kwargs.get(name), ast.Constant) and kwargs[name].value is value

    if call.func.attr in NO_COLUMN or constant("company_dependent", True):
        return True, False
    if call.func.attr in IN_ATTACHMENTS and not constant("attachment", False):
        return True, False
    if "related" in kwargs or "compute" in kwargs:
        return True, constant("store", True)
    if call.func.attr in FIRST_ARG and not call.args and FIRST_ARG[call.func.attr] not in kwargs:
        return True, False
    return True, not constant("store", False)


def init_sql(source, node):
    """What the init() / _auto_init() of class `node` run, followed into the methods of the
    class they call: [(method, line, "DDL" | "bulk writes")]."""
    methods = {m.name: m for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))}
    found = []
    for entry in INIT_METHODS:
        if entry not in methods:
            continue
        seen, todo, text = set(), [entry], ""
        while todo:
            name = todo.pop()
            if name in seen or name not in methods:
                continue
            seen.add(name)
            segment = ast.get_source_segment(source, methods[name]) or ""
            text += segment + "\n"
            todo += re.findall(r"\bself\.(\w+)\s*\(", segment)
        kinds = [kind for kind, hit in (("DDL", DDL_RE.search(text) or DDL_HELPER_RE.search(text)),
                                        ("bulk writes", BULK_WRITE_RE.search(text))) if hit]
        if kinds:
            found.append((entry, methods[entry].lineno, " and ".join(kinds)))
    return found


def model_classes(source):
    """One dict per Odoo model class in `source`: its model, whether it defines that model
    (`_name`) or extends it, whether it is transient, its fields {name: has a column}, its
    line, and its init SQL. [] for a file that does not parse."""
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
        if own:
            model = own
        elif len(parents) == 1:
            model = parents[0]
        else:
            continue  # no model, or (several parents, no _name) one Odoo names after the class
        found.append({
            "model": model,
            "defines": model not in parents,
            "extends": model if model in parents else None,
            "transient": any(getattr(b, "attr", getattr(b, "id", None)) == "TransientModel" for b in node.bases),
            "fields": fields,
            "line": node.lineno,
            "init_sql": init_sql(source, node),
        })
    return found


def ddl_lines(repo, range_, statuses):
    hits = []
    for path in sorted(p for p in statuses if is_ddl_path(p) and p.endswith(".py") and not is_test(p)):
        for line in git(repo, "diff", "-U0", range_, "--", path).splitlines():
            if (line.startswith("+") and not line.startswith("+++")
                    and (DDL_RE.search(line) or DDL_HELPER_RE.search(line))):
                hits.append((path.split("/", 1)[0], "DDL in %s: %s" % (path, " ".join(line[1:].split()))))
                break  # one line per file says enough
    return hits


def removed_fields(repo, base, head, statuses):
    """Stored fields of non-transient models that the changed files define at `base` and
    no file of the repo defines at `head`."""
    old, new = GitTree(repo, base), GitTree(repo, head)
    before, after = {}, defaultdict(set)
    for path, status in statuses.items():
        if not path.endswith(".py") or is_test(path) or is_ddl_path(path):
            continue
        if status != "A":
            for cls in model_classes(old.read(path) or ""):
                for name, column in cls["fields"].items():
                    if column and not cls["transient"]:
                        before.setdefault((cls["model"], name), path)
        if status != "D":
            for cls in model_classes(new.read(path) or ""):
                after[cls["model"]].update(cls["fields"])
    gone = {key: where for key, where in before.items() if key[1] not in after[key[0]]}
    if not gone:
        return []
    # still defined on that model by another file of the repo?
    names = sorted({name for _model, name in gone})
    for path in new.grep(r"^\s+(%s)\s*=\s*fields\." % "|".join(re.escape(n) for n in names), "*.py"):
        for cls in model_classes(new.read(path) or ""):
            for name in cls["fields"]:
                gone.pop((cls["model"], name), None)
    defined = {}

    def defined_at(tree, model):
        if (tree.rev, model) not in defined:
            defined[tree.rev, model] = any(
                cls["defines"] and cls["model"] == model
                for path in tree.grep(r"_name\s*=\s*['\"]%s['\"]" % re.escape(model), "*.py")
                for cls in model_classes(tree.read(path) or ""))
        return defined[tree.rev, model]

    hits = []
    for (model, name), path in sorted(gone.items()):
        if defined_at(new, model):
            effect = "the update drops its column"
        elif defined_at(old, model):
            continue  # the model itself is gone: Odoo keeps its table and columns
        else:
            effect = "the update drops its column, unless a module outside this repo defines the field too"
        hits.append((path.split("/", 1)[0], "field %s.%s removed (%s): %s" % (model, name, path, effect)))
    return hits


def module_findings(tree, module):
    """[(kind, reason)] of a module as `tree` holds it: the widely inherited models it
    extends, and the SQL its models' init() runs."""
    names = "|".join(re.escape(m) for m in sorted(MIXINS))
    found = []
    for path in sorted(tree.module_files(module, r"['\"](%s)['\"]|def (%s)\(" % (names, "|".join(INIT_METHODS)))):
        if is_test(path):
            continue
        for cls in model_classes(tree.read(path) or ""):
            if cls["extends"] in MIXINS:
                found.append(("mixin", "extends %s (%s:%d)" % (cls["extends"], path, cls["line"])))
            for method, line, kinds in cls["init_sql"]:
                found.append(("init", "%s.%s runs %s on every update of the module (%s:%d)" % (
                    cls["model"], method, kinds, path, line)))
    return found


def dependents(manifests, roots, listed):
    """{module that depends on one of `roots`, transitively, installed or not, and is not
    `listed`: the root it was reached from}."""
    children = defaultdict(set)
    for module, text in manifests.items():
        try:
            depends = ast.literal_eval(text).get("depends", [])
        except (ValueError, SyntaxError, AttributeError):
            depends = []
        for dependency in depends:
            children[dependency].add(module)
    reached, todo = {}, [(root, root) for root in sorted(roots)]
    while todo:
        module, root = todo.pop(0)
        for child in sorted(children[module]):
            if child not in reached and child not in listed:
                reached[child] = root
                todo.append((child, root))
    return reached


def check(args):
    lines = []
    ranges = []
    for range_ in args.ranges:
        base, head = range_ends(args.repo, range_)
        statuses = {}
        for row in git(args.repo, "diff", "--name-status", "--no-renames", range_).splitlines():
            status, _, path = row.partition("\t")
            if path:
                statuses[path] = status[0]
        ranges.append((range_, base, head, statuses))
    last_head = ranges[-1][2]
    module_head = {}
    for _range, _base, head, statuses in ranges:
        for path in statuses:
            if "/" in path:
                module_head[path.split("/", 1)[0]] = head
    also = [DirTree(path) for path in args.also]

    def tree_of(module):
        """Where to read `module`: the repo at the head of its range, else an --also dir."""
        repo_tree = GitTree(args.repo, module_head.get(module, last_head))
        if repo_tree.read("%s/__manifest__.py" % module) is not None:
            return repo_tree
        return next((tree for tree in also if tree.read("%s/__manifest__.py" % module) is not None), None)

    update = [m.strip() for m in args.modules.split(",") if m.strip()]
    install = [m.strip() for m in args.install.split(",") if m.strip()]
    if not update and not install:
        update = sorted(m for m, head in module_head.items()
                        if GitTree(args.repo, head).read("%s/__manifest__.py" % m) is not None)

    hits = []
    for range_, base, head, statuses in ranges:
        hits += ddl_lines(args.repo, range_, statuses)
        hits += removed_fields(args.repo, base, head, statuses)
    for module in sorted(set(update) | set(install)):
        tree = tree_of(module)
        for kind, reason in module_findings(tree, module) if tree else ():
            if kind == "mixin":
                reason += ": its %s re-initializes every model inheriting it" % (
                    "update" if module in update else "install")
            hits.append((module, reason))
    for module, reason in sorted(set(hits)):
        lines.append("LOCK_RISK %s: %s" % (module, reason))

    manifests = {}
    for tree in reversed(also):
        manifests.update(tree.manifests())
    manifests.update(GitTree(args.repo, last_head).manifests())
    notes = []
    for module, root in sorted(dependents(manifests, set(update), set(update) | set(install)).items()):
        tree = tree_of(module)
        for kind, reason in module_findings(tree, module) if tree else ():
            if kind == "mixin":
                notes.append((module, "%s, updated as a dependent of %s if installed" % (reason, root)))
    lines += ["LOCK_RISK_NOTE %s: %s" % note for note in sorted(set(notes))]
    lines.append("STEP_2B=%s" % ("yes" if hits else "no"))
    return lines


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", required=True, help="addons git repo")
    ap.add_argument("--range", dest="ranges", action="append", required=True,
                    help="git range <base>..<head>; repeat for several")
    ap.add_argument("--modules", default="", help="the planned -u list, comma-separated")
    ap.add_argument("--install", default="", help="the planned -i list, comma-separated")
    ap.add_argument("--also", action="append", default=[],
                    help="another addons directory whose modules count as dependents")
    args = ap.parse_args()
    for range_ in args.ranges:
        if ".." not in range_:
            ap.error("--range takes <base>..<head>")
    try:
        lines = check(args)
    except subprocess.CalledProcessError as exc:
        why = (exc.stderr.decode() if isinstance(exc.stderr, bytes) else exc.stderr or "").strip().splitlines()
        lines = ["LOCK_RISK_ERROR git %s: %s" % (exc.cmd[3] if len(exc.cmd) > 3 else "", why[0] if why else exc),
                 "STEP_2B=unknown"]
    except Exception as exc:  # noqa: BLE001 -- the deploy reads the last line, whatever failed
        lines = ["LOCK_RISK_ERROR %s: %s" % (type(exc).__name__, exc), "STEP_2B=unknown"]
    for line in lines:
        print(line)


if __name__ == "__main__":
    main()
