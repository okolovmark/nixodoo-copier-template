#!/usr/bin/env python3
"""Corpus for deploy-checks/scripts/lock-risk.py, the check the deploy's Step 1 runs to
choose between an update with the service up (Step 2) and one with it stopped (Step 2b).

Run from anywhere: python3 tests/test_lock_risk.py (stdlib and git only).

Each case builds a scratch addons repo with real commits and runs the script on a range of
it, the working tree left on the base, as the deploy leaves it.
"""

import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

TESTS = pathlib.Path(__file__).resolve().parent
SCRIPT = (TESTS.parent / "template/{% if use_agent_layer %}.claude{% endif %}/skills"
          / "{% if custom_repo_name %}deploy-checks{% endif %}/scripts/lock-risk.py")
CASES = []

MANIFEST = '{"name": "%s", "version": "16.0.1.0.0", "depends": ["base"]}\n'
HEAD = "from odoo import fields, models\n\n\n"

THING = HEAD + '''class Thing(models.Model):
    _name = "x.thing"
    _description = "Thing"

    name = fields.Char()
    code = fields.Char(required=True)
    total = fields.Float(compute="_compute_total")
    kept_total = fields.Float(compute="_compute_total", store=True)
    line_ids = fields.One2many("x.line", "thing_id")
    tag_ids = fields.Many2many("x.tag")
    file = fields.Binary()
    raw = fields.Binary(attachment=False)
    per_company = fields.Char(company_dependent=True)
'''
PARTNER = HEAD + '''class Partner(models.Model):
    _inherit = "res.partner"

    x_level = fields.Selection([("a", "A")])
    name = fields.Char(required=True)
    type = fields.Selection(selection_add=[("x", "X")], ondelete={"x": "cascade"})
    user_id = fields.Many2one(index=True)
'''
WIZARD = HEAD + '''class Wizard(models.TransientModel):
    _name = "x.wizard"
    _description = "Wizard"

    note = fields.Char()
'''
EXTRA = HEAD + '''class Thing(models.Model):
    _inherit = "x.thing"

    extra = fields.Char()
'''
MAIL_THREAD = HEAD + '''class MailThread(models.AbstractModel):
    _inherit = "mail.thread"

    message_main_attachment_id = fields.Many2one(index="btree_not_null")
'''
OWN_THREAD = HEAD + '''class Note(models.Model):
    _name = "x.note"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _description = "Note"
'''


def case(fn):
    CASES.append(fn)
    return fn


def expect(cond, detail):
    if not cond:
        raise AssertionError(detail)


class Repo:
    def __init__(self, files=None):
        self.path = pathlib.Path(tempfile.mkdtemp(prefix="lock-risk-"))
        self.git("init", "-q", "-b", "16.0")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        self.base = self.commit({
            "README.md": "addons\n",
            "x_mod/__manifest__.py": MANIFEST % "x_mod", "x_mod/models/thing.py": THING,
            "x_mod/models/partner.py": PARTNER, "x_mod/wizard/wizard.py": WIZARD,
            "x_ext/__manifest__.py": MANIFEST % "x_ext", "x_ext/models/thing.py": EXTRA,
            "x_mail/__manifest__.py": MANIFEST % "x_mail", "x_mail/models/mail_thread.py": MAIL_THREAD,
            "x_mail/models/note.py": OWN_THREAD, "x_mail/readme/DESCRIPTION.rst": "Mail\n",
            **(files or {}),
        })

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

    def run(self, files, modules="", env=None):
        """lock-risk.py on base..<a commit of `files` on a branch>, the working tree on the base."""
        self.git("checkout", "-q", "-B", "pr", self.base)
        head = self.commit(files)
        self.git("checkout", "-q", "16.0")
        args = [sys.executable, str(SCRIPT), "--repo", str(self.path), "--range", f"{self.base}..{head}"]
        if modules:
            args += ["--modules", modules]
        proc = subprocess.run(args, capture_output=True, text=True, env={**os.environ, **(env or {})})
        expect(proc.returncode == 0, proc.stderr)
        return proc.stdout.splitlines()

    def cleanup(self):
        shutil.rmtree(self.path, ignore_errors=True)


def within(repo_files=None):
    """Run fn(repo) on a fresh repo, cleaned up after."""
    def deco(fn):
        def wrapped():
            repo = Repo(repo_files)
            try:
                fn(repo)
            finally:
                repo.cleanup()
        wrapped.__name__ = fn.__name__
        return case(wrapped)
    return deco


@within()
def a_plain_change_needs_no_stopped_service(repo):
    lines = repo.run({"x_mod/models/thing.py": THING.replace("name = fields.Char()", "name = fields.Char(index=True)")})
    expect(lines == ["STEP_2B=no"], lines)


@within()
def a_migration_or_hook_that_adds_ddl_calls_for_step_2b(repo):
    lines = repo.run({
        "x_mod/migrations/16.0.1.1.0/post-migrate.py":
            'def migrate(cr, version):\n    cr.execute("SELECT 1")\n    cr.execute("alter table x_thing drop column old")\n',
        "x_ext/hooks.py": 'def post_init_hook(cr, registry):\n    cr.execute("DROP TABLE x_rel")\n',
        "x_ext/migrations/16.0.1.1.0/pre-migrate.py": 'def migrate(cr, version):\n    cr.execute("UPDATE x SET a = 1")\n',
    })
    expect(lines == [
        "LOCK_RISK x_ext: migration DDL in x_ext/hooks.py: cr.execute(\"DROP TABLE x_rel\")",
        "LOCK_RISK x_mod: migration DDL in x_mod/migrations/16.0.1.1.0/post-migrate.py:"
        " cr.execute(\"alter table x_thing drop column old\")",
        "STEP_2B=yes",
    ], lines)


@within({"x_mod/migrations/16.0.1.0.0/post-migrate.py": 'def migrate(cr, v):\n    cr.execute("DROP TABLE y")\n'})
def ddl_the_range_removes_is_no_finding(repo):
    lines = repo.run({"x_mod/migrations/16.0.1.0.0/post-migrate.py": None})
    expect(lines == ["STEP_2B=no"], lines)


@within()
def a_stored_field_taken_out_of_a_model_is_a_dropped_column(repo):
    lines = repo.run({"x_mod/models/thing.py": THING.replace('    code = fields.Char(required=True)\n', "")})
    expect(lines == ["LOCK_RISK x_mod: field x.thing.code removed (x_mod/models/thing.py): the update drops"
                     " its column", "STEP_2B=yes"], lines)


@within()
def fields_without_a_column_of_their_own_are_no_finding(repo):
    stripped = THING
    for line in ('    total = fields.Float(compute="_compute_total")\n',
                 '    line_ids = fields.One2many("x.line", "thing_id")\n', '    tag_ids = fields.Many2many("x.tag")\n',
                 '    file = fields.Binary()\n', '    per_company = fields.Char(company_dependent=True)\n'):
        stripped = stripped.replace(line, "")
    partner = PARTNER.replace('    type = fields.Selection(selection_add=[("x", "X")], ondelete={"x": "cascade"})\n',
                              "").replace("    user_id = fields.Many2one(index=True)\n", "")
    lines = repo.run({"x_mod/models/thing.py": stripped, "x_mod/models/partner.py": partner,
                      "x_mod/wizard/wizard.py": WIZARD.replace("    note = fields.Char()\n", "")})
    expect(lines == ["STEP_2B=no"], ("computed, x2many, attachment, company-dependent, transient, an override"
                                     " of a relation or a selection", lines))
    lines = repo.run({"x_mod/models/thing.py": THING.replace('    raw = fields.Binary(attachment=False)\n', "").replace(
        '    kept_total = fields.Float(compute="_compute_total", store=True)\n', "")})
    expect([line.split(" removed")[0] for line in lines[:-1]] == [
        "LOCK_RISK x_mod: field x.thing.kept_total", "LOCK_RISK x_mod: field x.thing.raw"], lines)


@within()
def a_field_still_defined_on_its_model_elsewhere_is_no_finding(repo):
    # moved to another file of the range, and one the range leaves alone already defines it
    lines = repo.run({"x_mod/models/thing.py": THING.replace('    code = fields.Char(required=True)\n', ""),
                      "x_mod/models/thing_code.py": HEAD + 'class T(models.Model):\n    _inherit = "x.thing"\n\n'
                                                           '    code = fields.Char()\n'})
    expect(lines == ["STEP_2B=no"], ("moved", lines))
    repo2 = Repo({"x_other/__manifest__.py": MANIFEST % "x_other",
                  "x_other/models/thing.py": EXTRA})
    try:
        lines = repo2.run({"x_ext/models/thing.py": EXTRA.replace('    extra = fields.Char()\n', "")})
        expect(lines == ["STEP_2B=no"], ("x_other still defines x.thing.extra", lines))
    finally:
        repo2.cleanup()


@within()
def an_override_of_an_outside_model_is_listed_with_its_caveat(repo):
    lines = repo.run({"x_mod/models/partner.py": PARTNER.replace("    name = fields.Char(required=True)\n", "")})
    expect(lines == ["LOCK_RISK x_mod: field res.partner.name removed (x_mod/models/partner.py): the update drops"
                     " its column, unless a module outside this repo defines the field too", "STEP_2B=yes"], lines)


@within()
def a_model_removed_whole_keeps_its_table(repo):
    lines = repo.run({"x_mod/wizard/wizard.py": None, "x_mod/models/thing.py": None, "x_ext/models/thing.py": None})
    expect(lines == ["STEP_2B=no"], lines)


@within()
def a_module_extending_mail_thread_calls_for_step_2b_whatever_its_diff(repo):
    lines = repo.run({"x_mail/readme/DESCRIPTION.rst": "Mail, reworded\n"})
    expect(lines == ["LOCK_RISK x_mail: extends mail.thread (x_mail/models/mail_thread.py:4): its update"
                     " re-initializes every model inheriting it", "STEP_2B=yes"], ("touched by the range", lines))
    lines = repo.run({"x_mod/models/thing.py": THING + "\n"}, modules="x_mod,x_ext")
    expect(lines == ["STEP_2B=no"], ("not in the -u list", lines))
    lines = repo.run({"x_mod/models/thing.py": THING + "\n"}, modules="x_mod,x_mail")
    expect(lines[-1] == "STEP_2B=yes" and lines[0].startswith("LOCK_RISK x_mail: extends mail.thread"),
           ("in the -u list though the range leaves it alone", lines))


@within()
def a_new_model_that_inherits_a_mixin_is_no_extension_of_it(repo):
    lines = repo.run({"x_mail/models/mail_thread.py": None})
    expect(lines == ["STEP_2B=no"], lines)


@within()
def base_and_a_list_led_by_a_mixin_are_extensions_and_the_list_extends(repo):
    lines = repo.run({
        "x_mail/models/mail_thread.py": None,
        "x_mail/models/base.py": HEAD + 'class Base(models.AbstractModel):\n    _inherit = "base"\n',
        "x_mail/models/activity.py": HEAD + 'class A(models.AbstractModel):\n    _inherit = ["mail.activity.mixin",'
                                            ' "mail.thread"]\n',
        "x_mail/models/house.py": HEAD + 'class H(models.AbstractModel):\n    _inherit = "house.mixin"\n',
        "x_mail/tests/test_x.py": HEAD + 'class T(models.AbstractModel):\n    _inherit = "mail.thread"\n',
    })
    # house.mixin is no widely inherited model by default, and a test's model is no update's
    found = [line.split(" (")[0] for line in lines]
    expect(found == ["LOCK_RISK x_mail: extends base", "LOCK_RISK x_mail: extends mail.activity.mixin",
                     "STEP_2B=yes"], lines)
    lines = repo.run({"x_mail/models/mail_thread.py": None,
                      "x_mail/models/house.py": HEAD + 'class H(models.AbstractModel):\n    _inherit = "house.mixin"\n'},
                     env={"LOCK_RISK_MIXINS": "house.mixin"})
    expect([line.split(" (")[0] for line in lines] == ["LOCK_RISK x_mail: extends house.mixin", "STEP_2B=yes"], lines)


@within()
def a_three_dot_range_reads_from_the_merge_base(repo):
    repo.git("checkout", "-q", "-B", "pr", repo.base)
    head = repo.commit({"x_mod/models/thing.py": THING.replace('    code = fields.Char(required=True)\n', "")})
    repo.git("checkout", "-q", "16.0")
    repo.commit({"x_ext/models/thing.py": EXTRA + "\n"})
    proc = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo.path), "--range", f"16.0...{head}"],
                          capture_output=True, text=True)
    expect(proc.stdout.splitlines()[-1] == "STEP_2B=yes" and "x.thing.code" in proc.stdout, proc.stdout + proc.stderr)
    proc = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo.path), "--range", head],
                          capture_output=True, text=True)
    expect(proc.returncode == 2 and "base>..<head" in proc.stderr, ("a single revision is refused", proc.stderr))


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
