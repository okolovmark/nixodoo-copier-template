#!/usr/bin/env python3
"""Corpus for deploy-checks/scripts/blast-radius.py, the classifier the deploy's Step 1
runs on the range a deploy lands.

Run from anywhere: python3 tests/test_blast_radius.py (stdlib and git only).

Each case builds a scratch addons repo with real commits and runs the script on a range of
it, the way the deploy does: the repo's working tree stays on the base branch, never on the
commit being deployed, so whatever the script reads it reads from the range.
"""

import pathlib
import shutil
import subprocess
import sys
import tempfile

TESTS = pathlib.Path(__file__).resolve().parent
SCRIPT = (TESTS.parent / "template/{% if use_agent_layer %}.claude{% endif %}/skills"
          / "{% if custom_repo_name %}deploy-checks{% endif %}/scripts/blast-radius.py")
CASES = []

MANIFEST = '{"name": "%s", "version": "16.0.1.0.0", "depends": ["base"]}\n'


def case(fn):
    CASES.append(fn)
    return fn


def expect(cond, detail):
    if not cond:
        raise AssertionError(detail)


class Repo:
    """A scratch addons repo: `commit(files)` writes (None deletes) and commits, returns the sha."""

    def __init__(self):
        self.path = pathlib.Path(tempfile.mkdtemp(prefix="blast-radius-"))
        self.git("init", "-q", "-b", "16.0")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        self.base = self.commit({"README.md": "addons\n", "old_mod/__manifest__.py": MANIFEST % "old_mod",
                                 "old_mod/models/thing.py": "x = 1\n", "kept/__manifest__.py": MANIFEST % "kept",
                                 "kept/models/thing.py": "x = 1\n"})

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.path), *args], check=True, capture_output=True,
                              text=True).stdout.strip()

    def commit(self, files):
        for name, text in files.items():
            target = self.path / name
            if text is None:
                target.unlink()
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "change")
        return self.git("rev-parse", "HEAD")

    def branch_commit(self, files):
        """A commit on a branch off the base; the working tree goes back to the base."""
        self.git("checkout", "-q", "-b", "pr", self.base)
        sha = self.commit(files)
        self.git("checkout", "-q", "16.0")
        return sha

    def run(self, range_):
        proc = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(self.path), "--range", range_],
                              capture_output=True, text=True)
        expect(proc.returncode == 0, proc.stderr)
        return proc.stdout.splitlines()

    def cleanup(self):
        shutil.rmtree(self.path, ignore_errors=True)


def modules(lines):
    return {line.split()[1].rstrip(":"): line for line in lines if line.startswith("MODULE ")}


@case
def a_module_the_range_adds_is_listed_though_the_working_tree_lacks_it():
    repo = Repo()
    try:
        head = repo.branch_commit({"new_mod/__manifest__.py": MANIFEST % "new_mod",
                                   "new_mod/models/__init__.py": "from . import thing\n",
                                   "new_mod/models/thing.py": "y = 2\n", "kept/models/thing.py": "x = 2\n"})
        expect(not (repo.path / "new_mod").exists(), "the working tree is on the base")
        found = modules(repo.run(f"{repo.base}..{head}"))
        expect(set(found) == {"new_mod", "kept"}, found)
        expect("new module (install with -i)" in found["new_mod"], found["new_mod"])
        expect("new module" not in found["kept"], found["kept"])
        expect(set(modules(repo.run(f"{repo.base}...{head}"))) == {"new_mod", "kept"}, "three-dot range")
    finally:
        repo.cleanup()


@case
def a_module_the_range_removes_is_listed_and_a_dir_without_a_manifest_is_not():
    repo = Repo()
    try:
        head = repo.commit({"old_mod/__manifest__.py": None, "old_mod/models/thing.py": None,
                            "tools/helper.py": "z = 3\n", "README.md": "addons, changed\n"})
        lines = repo.run(f"{repo.base}..{head}")
        expect(set(modules(lines)) == {"old_mod"}, lines)
        expect(lines[-1] == "BLAST_RADIUS=medium", lines)
    finally:
        repo.cleanup()


@case
def the_merge_commit_range_of_a_merged_pr_lists_its_new_module():
    repo = Repo()
    try:
        repo.branch_commit({"new_mod/__manifest__.py": MANIFEST % "new_mod", "new_mod/views/v.xml": "<odoo/>\n"})
        repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request #1", "pr")
        found = modules(repo.run("HEAD^1..HEAD"))
        expect(set(found) == {"new_mod"} and "new module" in found["new_mod"], found)
    finally:
        repo.cleanup()


SQL_READS = '''
def lock(self):
    self.env.cr.execute("SELECT id FROM %s WHERE id = %%s FOR UPDATE" % self._table, (self.id,))
    self.env.cr.execute("SELECT id FROM t WHERE id = %s FOR NO KEY UPDATE NOWAIT", (1,))
    self.env.cr.execute("SELECT set_config('statement_timeout', %s, true)", ("5",))
    self._cr.execute("SELECT 1 FROM t WHERE state = 'update' AND kind = 'delete'")
    self.env.cr.execute(
        """
        WITH RECURSIVE chain AS (
            SELECT id FROM t WHERE parent_id = %s
        )
        SELECT id FROM chain
        """,
        (self.id,),
    )
    cr.execute(QUERY_HELD_ELSEWHERE, {"ids": ids})
    cr.execute("EXPLAIN UPDATE t SET a = 1")
    cr.execute("EXPLAIN (VERBOSE) SELECT 1")
    cr.execute("SELECT 1; SELECT 2 FOR UPDATE")
'''


@case
def a_select_with_or_without_a_row_lock_is_no_raw_sql_write():
    repo = Repo()
    try:
        head = repo.commit({"kept/models/thing.py": "x = 1\n" + SQL_READS})
        lines = repo.run(f"{repo.base}..{head}")
        expect(lines == ["MODULE kept: medium -- server-side code", "BLAST_RADIUS=medium"], lines)
    finally:
        repo.cleanup()


@case
def a_write_statement_is_a_raw_sql_write_on_one_line_or_several():
    writes = {
        "one line": '    cr.execute("DELETE FROM %s" % TABLE)\n',
        "lower case, _cr": '    self._cr.execute("update t set state = %s", ("done",))\n',
        "sql.SQL over lines": ('    cr.execute(\n        sql.SQL(\n            "UPDATE {table} SET x = 1"\n'
                               '            " WHERE id = %s"\n        ).format(table=t),\n        (1,),\n    )\n'),
        "data-modifying WITH": '    cr.execute("WITH gone AS (DELETE FROM t RETURNING id) SELECT count(*) FROM gone")\n',
        "an f-string": '    cr.execute(f"TRUNCATE {table}")\n',
        "EXPLAIN ANALYZE runs it": '    cr.execute("EXPLAIN ANALYZE UPDATE t SET a = 1")\n',
        "EXPLAIN (ANALYZE, BUFFERS) runs it": '    cr.execute("EXPLAIN (ANALYZE, BUFFERS) DELETE FROM t")\n',
        "SELECT INTO creates a table": '    cr.execute("SELECT id INTO TEMP kept FROM t")\n',
        "a write after a read": '    cr.execute("SELECT 1 FROM t; UPDATE t SET a = 1")\n',
        "a statement built on the call": '    cr.execute(build("ALTER TABLE x ADD y int"))\n',
    }
    for label, body in writes.items():
        repo = Repo()
        try:
            head = repo.commit({"kept/models/thing.py": "x = 1\ndef f(cr):\n" + body})
            lines = repo.run(f"{repo.base}..{head}")
            expect(lines == ["MODULE kept: high -- raw SQL write; server-side code", "BLAST_RADIUS=high"],
                   (label, lines))
        finally:
            repo.cleanup()


@case
def the_path_only_mode_reads_the_list_it_is_given():
    proc = subprocess.run([sys.executable, str(SCRIPT), "--files-from", "-"], capture_output=True, text=True,
                          input="kept/views/v.xml\nkept/migrations/16.0.1.1.0/post-migrate.py\nREADME.md\n")
    expect(proc.stdout.splitlines() == ["MODULE kept: high -- migration script (path-only scan)",
                                        "BLAST_RADIUS=high"], proc.stdout)


if __name__ == "__main__":
    if not shutil.which("git"):
        print("skipped: git not on PATH")
        sys.exit(0)
    failed = 0
    for fn in CASES:
        try:
            fn()
            print(f"  ok   {fn.__name__}")
        except AssertionError as exc:
            failed += 1
            print(f"  FAIL {fn.__name__}: {exc}")
    print("PASS" if not failed else f"{failed} FAILED")
    sys.exit(1 if failed else 0)
