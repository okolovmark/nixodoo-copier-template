#!/usr/bin/env python3
"""Corpus for deploy-checks/scripts/ui-edits-check.py, the read-only check the deploy runs
before a module update: which records the update reloads that a person changed in the UI,
and which it creates again because their xml id is gone.

Run from anywhere: python3 tests/test_ui_edits_check.py (needs psycopg2 and lxml;
CI: uv run --no-project --with psycopg2-binary --with lxml).

The script is written for `odoo shell` stdin. It runs here in the deploy-checks test
harness's stand-in for the shell, its cursor a real one on a throwaway PostgreSQL cluster
holding the tables the script reads: modules and their dependencies, ir_model_data, the
records, users. What it imports from Odoo is stubbed in sys.modules over a scratch addons
folder of data files (get_manifest, file_path, get_view_arch_from_file), and the registry
is a dict of model stubs whose view stub reads an arch the way Odoo's _compute_arch does,
falling back to the stored one. Skips when initdb is not on PATH.
"""

import ast
import copy
import pathlib
import shutil
import sys
import tempfile
import types

TESTS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
from test_dev_fixup import Cluster  # noqa: E402

HARNESS = (TESTS.parent / "template/.claude/skills"
           / "deploy-checks/tests")
sys.path.insert(0, str(HARNESS))
from harness import SCRIPTS, Shell  # noqa: E402

SCRIPT = SCRIPTS / "ui-edits-check.py"
CASES = []

# base <- web <- lonely; base <- stock <- mrp <- mrp_account; purchase + stock <- purchase_stock
# <- custom (two levels below stock); sale depends on stock but is not installed; rootless
# depends on nothing.
MODULES = [
    (1, "base", "installed", []), (2, "web", "installed", ["base"]),
    (3, "stock", "installed", ["base"]), (4, "purchase", "installed", ["base"]),
    (5, "purchase_stock", "installed", ["purchase", "stock"]), (6, "mrp", "installed", ["stock"]),
    (7, "mrp_account", "installed", ["mrp"]), (8, "custom", "installed", ["purchase_stock"]),
    (9, "sale", "uninstalled", ["stock"]), (10, "lonely", "installed", ["web"]),
    (11, "rootless", "installed", []),
]
INSTALLED = sorted(name for _id, name, state, _deps in MODULES if state == "installed")
STOCK_SET = ["custom", "mrp", "mrp_account", "purchase_stock", "stock"]

PERSON, OTHER = 7, 8
# (model, module, name, res_id, noupdate, write_uid, write_date); write_uid None = a deleted user
RECORDS = [
    ("ir.ui.view", "stock", "view_move_tree", 11, False, PERSON, "2026-06-18 05:12:33.123"),
    ("ir.ui.view", "stock", "view_move_form", 12, False, 1, "2026-06-18 05:12:33"),        # the loader's
    ("ir.ui.view", "stock", "view_picking_form", 13, True, PERSON, "2026-06-18 05:12:33"),  # noupdate
    ("ir.ui.view", "stock", "view_location_form", 14, None, PERSON, "2026-01-29 09:00:00"),  # NULL = false
    ("ir.ui.view", "stock", "view_saved_as_is", 15, False, OTHER, "2026-03-01 00:00:00"),   # arch as file
    ("ir.ui.view", "stock", "view_not_in_file", 16, False, OTHER, "2026-03-02 00:00:00"),   # file lacks it
    ("ir.ui.view", "stock", "view_file_gone", 17, False, OTHER, "2026-03-02 00:00:00"),     # no such file
    ("ir.ui.view", "stock", "view_broken_file", 18, False, OTHER, "2026-03-02 00:00:00"),   # file breaks
    ("ir.ui.view", "purchase_stock", "stock_move_purchase", 21, False, PERSON, "2026-06-18 10:00:00"),
    ("ir.ui.view", "custom", "custom_view", 22, False, OTHER, "2026-07-01 00:00:00"),
    ("ir.ui.view", "purchase", "purchase_order_line_form2", 23, False, PERSON, "2026-03-12 00:00:00"),
    ("ir.ui.view", "sale", "sale_view", 24, False, PERSON, "2026-03-12 00:00:00"),
    ("ir.ui.view", "web", "web_view", 25, False, PERSON, "2026-02-02 00:00:00"),
    ("ir.ui.view", "lonely", "lonely_view", 26, False, 1, "2026-02-02 00:00:00"),
    ("ir.actions.act_window", "stock", "stock_move_line_action", 31, False, None, "2025-10-31 08:00:00"),
    ("ir.actions.act_window", "mrp", "noupdate_in_file", 32, False, PERSON, "2026-01-01 00:00:00"),
    # _inherits parents, named <child xml id>_<model>: of a record loaded noupdate, of one not
    ("ir.actions.act_window", "mrp", "noupdate_cron_ir_actions_act_window", 33, False, PERSON, "2026-01-01 00:00:00"),
    ("ir.actions.act_window", "mrp", "other_ir_actions_act_window", 34, False, PERSON, "2026-01-01 00:00:00"),
    # named like the parent of a noupdate record, but loaded by a file of its own: updatable
    ("ir.actions.act_window", "mrp", "noupdate_in_file_ir_actions_act_window", 39, False, PERSON, "2026-01-01 1:00"),
    # stock loads it as updatable, custom under noupdate: the update rewrites it
    ("ir.actions.act_window", "stock", "action_pooled", 35, False, PERSON, "2026-01-01 00:00:00"),
    # purchase's, loaded over by custom: updatable, under noupdate
    ("ir.actions.act_window", "purchase", "purchase_rfq", 36, False, PERSON, "2026-01-01 00:00:00"),
    ("ir.actions.act_window", "purchase", "purchase_form_action", 37, False, PERSON, "2026-01-01 00:00:00"),
    ("ir.actions.act_window", "purchase", "csv_loaded", 38, False, PERSON, "2026-01-01 00:00:00"),  # custom's CSV
    ("ir.ui.menu", "stock", "menu_moved", 91, False, PERSON, "2026-01-01 00:00:00"),  # <menuitem> in noupdate
    ("ir.module.category", "stock", "module_category_x", 101, False, PERSON, "2026-01-01 00:00:00"),
    ("res.lang", "base", "lang_en", 41, False, PERSON, "2026-03-30 00:00:00"),
    ("ir.model", "stock", "model_stock_move", 51, False, PERSON, "2026-01-01 00:00:00"),       # registry's
    ("ir.cron.trigger", "stock", "no_write_uid", 61, False, PERSON, "2026-01-01 00:00:00"),    # no write_uid
    ("old.model", "stock", "leftover", 71, False, PERSON, "2026-01-01 00:00:00"),              # not in registry
    ("ir.attachment", "stock", "asset_styles", 81, False, OTHER, "2026-07-14 00:00:00"),  # generated
    ("ir.attachment", "stock", "static_image", 82, False, OTHER, "2026-07-14 00:00:00"),  # generated
    ("ir.attachment", "stock", "user_file", 83, False, OTHER, "2026-07-14 00:00:00"),
    # a record with a second xml id (SECOND_XMLIDS): stock loads it updatable, custom's alias
    # only under noupdate -- the alias row comes last, the order the old check was judged by
    ("ir.actions.act_window", "stock", "action_two_ids", 40, False, PERSON, "2026-01-01 00:00:00"),
    # both of its xml ids loaded only under noupdate: the update skips it
    ("ir.actions.act_window", "mrp", "twice_noupdate", 42, False, PERSON, "2026-01-01 00:00:00"),
    # the crons of the _inherits parents above
    ("ir.cron", "mrp", "noupdate_cron", 43, True, 1, "2026-01-01 00:00:00"),
    ("ir.cron", "mrp", "other", 44, False, 1, "2026-01-01 00:00:00"),
    # a noupdate record whose nested line lost its xml id
    ("mrp.bom", "mrp", "bom_kept", 45, True, 1, "2026-01-01 00:00:00"),
]
# More xml ids of records above: (model, module, name, res_id, noupdate)
SECOND_XMLIDS = [
    ("ir.actions.act_window", "custom", "action_two_ids_alias", 40, False),
    ("ir.actions.act_window", "custom", "twice_noupdate_alias", 42, False),
]
TABLES = {"ir.ui.view": "ir_ui_view", "ir.actions.act_window": "ir_act_window", "res.lang": "res_lang",
          "ir.model": "ir_model", "ir.cron.trigger": "ir_cron_trigger", "ir.attachment": "ir_attachment",
          "ir.ui.menu": "ir_ui_menu", "ir.module.category": "ir_module_category"}
URLS = {81: "web/static/asset_styles_company_report.scss", 82: "/stock/static/img/placeholder.png",
        83: "/web/content/83"}

FILE_ARCH = '<tree string="Moves" create="1"><field name="date"/><field name="reference"/></tree>'
EDITED_ARCH = FILE_ARCH.replace('create="1"', 'create="0"')
VIEWS_FILE = "stock/views/stock_views.xml"
# view id: (arch_fs, stored arch)
VIEWS = {
    11: (VIEWS_FILE, EDITED_ARCH), 14: (VIEWS_FILE, EDITED_ARCH),
    # stored as the loader serialized it; the file has its own layout, a comment, attributes reordered
    15: (VIEWS_FILE, FILE_ARCH.replace('<field name="date"/>', '<field name="date"></field>')),
    16: (VIEWS_FILE, FILE_ARCH), 17: ("stock/views/gone.xml", FILE_ARCH),
    18: ("stock/views/broken.xml", FILE_ARCH), 21: (False, FILE_ARCH), 22: (False, FILE_ARCH),
    23: (False, FILE_ARCH), 24: (False, FILE_ARCH), 25: (False, FILE_ARCH), 26: (False, FILE_ARCH),
}
FILES = {
    VIEWS_FILE: """<odoo>
      <record id="view_move_tree" model="ir.ui.view"><field name="arch" type="xml">
        %(arch)s</field></record>
      <record id="view_location_form" model="ir.ui.view"><field name="arch" type="xml">
        %(arch)s</field></record>
      <record id="view_saved_as_is" model="ir.ui.view"><field name="arch" type="xml">
        <tree create="1"
              string="Moves">
          <!-- dates first -->
          <field name="date"/>
          <field name="reference"/>
        </tree>
      </field></record>
      <record id="action_pooled" model="ir.actions.act_window"/>
      <record id="action_two_ids" model="ir.actions.act_window"/>
      <record id="action_gone" model="ir.actions.act_window"/>
      <data noupdate="1"><menuitem id="menu_moved" name="Moved"/>
        <record id="action_unforced_gone" model="ir.actions.act_window" forcecreate="False"/></data>
    </odoo>""" % {"arch": FILE_ARCH},
    "stock/views/broken.xml": "<odoo><record id=",
    "mrp/data/mrp_data.xml": """<odoo>
      <data noupdate="1">
        <record id="noupdate_in_file" model="ir.actions.act_window"/>
        <record id="noupdate_cron" model="ir.cron"/>
        <record id="twice_noupdate" model="ir.actions.act_window"/>
        <record id="bom_line_gone" model="mrp.bom.line"/>
        <record id="bom_line_gone_unforced" model="mrp.bom.line" forcecreate="False"/>
        <record id="bom_kept" model="mrp.bom"><field name="bom_line_ids">
          <record id="bom_kept_line" model="mrp.bom.line"/></field></record>
        <record id="bom_gone" model="mrp.bom"><field name="bom_line_ids">
          <record id="bom_gone_line" model="mrp.bom.line"/></field></record>
      </data>
      <record id="other" model="ir.cron"/>
      <record id="noupdate_in_file_ir_actions_act_window" model="ir.actions.act_window"/>
      <record id="routing_gone" model="mrp.routing.workcenter"/>
      <record id="field_gone" model="ir.model.fields"/>
    </odoo>""",
    "custom/data/actions.csv": "id,name\npurchase.csv_loaded,Loaded from a CSV\n",
    "custom/security/ir.model.access.csv": ("id,name,model_id:id\naccess_gone,access_gone,model_x\n"
                                            "purchase.access_purchase_gone,access_purchase_gone,model_x\n"),
    "custom/data/overrides.xml": """<odoo>
      <record id="purchase.purchase_rfq" model="ir.actions.act_window"/>
      <record id="purchase.purchase_gone" model="ir.actions.act_window"/>
      <template id="purchase.report_gone"/>
      <record id="stock.action_unforced_gone" model="ir.actions.act_window"/>
      <menuitem id="purchase.menu_gone" name="Gone"/>
      <data noupdate="1">
        <record id="stock.action_pooled" model="ir.actions.act_window"/>
        <record id="purchase.purchase_form_action" model="ir.actions.act_window"/>
        <record id="action_two_ids_alias" model="ir.actions.act_window"/>
        <record id="twice_noupdate_alias" model="ir.actions.act_window"/>
        <record id="stock.action_gone" model="ir.actions.act_window"/>
        <record id="purchase.purchase_unforced_gone" model="ir.actions.act_window" forcecreate="off"/>
      </data>
    </odoo>""",
    # a row read, then one over the csv module's field size limit
    "half_read/data/res.partner.csv": "id,name\nrow_read,Read\nrow_huge,%s\n" % ("x" * 200000),
}
MANIFESTS = {
    "stock": {"data": ["views/stock_views.xml"]},
    "mrp": {"data": ["data/mrp_data.xml"]},
    "mrp_account": {"data": ["data/missing.xml"]},  # listed in the manifest, not on disk
    "custom": {"data": ["security/ir.model.access.csv", "data/overrides.xml", "data/actions.csv",
                        "static/readme.txt"]},  # not a data file: not read
    "half_read": {"data": ["data/res.partner.csv"]},  # not installed: read only when named
}
# DATA_RECREATE and DATA_MISSING xml ids of a stock update, sorted
RECREATED = ["custom.access_gone", "mrp.bom_gone", "mrp.bom_gone_line", "mrp.bom_line_gone", "mrp.routing_gone",
             "purchase.access_purchase_gone", "purchase.menu_gone", "stock.action_gone"]
MISSING = ["purchase.purchase_gone", "purchase.report_gone", "stock.action_unforced_gone"]


def case(fn):
    CASES.append(fn)
    return fn


# --- the Odoo the script imports, over a scratch addons folder ---------------------------

def install_odoo_stubs(addons):
    from lxml import etree

    def file_path(path, *_args, **_kwargs):
        full = addons / path
        if not full.is_file():
            raise FileNotFoundError(path)
        return str(full)

    def get_manifest(module, mod_path=None):
        return MANIFESTS.get(module, {})

    def get_view_arch_from_file(filepath, xmlid):  # Odoo's, for <record> nodes: a None text raises
        name = xmlid.split(".", 1)[1]
        for node in etree.parse(filepath).xpath("//record[@id=$a or @id=$b]", a=xmlid, b=name):
            field = node.find("field[@name='arch']")
            if field is not None:
                return field.text + "".join(etree.tostring(c, encoding="unicode") for c in field)
        return None

    names = ("odoo", "odoo.tools", "odoo.tools.misc", "odoo.modules", "odoo.modules.module", "odoo.addons",
             "odoo.addons.base", "odoo.addons.base.models", "odoo.addons.base.models.ir_ui_view")
    stubs = {name: types.ModuleType(name) for name in names}
    stubs["odoo.tools.misc"].file_path = file_path
    stubs["odoo.modules.module"].get_manifest = get_manifest
    stubs["odoo.addons.base.models.ir_ui_view"].get_view_arch_from_file = get_view_arch_from_file
    sys.modules.update(stubs)


class Model:
    def __init__(self, table, log_access=True):
        self._table, self._auto, self._log_access = table, True, log_access


class View:
    """A view record: its arch read from its file the way Odoo's _compute_arch reads it,
    the stored arch when the file or the record in it is not found."""

    def __init__(self, view_id, xml_id):
        self.id, self.xml_id, self.key = view_id, xml_id, False
        self.arch_fs, self.arch_db = VIEWS[view_id]
        self.from_file = False

    def with_context(self, read_arch_from_file=False, **_context):
        view = copy.copy(self)
        view.from_file = read_arch_from_file
        return view

    @property
    def arch(self):
        if self.from_file and self.arch_fs:
            from odoo.addons.base.models.ir_ui_view import get_view_arch_from_file
            from odoo.tools.misc import file_path

            try:
                found = get_view_arch_from_file(file_path(self.arch_fs), self.xml_id)
            except FileNotFoundError:
                found = None
            if found:
                return found
        return self.arch_db


class Views(Model):
    def __init__(self):
        super().__init__("ir_ui_view")
        self.browsed = []

    def with_context(self, **_context):
        return self

    def browse(self, ids):
        self.browsed.append(sorted(ids))
        xml_ids = {res_id: "%s.%s" % (module, name) for model, module, name, res_id, *_ in RECORDS
                   if model == "ir.ui.view"}
        return [View(view_id, xml_ids[view_id]) for view_id in ids]


def registry():
    models = {model: Model(table) for model, table in TABLES.items()}
    models["ir.cron.trigger"] = Model("ir_cron_trigger", log_access=False)
    models["ir.ui.view"] = Views()
    return models


# --- the database ---------------------------------------------------------------------------

def fixture_sql():
    sql = [
        "CREATE TABLE ir_module_module (id int PRIMARY KEY, name varchar, state varchar)",
        "CREATE TABLE ir_module_module_dependency (id serial PRIMARY KEY, module_id int, name varchar)",
        "CREATE TABLE ir_model_data (id serial PRIMARY KEY, module varchar, name varchar,"
        " model varchar, res_id int, noupdate bool)",
        "CREATE UNIQUE INDEX ir_model_data_module_name_uniq_index ON ir_model_data (module, name)",
        "CREATE TABLE res_partner (id int PRIMARY KEY, name varchar)",
        "CREATE TABLE res_users (id int PRIMARY KEY, login varchar, partner_id int)",
        f"INSERT INTO res_partner VALUES (1, 'OdooBot'), ({PERSON}, E'Pat\\n  Doe'), ({OTHER}, 'Sam Roe')",
        f"INSERT INTO res_users VALUES (1, '__system__', 1), ({PERSON}, 'pat', {PERSON}), ({OTHER}, 'sam', {OTHER})",
    ]
    for table in sorted(set(TABLES.values())):
        sql.append(f"CREATE TABLE {table} (id int PRIMARY KEY, write_uid int, write_date timestamp, url varchar)")
    for module_id, name, state, deps in MODULES:
        sql.append(f"INSERT INTO ir_module_module VALUES ({module_id}, '{name}', '{state}')")
        sql += [f"INSERT INTO ir_module_module_dependency (module_id, name) VALUES ({module_id}, '{dep}')"
                for dep in deps]
    for model, module, name, res_id, noupdate, write_uid, write_date in RECORDS:
        flag = "NULL" if noupdate is None else str(noupdate).lower()
        sql.append("INSERT INTO ir_model_data (module, name, model, res_id, noupdate)"
                   f" VALUES ('{module}', '{name}', '{model}', {res_id}, {flag})")
        if model in TABLES:
            uid = "NULL" if write_uid is None else write_uid
            url = f"'{URLS[res_id]}'" if res_id in URLS else "NULL"
            sql.append(f"INSERT INTO {TABLES[model]} VALUES ({res_id}, {uid}, '{write_date}', {url})")
    for model, module, name, res_id, noupdate in SECOND_XMLIDS:
        sql.append("INSERT INTO ir_model_data (module, name, model, res_id, noupdate)"
                   f" VALUES ('{module}', '{name}', '{model}', {res_id}, {str(noupdate).lower()})")
    return ";\n".join(sql) + ";"


class PgCursor:
    """What the script asks of `env.cr`, on a psycopg2 connection; `log` keeps each
    statement and rollback in order, `executed` each statement with its parameters."""

    def __init__(self, conn):
        self.conn, self.cur, self.log, self.executed = conn, conn.cursor(), [], []

    def execute(self, query, params=()):
        self.log.append(query)
        self.executed.append((query, params))
        self.cur.execute(query, params or None)

    def fetchall(self):
        return self.cur.fetchall()

    def rollback(self):
        self.log.append("ROLLBACK")
        self.conn.rollback()


def shell(modules):
    """The script's definitions, loaded with UI_EDITS_MODULES=`modules`, its cursor on the
    fixture database."""
    import psycopg2

    sh = Shell(models=registry(), environ={"UI_EDITS_MODULES": modules}).load(SCRIPT)
    sh.cr = sh.env.cr = PgCursor(psycopg2.connect(host=str(CLUSTER.pgdata), dbname="odoo"))
    return sh


def listed(sh):
    return [line.split()[2] for line in sh.lines if line.startswith("UI_EDIT ")]


def recreated(sh):
    return [line for line in sh.lines if line.startswith("DATA_RECREATE ")]


def missing(sh):
    return [line for line in sh.lines if line.startswith("DATA_MISSING ")]


def run(modules):
    sh = shell(modules)
    sh.call("report_ui_edits", sh.scope["MODULES"])
    return sh


# --- cases -------------------------------------------------------------------------------------

@case
def an_update_of_a_module_reloads_its_installed_dependents_transitively():
    sh = shell("stock")
    assert sh.call("update_set", ["stock"]) == STOCK_SET, sh.call("update_set", ["stock"])
    assert sh.call("update_set", ["purchase", "web"]) == ["custom", "lonely", "purchase", "purchase_stock", "web"]
    assert sh.call("update_set", ["purchase", "stock"]) == sorted(STOCK_SET + ["purchase"]), "each module once"
    assert sh.call("update_set", ["sale"]) == [], "a module not installed is not updated"


@case
def all_and_base_reload_every_installed_module():
    sh = shell("all")
    assert sh.call("update_set", ["all"]) == INSTALLED
    assert sh.call("update_set", ["base"]) == INSTALLED, "rootless depends on nothing, base reaches it"
    assert sh.call("update_set", ["stock", "base"]) == INSTALLED


@case
def a_hand_edited_record_is_listed_with_who_and_when():
    sh = run("stock")
    assert listed(sh) == [
        "custom.custom_view", "mrp.noupdate_in_file_ir_actions_act_window", "mrp.other_ir_actions_act_window",
        "purchase.csv_loaded", "purchase.purchase_rfq",
        "purchase_stock.stock_move_purchase", "stock.action_pooled", "stock.action_two_ids", "stock.menu_moved",
        "stock.module_category_x", "stock.stock_move_line_action", "stock.user_file", "stock.view_broken_file",
        "stock.view_file_gone", "stock.view_location_form", "stock.view_move_tree", "stock.view_not_in_file",
    ], listed(sh)
    assert "UI_EDIT ir.ui.view stock.view_move_tree on 2026-06-18 05:12:33 by Pat Doe (uid 7)" in sh.lines, sh.lines
    assert ("UI_EDIT ir.actions.act_window stock.stock_move_line_action on 2025-10-31 08:00:00"
            " by a deleted user (uid None)") in sh.lines
    for unreadable in ("mrp_account/data/missing.xml", "ir.ui.view stock.view_file_gone",
                       "ir.ui.view stock.view_broken_file"):
        assert "UI_UNREADABLE " + unreadable in sh.lines, unreadable
    assert sh.lines[-1] == ("UI_EDITS_DONE modules=5 listed=17 unchanged_views=1 noupdate_in_file=3"
                            " unreadable=3 recreated=8 missing=3"), sh.lines


@case
def the_loader_s_own_writes_noupdate_rows_and_modules_outside_the_update_are_left_out():
    found = listed(run("stock"))
    for xmlid in ("stock.view_move_form", "stock.view_picking_form", "purchase.purchase_order_line_form2",
                  "sale.sale_view", "web.web_view", "base.lang_en"):
        assert xmlid not in found, xmlid


@case
def registry_models_models_without_write_uid_and_leftover_xmlids_are_skipped():
    found = listed(run("stock"))
    for xmlid in ("stock.model_stock_move", "stock.no_write_uid", "stock.leftover"):
        assert xmlid not in found, xmlid
    assert "stock.module_category_x" in found, "categories load from data files"


@case
def a_view_is_left_out_only_when_its_file_holds_the_same_arch():
    sh = run("stock")
    found = listed(sh)
    assert "stock.view_saved_as_is" not in found, "same arch, other layout"
    for xmlid in ("stock.view_move_tree", "stock.view_not_in_file", "stock.view_file_gone",
                  "stock.view_broken_file", "purchase_stock.stock_move_purchase"):
        assert xmlid in found, xmlid  # the file differs, lacks the record, is gone, breaks, is none
    assert sh.env["ir.ui.view"].browsed == [[11, 14, 15, 16, 17, 18, 21, 22]], sh.env["ir.ui.view"].browsed


@case
def what_the_update_set_s_files_load_only_under_noupdate_is_left_out():
    found = listed(run("stock"))
    assert "mrp.noupdate_in_file" not in found
    assert "mrp.noupdate_cron_ir_actions_act_window" not in found, "the parent of a noupdate record"
    assert "mrp.other_ir_actions_act_window" in found, "the parent of an updatable record"
    assert "mrp.noupdate_in_file_ir_actions_act_window" in found, "a file loads it under its own id"
    assert "stock.action_pooled" in found, "one file of the set loads it updatable"
    assert "stock.menu_moved" in found, "a <menuitem> is reloaded whatever its file says"


@case
def a_record_is_skipped_only_when_the_update_skips_every_xml_id_it_has():
    sh = run("stock")
    found = listed(sh)
    assert "stock.action_two_ids" in found, "stock's file loads it updatable; custom's alias only noupdate"
    assert "custom.action_two_ids_alias" not in found, "one line per record, named by an id the update reaches"
    assert "mrp.twice_noupdate" not in found and "custom.twice_noupdate_alias" not in found, found
    assert "noupdate_in_file=3" in sh.lines[-1], sh.lines[-1]
    by_id = sh.call("xmlids", ["stock", "custom", "mrp"], [])["ir.actions.act_window"]
    assert by_id[40] == ["custom.action_two_ids_alias", "stock.action_two_ids"], by_id[40]


@case
def unreadable_views_are_named_by_xml_id_and_every_list_is_sorted():
    sh = run("stock")
    unreadable = [line for line in sh.lines if line.startswith("UI_UNREADABLE ")]
    assert unreadable == ["UI_UNREADABLE ir.ui.view stock.view_broken_file",
                          "UI_UNREADABLE ir.ui.view stock.view_file_gone",
                          "UI_UNREADABLE mrp_account/data/missing.xml"], unreadable
    edits = [line for line in sh.lines if line.startswith("UI_EDIT ")]
    assert edits == sorted(edits, key=lambda line: line.split()[2]) and edits, edits
    assert [line.split()[2] for line in recreated(sh)] == RECREATED, recreated(sh)
    assert [line.split()[2] for line in missing(sh)] == MISSING, missing(sh)
    assert sh.lines == edits + recreated(sh) + missing(sh) + unreadable + sh.lines[-1:], sh.lines


@case
def a_record_another_module_s_file_loads_over_is_checked_with_that_module():
    found = listed(run("stock"))
    assert "purchase.purchase_rfq" in found, "custom loads it as updatable and is in the set"
    assert "purchase.csv_loaded" in found, "a CSV row loads as updatable"
    assert "purchase.purchase_form_action" not in found, "custom loads it under noupdate"
    assert "purchase.purchase_rfq" not in listed(run("web")), "custom is not in a web update"


@case
def an_asset_the_update_regenerates_from_a_static_url_is_left_out():
    found = listed(run("stock"))
    assert "stock.asset_styles" not in found and "stock.static_image" not in found, found
    assert "stock.user_file" in found


@case
def a_noupdate_record_whose_xml_id_is_gone_is_listed_with_its_model_and_file():
    lines = recreated(run("stock"))
    assert "DATA_RECREATE mrp.bom.line mrp.bom_line_gone from mrp/data/mrp_data.xml" in lines, lines


@case
def a_noupdate_record_with_forcecreate_false_is_not_listed():
    found = [line.split()[2] for line in recreated(run("stock"))]
    assert "mrp.bom_line_gone" in found and "mrp.bom_line_gone_unforced" not in found, found


@case
def an_updatable_record_and_a_csv_row_whose_xml_id_is_gone_are_listed():
    lines = recreated(run("stock"))
    assert "DATA_RECREATE mrp.routing.workcenter mrp.routing_gone from mrp/data/mrp_data.xml" in lines, lines
    assert "DATA_RECREATE ir.model.access custom.access_gone from custom/security/ir.model.access.csv" in lines


@case
def another_module_s_xml_id_a_record_or_template_loads_is_missing_and_names_that_file():
    sh = run("stock")
    assert missing(sh)[:2] == [
        "DATA_MISSING ir.actions.act_window purchase.purchase_gone from custom/data/overrides.xml",
        "DATA_MISSING ir.ui.view purchase.report_gone from custom/data/overrides.xml",
    ], missing(sh)
    assert "purchase.purchase_gone" not in [line.split()[2] for line in recreated(sh)], recreated(sh)
    web = run("web")
    assert recreated(web) == [] and missing(web) == [], "custom is not in a web update"


@case
def another_module_s_xml_id_a_csv_row_or_menuitem_loads_is_created_again():
    lines = recreated(run("stock"))
    assert ("DATA_RECREATE ir.model.access purchase.access_purchase_gone"
            " from custom/security/ir.model.access.csv") in lines, lines
    assert "DATA_RECREATE ir.ui.menu purchase.menu_gone from custom/data/overrides.xml" in lines, lines


@case
def another_module_s_xml_id_is_missing_when_its_own_module_s_file_does_not_create_it():
    sh = run("stock")
    assert ("DATA_MISSING ir.actions.act_window stock.action_unforced_gone"
            " from custom/data/overrides.xml") in missing(sh), "stock loads it noupdate, forcecreate off"
    assert ("DATA_RECREATE ir.actions.act_window stock.action_gone"
            " from stock/views/stock_views.xml") in recreated(sh), "stock's own file creates it first"


@case
def another_module_s_xml_id_under_noupdate_with_forcecreate_off_is_not_listed():
    sh = run("stock")
    assert not [line for line in sh.lines if " purchase.purchase_unforced_gone " in line], sh.lines


@case
def an_xml_id_several_files_load_is_one_line_named_by_its_own_module_s_file():
    lines = [line for line in recreated(run("stock")) if " stock.action_gone " in line]
    assert lines == ["DATA_RECREATE ir.actions.act_window stock.action_gone from stock/views/stock_views.xml"], lines


@case
def a_record_nested_in_a_noupdate_one_is_listed_only_when_its_parent_is_created_again():
    found = [line.split()[2] for line in recreated(run("stock"))]
    assert "mrp.bom_kept_line" not in found, "the update finds bom_kept and skips what it holds"
    assert "mrp.bom_gone" in found and "mrp.bom_gone_line" in found, found


@case
def only_gone_xml_ids_are_listed_registry_models_aside_and_counted():
    sh = run("stock")
    assert [line.split()[2] for line in recreated(sh)] == RECREATED, recreated(sh)  # mrp.field_gone not among them
    assert sh.lines[-1].endswith(" unreadable=3 recreated=8 missing=3"), sh.lines[-1]


@case
def the_xml_id_lookup_finds_each_row_through_the_module_name_index():
    sh = shell("stock")
    assert sh.call("existing", ["mrp.bom_kept", "mrp.bom_gone", "stock.view_move_tree"]) \
        == {"mrp.bom_kept", "stock.view_move_tree"}
    query, params = sh.cr.executed[-1]
    assert len([q for q, _p in sh.cr.executed if "ir_model_data" in q]) == 1, "one query"
    cur = sh.cr.cur
    cur.execute("SET LOCAL enable_seqscan = off; SET LOCAL enable_hashjoin = off; SET LOCAL enable_mergejoin = off")
    cur.execute("EXPLAIN " + query, params)
    plan = "\n".join(row[0] for row in cur.fetchall())
    sh.cr.rollback()
    assert "ir_model_data_module_name_uniq_index" in plan and "Index Cond" in plan, plan


@case
def a_data_file_the_check_cannot_read_adds_no_load_to_check():
    sh = shell("half_read")
    creates = []
    assert sh.call("update_loads", ["half_read"], creates) == {} and creates == [], creates
    assert sh.scope["UNREADABLE"] == ["half_read/data/res.partner.csv"], sh.scope["UNREADABLE"]


@case
def without_hand_edits_the_check_reports_none_and_reads_no_view():
    sh = run("lonely")
    assert sh.lines == ["UI_EDITS_DONE modules=1 listed=0 unchanged_views=0 noupdate_in_file=0 unreadable=0"
                        " recreated=0 missing=0"], sh.lines
    assert sh.env["ir.ui.view"].browsed == [], "lonely's view was written by the loader"


@case
def all_lists_every_installed_module_s_edits():
    found = listed(run("all"))
    for xmlid in ("base.lang_en", "web.web_view", "purchase.purchase_order_line_form2", "stock.view_move_tree"):
        assert xmlid in found, xmlid
    assert "sale.sale_view" not in found


@case
def an_empty_module_list_is_an_error_without_a_done_line():
    sh = run("")
    assert len(sh.lines) == 1 and sh.lines[0].startswith("UI_EDITS_ERROR"), sh.lines


@case
def the_check_reads_in_a_transaction_that_refuses_writes_from_its_first_query():
    import psycopg2

    sh = run("stock")
    assert sh.cr.log[:2] == ["ROLLBACK", "SET TRANSACTION READ ONLY"], sh.cr.log[:3]
    try:
        sh.cr.execute("UPDATE ir_ui_view SET write_uid = 1")
    except psycopg2.errors.ReadOnlySqlTransaction:
        return
    raise AssertionError("an UPDATE went through after the check")


@case
def a_data_file_s_noupdate_scope_follows_convert_py():
    loads = Shell().load(SCRIPT).scope["file_loads"]
    xml = b"""<odoo>
      <record id="a" model="m"><field name="arch" type="xml"><div id="wrap"/></field></record>
      <data noupdate="1">
        <record id="b" model="m"><field name="x"><record id="b_sub" model="m"/></field></record>
        <!-- a comment -->
        <template id="other.c"/>
        <menuitem id="menu"><menuitem id="submenu"/></menuitem>
        <report id="rep"/>
        <data noupdate="0"><record id="d" model="m"/></data>
        <data><asset id="e"/></data>
      </data>
      <data noupdate=" True "><record id="f" model="m"/></data>
    </odoo>"""
    assert loads("mod", "x.xml", xml) == {
        "mod.a": {"update"}, "mod.b": {"noupdate"}, "mod.b_sub": {"noupdate"}, "other.c": {"noupdate"},
        "mod.menu": {"update"}, "mod.submenu": {"update"}, "mod.rep": {"update"}, "mod.d": {"update"},
        "mod.e": {"noupdate"}, "mod.f": {"noupdate"},
    }, loads("mod", "x.xml", xml)
    assert loads("mod", "x.xml", b'<openerp noupdate="1"><data><record id="g" model="m"/></data></openerp>') \
        == {"mod.g": {"noupdate"}}
    csv = b'"id","name","model_id:id","perm_read"\naccess_x,x,model_x,1\nother.access_y,y,model_y,1\n'
    assert loads("mod", "security/ir.model.access.csv", csv) == {"mod.access_x": {"update"},
                                                                  "other.access_y": {"update"}}


@case
def a_data_file_s_loads_that_create_a_missing_record_follow_convert_py():
    loads = Shell().load(SCRIPT).scope["file_loads"]
    xml = b"""<odoo>
      <record id="a" model="m" forcecreate="False"/>
      <record id="p" model="m"><field name="line_ids"><record id="p_line" model="m.line"/></field></record>
      <data noupdate="1">
        <record id="b" model="m"/>
        <record id="c" model="m" forcecreate=" false "/>
        <record id="other.d" model="m" forcecreate="0"/>
        <record id="e" model="m" forcecreate="True"/>
        <record id="g" model="m" forcecreate="no"/>
        <record id="h" model="m" forcecreate=" Off "/>
        <record id="n" model="m"><field name="line_ids">
          <record id="n_line" model="m.line"><field name="sub_ids"><record id="n_sub" model="m.sub"/></field></record>
          <record id="n_unforced" model="m.line" forcecreate="False"/>
        </field></record>
        <template id="t"/>
        <template id="t_unforced" forcecreate="False"/>
        <asset id="s" forcecreate="False"/>
        <menuitem id="menu"><menuitem id="submenu"/></menuitem>
        <report id="rep"/>
        <act_window id="act"/>
      </data>
    </odoo>"""
    creates = []
    assert loads("mod", "data/x.xml", xml, creates) == loads("mod", "data/x.xml", xml), "same loads either way"
    src = "mod/data/x.xml"
    assert creates == [
        ("mod.a", "m", src, None, True), ("mod.p", "m", src, None, True), ("mod.p_line", "m.line", src, None, True),
        ("mod.b", "m", src, None, True), ("mod.e", "m", src, None, True), ("mod.g", "m", src, None, True),
        ("mod.n", "m", src, None, True),
        ("mod.n_line", "m.line", src, "mod.n", True), ("mod.n_sub", "m.sub", src, "mod.n_line", True),
        ("mod.t", "ir.ui.view", src, None, True), ("mod.s", "ir.asset", src, None, True),
        ("mod.menu", "ir.ui.menu", src, None, False), ("mod.submenu", "ir.ui.menu", src, None, False),
        ("mod.rep", "ir.actions.report", src, None, False), ("mod.act", "ir.actions.act_window", src, None, False),
    ], creates
    creates = []
    loads("mod", "data/res.partner-extra.csv", b'"id","name"\nrow_a,a\nother.row_b,b\n', creates)
    assert creates == [("mod.row_a", "res.partner", "mod/data/res.partner-extra.csv", None, False),
                       ("other.row_b", "res.partner", "mod/data/res.partner-extra.csv", None, False)], creates


@case
def canonical_archs_differ_only_by_content():
    canon = Shell().load(SCRIPT).scope["canonical"]
    assert canon(VIEWS[15][1]) == canon(
        '<tree create="1"\n string="Moves"><!-- c --><field name="date"/>\n <field name="reference"/></tree>')
    assert canon(FILE_ARCH) != canon(EDITED_ARCH)
    assert canon("<tree><field name='a'/>x</tree>") != canon("<tree><field name='a'/>y</tree>")
    assert canon("not < xml") == "not < xml"


@case
def the_whole_script_runs_as_odoo_shell_reads_it():
    sh = shell("stock")
    sh._exec("<stdin>", ast.parse(SCRIPT.read_text()).body)
    assert sh.lines[-1] == run("stock").lines[-1], sh.lines[-1]


if __name__ == "__main__":
    if not shutil.which("initdb"):
        print("skipped: initdb not on PATH")
        sys.exit(0)
    failed = 0
    with tempfile.TemporaryDirectory() as addons, Cluster() as CLUSTER:
        for path, text in FILES.items():
            (pathlib.Path(addons) / path).parent.mkdir(parents=True, exist_ok=True)
            (pathlib.Path(addons) / path).write_text(text)
        install_odoo_stubs(pathlib.Path(addons))
        CLUSTER.database("odoo", fixture_sql())
        for fn in CASES:
            try:
                fn()
                print(f"  ok   {fn.__name__}")
            except AssertionError as exc:
                failed += 1
                print(f"  FAIL {fn.__name__}: {exc}")
    print("PASS" if not failed else f"{failed} FAILED")
    sys.exit(1 if failed else 0)
