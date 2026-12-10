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
    partner_id = fields.Many2one(related="line_ids.partner_id", store=True)
    state = fields.Selection(related="line_ids.state", store=True)
    owner_id = fields.Many2one(compute="_compute_owner", store=True)
    shown_partner_id = fields.Many2one(related="line_ids.partner_id")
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

    def run(self, files, modules="", env=None, install="", also=(), ranges=()):
        """lock-risk.py on base..<a commit of `files` on a branch> (after any `ranges`), the
        working tree on the base."""
        self.git("checkout", "-q", "-B", "pr", self.base)
        head = self.commit(files)
        self.git("checkout", "-q", "16.0")
        return self.lock_risk([*ranges, f"{self.base}..{head}"], modules, env, install, also)

    def lock_risk(self, ranges, modules="", env=None, install="", also=()):
        args = [sys.executable, str(SCRIPT), "--repo", str(self.path)]
        for range_ in ranges:
            args += ["--range", range_]
        if modules:
            args += ["--modules", modules]
        if install:
            args += ["--install", install]
        for path in also:
            args += ["--also", str(path)]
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
        "LOCK_RISK x_ext: DDL in x_ext/hooks.py: cr.execute(\"DROP TABLE x_rel\")",
        "LOCK_RISK x_mod: DDL in x_mod/migrations/16.0.1.1.0/post-migrate.py:"
        " cr.execute(\"alter table x_thing drop column old\")",
        "STEP_2B=yes",
    ], lines)


@within()
def ddl_in_upgrades_hook_dirs_init_and_through_helpers_calls_for_step_2b(repo):
    lines = repo.run({
        "x_mod/upgrades/16.0.1.1.0/pre-migrate.py": 'def migrate(cr, version):\n    cr.execute("DROP INDEX x_idx")\n',
        "x_ext/hooks/post_init_hook.py": 'def post_init_hook(cr, registry):\n    cr.execute("TRUNCATE x_log")\n',
        "x_mail/__init__.py": 'from . import models\n\n\ndef pre_init_hook(cr):\n'
                              '    cr.execute("LOCK TABLE res_partner")\n',
    }, modules="x_mod")
    expect([line.split(":")[0] + ":" + line.split(":")[1] for line in lines[:-1]] == [
        "LOCK_RISK x_ext: DDL in x_ext/hooks/post_init_hook.py",
        "LOCK_RISK x_mail: DDL in x_mail/__init__.py", "LOCK_RISK x_mod: DDL in x_mod/upgrades/16.0.1.1.0/pre-migrate.py",
    ] and lines[-1] == "STEP_2B=yes", [line for line in lines if "extends" not in line])
    helpers = {
        "openupgrade.rename_fields": "    openupgrade.rename_fields(\n        env, [(\"x.thing\", \"x_thing\", \"a\", \"b\")]\n    )\n",
        "openupgrade.rename_columns": '    openupgrade.rename_columns(cr, {"x_thing": [("a", "b")]})\n',
        "sql.rename_column": '    sql.rename_column(cr, "x_thing", "a", "b")\n',
        "set_not_null": '    set_not_null(cr, "x_thing", "code")\n',
        "convert_column": '    tools.sql.convert_column(cr, "x_thing", "code", "varchar")\n',
        "create_column": '    create_column(cr, "x_thing", "code2", "varchar")\n',
        "drop_not_null": '    drop_not_null(cr, "x_thing", "code")\n',
    }
    for label, body in helpers.items():
        lines = repo.run({"x_ext/migrations/16.0.1.1.0/pre-migrate.py": "def migrate(cr, version):\n" + body})
        expect(lines[-1] == "STEP_2B=yes" and lines[0].startswith("LOCK_RISK x_ext: DDL in x_ext/migrations/"),
               (label, lines))
    lines = repo.run({"x_ext/migrations/16.0.1.1.0/post-migrate.py":
                      'def migrate(cr, version):\n    cr.execute("UPDATE x_thing SET code = name")\n'
                      "\n\ndef rename_column(cr):\n    pass\n"})
    expect(lines == ["STEP_2B=no"], ("a row update, and a function named like a helper", lines))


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
    stripped = THING.replace('    shown_partner_id = fields.Many2one(related="line_ids.partner_id")\n', "")
    lines = repo.run({"x_mod/models/thing.py": stripped})
    expect(lines == ["STEP_2B=no"], ("a related field without store", lines))
    stripped = THING
    for line in ('    raw = fields.Binary(attachment=False)\n',
                 '    kept_total = fields.Float(compute="_compute_total", store=True)\n',
                 '    partner_id = fields.Many2one(related="line_ids.partner_id", store=True)\n',
                 '    state = fields.Selection(related="line_ids.state", store=True)\n',
                 '    owner_id = fields.Many2one(compute="_compute_owner", store=True)\n'):
        stripped = stripped.replace(line, "")
    lines = repo.run({"x_mod/models/thing.py": stripped})
    expect([line.split(" removed")[0] for line in lines[:-1]] == [
        "LOCK_RISK x_mod: field x.thing.kept_total", "LOCK_RISK x_mod: field x.thing.owner_id",
        "LOCK_RISK x_mod: field x.thing.partner_id", "LOCK_RISK x_mod: field x.thing.raw",
        "LOCK_RISK x_mod: field x.thing.state"], ("stored related and computed fields have columns", lines))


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
def base_and_a_one_name_list_are_extensions_and_a_longer_list_without_name_is_not(repo):
    lines = repo.run({
        "x_mail/models/mail_thread.py": None,
        "x_mail/models/base.py": HEAD + 'class Base(models.AbstractModel):\n    _inherit = "base"\n',
        "x_mail/models/activity.py": HEAD + 'class A(models.AbstractModel):\n    _inherit = ["mail.activity.mixin"]\n',
        # Odoo names a class with several parents and no _name after the class: a new model
        "x_mail/models/both.py": HEAD + 'class B(models.AbstractModel):\n    _inherit = ["mail.thread",'
                                        ' "mail.activity.mixin"]\n',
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
def init_or_auto_init_that_runs_ddl_or_bulk_writes_calls_for_step_2b(repo):
    msl = HEAD + """class Level(models.Model):
    _name = "x.level"
    _description = "Level"

    def _auto_init(self):
        self._merge_duplicates()
        return super()._auto_init()

    def _merge_duplicates(self):
        self._cr.execute("DELETE FROM x_level WHERE id IN %s", ((1,),))
"""
    index = HEAD + """class Index(models.Model):
    _name = "x.index"
    _description = "Index"

    def init(self):
        self._cr.execute("ALTER TABLE x_index ALTER COLUMN code SET NOT NULL")
"""
    view = HEAD + """class Report(models.Model):
    _name = "x.report"
    _description = "Report"
    _auto = False

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute("CREATE OR REPLACE VIEW x_report AS (SELECT 1 AS id)")
"""
    lines = repo.run({"x_mod/models/level.py": msl, "x_mod/models/index.py": index, "x_mod/models/report.py": view},
                     modules="x_mod")
    expect(lines == [
        "LOCK_RISK x_mod: x.index.init runs DDL on every update of the module (x_mod/models/index.py:8)",
        "LOCK_RISK x_mod: x.level._auto_init runs bulk writes on every update of the module"
        " (x_mod/models/level.py:8)",
        "STEP_2B=yes",
    ], ("a report view's init is no finding", lines))
    lines = repo.run({"x_ext/models/thing.py": EXTRA + "\n"}, modules="x_ext")
    expect(lines == ["STEP_2B=no"], ("the update of another module runs none of it", lines))


@within()
def the_install_list_is_checked_like_the_update_list(repo):
    lines = repo.run({"x_new/__manifest__.py": MANIFEST % "x_new", "x_new/models/thread.py": MAIL_THREAD},
                     modules="x_mod", install="x_new")
    expect(lines == ["LOCK_RISK x_new: extends mail.thread (x_new/models/thread.py:4): its install re-initializes"
                     " every model inheriting it", "STEP_2B=yes"], lines)


@within({"x_dep/__manifest__.py": MANIFEST.replace('["base"]', '["x_mod"]') % "x_dep",
         "x_dep/models/base.py": HEAD + 'class Base(models.AbstractModel):\n    _inherit = "base"\n',
         "x_dep2/__manifest__.py": MANIFEST.replace('["base"]', '["x_dep"]') % "x_dep2",
         "x_dep2/models/thread.py": MAIL_THREAD})
def installed_dependents_that_extend_a_mixin_are_notes_not_step_2b(repo):
    farm = pathlib.Path(tempfile.mkdtemp(prefix="lock-risk-farm-"))
    try:
        (farm / "x_far" / "models").mkdir(parents=True)
        (farm / "x_far" / "__manifest__.py").write_text(MANIFEST.replace('["base"]', '["x_mod", "web"]') % "x_far")
        (farm / "x_far" / "models" / "thread.py").write_text(MAIL_THREAD)
        (farm / "x_mod").mkdir()  # the farm's own copy of a repo module: the repo's wins
        (farm / "x_mod" / "__manifest__.py").write_text(MANIFEST % "x_mod")
        lines = repo.run({"x_mod/models/thing.py": THING + "\n"}, modules="x_mod", also=[farm])
        expect(lines == [
            "LOCK_RISK_NOTE x_dep: extends base (x_dep/models/base.py:4), updated as a dependent of x_mod if installed",
            "LOCK_RISK_NOTE x_dep2: extends mail.thread (x_dep2/models/thread.py:4), updated as a dependent of x_mod"
            " if installed",
            "LOCK_RISK_NOTE x_far: extends mail.thread (x_far/models/thread.py:4), updated as a dependent of x_mod"
            " if installed",
            "STEP_2B=no",
        ], lines)
        lines = repo.run({"x_mod/models/thing.py": THING + "\n"}, modules="x_mod,x_dep")
        expect(lines[0].startswith("LOCK_RISK x_dep: extends base") and lines[-1] == "STEP_2B=yes"
               and not any(line.startswith("LOCK_RISK_NOTE x_dep:") for line in lines),
               ("a listed module is a finding, not a note", lines))
        lines = repo.run({"x_mod/models/thing.py": THING + "\n"}, install="x_ext")
        expect(lines == ["STEP_2B=no"], ("an install updates no dependent", lines))
    finally:
        shutil.rmtree(farm, ignore_errors=True)


@within()
def several_ranges_are_all_checked_and_a_module_is_read_at_its_range_s_head(repo):
    repo.git("checkout", "-q", "-B", "rider", repo.base)
    rider = repo.commit({"x_ext/migrations/16.0.1.1.0/post-migrate.py":
                         'def migrate(cr, version):\n    cr.execute("ALTER TABLE x DROP COLUMN y")\n',
                         "x_ext/models/thread.py": MAIL_THREAD})
    repo.git("checkout", "-q", "16.0")
    lines = repo.run({"x_mod/models/thing.py": THING.replace('    code = fields.Char(required=True)\n', "")},
                     ranges=[f"{repo.base}..{rider}"], modules="x_mod,x_ext")
    expect([line.split(" (")[0].split(":")[0] + ":" + line.split(":")[1].split(" (")[0] for line in lines[:-1]] == [
        "LOCK_RISK x_ext: DDL in x_ext/migrations/16.0.1.1.0/post-migrate.py",
        "LOCK_RISK x_ext: extends mail.thread", "LOCK_RISK x_mod: field x.thing.code removed",
    ] and lines[-1] == "STEP_2B=yes", lines)


@within()
def a_range_git_cannot_read_is_an_error_and_step_2b_unknown(repo):
    lines = repo.lock_risk([f"{repo.base}..no-such-ref"])
    expect(len(lines) == 2 and lines[0].startswith("LOCK_RISK_ERROR git diff: ") and lines[1] == "STEP_2B=unknown",
           lines)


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
