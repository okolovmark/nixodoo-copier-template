# UI edits a module update would overwrite, and the data-file records it would
# create again -- READ-ONLY. Pipe into odoo shell BEFORE the update runs:
#
#   UI_EDITS_MODULES=<the -u list, comma-separated, or all> \
#     python odoo-bin shell -c <conf> -d <db> --no-http < ui-edits-check.py
#
# An update reloads every record its modules load from data files without
# noupdate, and so drops whatever a person changed on such a record in the UI
# (a view's arch, an action's context, a stage's sequence, a language's date
# format). This lists those records while the edits are still there:
#
#   modules  every installed module for `all`, or when the list names `base`;
#            otherwise the named modules and every installed module depending
#            on them, transitively -- Odoo updates those too
#   records  the ir_model_data rows without noupdate that those modules own, or
#            that their data files load under another module's xml id; listed
#            when the record was last written by a user other than the
#            superuser (the loader writes as the superuser, so an update leaves
#            nothing behind it)
#   skipped  views whose stored arch equals the arch in their file (saved
#            without a change); records the update set's data files load only
#            under noupdate="1" although their row says otherwise, and the
#            _inherits parents of those (the loader skips them too) -- a record
#            with several xml ids only when the loader skips every one; assets
#            whose url is a module's static file (the update regenerates them
#            from the code or the database); models the registry keeps itself
#            (ir.model*, modules); models without write_uid
#
# It also lists the records those data files load whose xml id has no
# ir_model_data row, as when a person deleted the record (the row goes with it).
# The update creates each again, noupdate or not, unless every file loads it
# under noupdate as a <record> or <template> with forcecreate="False" (convert.py
# reads every value but 0, false and off as on); where a record made by hand
# holds the same unique key, the update fails part-way. A record nested in a
# noupdate one counts only when that one is created again too. Another module's
# xml id loaded by a <record>, <template> or <asset> stops the update instead
# ("Cannot update missing record") when no file of its own module in the set
# creates it. A record a file gained in code that was pulled without its update
# shows here too, as one the update creates for the first time.
#
# Not seen: what the incoming code adds or moves out of noupdate (the data
# files, manifests and dependencies are read as deployed, before the pull); an
# edit a later superuser write covered (another module's load, a script, a
# cron: only the last writer is kept); what <function> calls and .sql files
# write; the _inherits parent of a record another module's file loads over; an
# ir_model_data row whose record was deleted under it (by SQL or a database
# cascade).
#
# Contract: one line per record, sorted by xml id (a record with several names
# the first, in sort order, that the update does not skip) --
#   UI_EDIT <model> <xml id> on <write_date> by <user name> (uid <n>)
# a deleted user as "by a deleted user (uid None)"; one line per xml id the
# update creates again, sorted, named by the first file that loads it, its own
# module's first, the model of a CSV row from the file name --
#   DATA_RECREATE <model> <xml id> from <module/file>
# one line per xml id whose load stops the update, sorted, named by the first
# file of another module that loads it in a <record>, <template> or <asset> --
#   DATA_MISSING <model> <xml id> from <module/file>
# one line per data file or view the check could not read, sorted (a view and a
# module's own records stay listed as UI edits; an unreadable file's loads are
# checked neither over another module's xml id nor for a gone xml id), a view
# named by its xml id as UI_EDIT names it --
#   UI_UNREADABLE <module/file | ir.ui.view <xml id>>
# then always, last, on one line --
#   UI_EDITS_DONE modules=<n> listed=<n> unchanged_views=<n> noupdate_in_file=<n>
#     unreadable=<n> recreated=<n> missing=<n>
# No DONE line means the check did not finish: treat it as a stop, not a pass.
import os

SUPERUSER = 1  # odoo.SUPERUSER_ID: the uid the loader writes as
TRUE = ("1", "true", "t", "y", "yes", "on")  # odoo.tools.str2bool's true values
OFF = ("0", "false", "off")  # convert.py's str2bool: every other forcecreate value is on
DATA_ROOTS = ("odoo", "openerp", "data")
# Skipped under a file's noupdate="1" in an update (convert.py's _tag_record); the
# other loading tags reload their record unless its row is noupdate.
SKIPPABLE_TAGS = ("record", "template", "asset")
RELOADED_TAGS = ("menuitem", "report", "act_window")
# The model of the record convert.py turns each loading tag other than <record> into.
TAG_MODELS = {"template": "ir.ui.view", "asset": "ir.asset", "menuitem": "ir.ui.menu",
              "report": "ir.actions.report", "act_window": "ir.actions.act_window"}
# Kept by the registry from the code itself, not loaded from data files.
REGISTRY_MODELS = (
    "ir.model", "ir.model.fields", "ir.model.fields.selection", "ir.model.constraint",
    "ir.model.relation", "ir.module.module",
)
# Rows whose stored value the update regenerates from the code or the database (the
# company report styles): a person who triggered the regeneration edited nothing there.
GENERATED = {"ir.attachment": r"COALESCE(url, '') ~ '^/?\w+/static/'"}
MODULES = [m.strip() for m in os.environ.get("UI_EDITS_MODULES", "").split(",") if m.strip()]
UNREADABLE = []  # data files and views that could not be read


def sql(query, params=()):
    env.cr.execute(query, params)  # noqa: F821 -- `env` is the odoo shell global
    return env.cr.fetchall()  # noqa: F821


def update_set(names):
    """The installed modules an update of `names` reloads, as Odoo's button_upgrade
    computes them: all of them for `all` or `base`, else `names` and their installed
    dependents, transitively."""
    installed = "state IN ('installed', 'to upgrade')"
    if "all" in names or "base" in names:
        return sorted(r[0] for r in sql("SELECT name FROM ir_module_module WHERE " + installed))
    return sorted(r[0] for r in sql(
        """
        WITH RECURSIVE todo(name) AS (
            SELECT name FROM ir_module_module WHERE name = ANY(%s) AND {0}
            UNION
            SELECT m.name FROM ir_module_module_dependency d
            JOIN todo ON todo.name = d.name
            JOIN ir_module_module m ON m.id = d.module_id
            WHERE m.{0}
        )
        SELECT name FROM todo
        """.format(installed),
        (list(names),),
    ))


def file_loads(module, name, content, creates=None):
    """{xml id: {"update", "noupdate"}}: how a data file of `module` loads each record. A
    <record>, <template> or <asset>, and the records nested in it, takes the noupdate of
    its parent root or <data>, inherited from further out when that one sets none, as
    convert.py scopes it; a <menuitem>, <report> or <act_window> and a CSV row load as
    "update" whatever the file says.

    `creates`, a list, gets (xml id, model, module/file, parent xml id, by record) for
    each load that creates its record when the xml id is gone: every one but a <record>
    or <template> under noupdate with forcecreate off. Parent is the record holding a
    record nested under noupdate, None for the others: convert.py skips what a noupdate
    record holds when it finds that record. By record is whether convert.py loads it in
    _tag_record (a <record>, <template> or <asset>, and the records nested in one), which
    refuses to create another module's xml id."""
    loads = {}
    source = "%s/%s" % (module, name)
    creates = [] if creates is None else creates

    def qualified(xmlid):
        return xmlid if "." in xmlid else "%s.%s" % (module, xmlid)

    def add(xmlid, scope):
        loads.setdefault(qualified(xmlid), set()).add(scope)

    def collect(xmlid, model, parent=None, by_record=False):
        creates.append((qualified(xmlid), model, source, parent and qualified(parent), by_record))

    def forced(node, noupdate):
        flag = (node.get("forcecreate") or "").strip().lower()
        # convert.py passes forcecreate on from a <template>, not from an <asset>
        return node.tag == "asset" or not (noupdate and flag in OFF)

    if name.endswith(".csv"):
        import csv
        import io

        model = os.path.splitext(os.path.basename(name))[0].split("-")[0]  # convert_csv_import's
        rows = csv.reader(io.StringIO(content.decode("utf-8")))
        header = next(rows, [])
        if "id" in header:
            column = header.index("id")
            for row in rows:
                if len(row) > column and row[column].strip():
                    add(row[column].strip(), "update")
                    collect(row[column].strip(), model)
        return loads

    from lxml import etree

    def walk(parent, noupdate):
        flag = (parent.get("noupdate") or "").strip().lower()
        if flag:
            noupdate = flag in TRUE
        for node in parent:
            if not isinstance(node.tag, str):
                continue
            if node.tag in DATA_ROOTS:
                walk(node, noupdate)
            elif node.tag in SKIPPABLE_TAGS and node.get("id"):
                scope = "noupdate" if noupdate else "update"
                add(node.get("id"), scope)
                if forced(node, noupdate):
                    collect(node.get("id"), TAG_MODELS.get(node.tag, node.get("model")), by_record=True)
                for nested in node.iterfind(".//record[@id]"):
                    add(nested.get("id"), scope)
                    if node.tag == "record" and forced(nested, noupdate):
                        holder = next(a for a in nested.iterancestors("record") if a.get("id"))
                        collect(nested.get("id"), nested.get("model"), holder.get("id") if noupdate else None,
                                by_record=True)
            elif node.tag in RELOADED_TAGS:
                for loaded in node.iter(node.tag):  # menus nest
                    if loaded.get("id"):
                        add(loaded.get("id"), "update")
                        collect(loaded.get("id"), TAG_MODELS[node.tag])

    walk(etree.fromstring(content), False)
    return loads


def update_loads(modules, creates=None):
    """file_loads() over the data files of `modules` as deployed, merged per xml id, their
    `creates` added to `creates` in reading order. A file that cannot be read goes to
    UNREADABLE and adds nothing: its module's own records stay listed as UI edits."""
    from odoo.modules.module import get_manifest
    from odoo.tools.misc import file_path

    loads = {}
    for module in modules:
        for name in get_manifest(module).get("data", ()):  # the files an update loads
            if not name.endswith((".xml", ".csv")):
                continue
            file_creates = []
            try:
                with open(file_path("%s/%s" % (module, name)), "rb") as data_file:
                    found = file_loads(module, name, data_file.read(), file_creates)
            except Exception:
                UNREADABLE.append("%s/%s" % (module, name))
                continue
            for xmlid, scopes in found.items():
                loads.setdefault(xmlid, set()).update(scopes)
            if creates is not None:
                creates += file_creates
    return loads


def existing(xmlids):
    """The xml ids among `xmlids` that have an ir_model_data row, in one query that finds
    each through the unique (module, name) index."""
    pairs = [xmlid.split(".", 1) for xmlid in sorted(set(xmlids))]
    return {row[0] for row in sql(
        "SELECT d.module || '.' || d.name FROM ir_model_data d"
        " JOIN unnest(%s::varchar[], %s::varchar[]) AS wanted(module, name)"
        " ON d.module = wanted.module AND d.name = wanted.name",
        ([pair[0] for pair in pairs], [pair[1] for pair in pairs]),
    )}


def recreated(creates):
    """{xml id: (model, module/file, stops)} of the loads in `creates` (file_loads') whose
    xml id has no ir_model_data row, registry models aside: the update creates those
    records again, a nested one only when its parent comes back too. Named by the first
    file that loads it, its own module's first. Stops when no file of its own module
    creates it and a file of another module loads it in _tag_record: the update fails
    there ("Cannot update missing record"), named by that file."""
    creates = [load for load in creates if load[1] not in REGISTRY_MODELS]
    present = existing(load[0] for load in creates)
    by_xmlid = {}
    for xmlid, model, source, parent, by_record in creates:
        by_xmlid.setdefault(xmlid, []).append((model, source, parent, by_record))

    def creating(xmlid):
        if xmlid in present:
            return []
        return [(model, source, by_record) for model, source, parent, by_record in by_xmlid.get(xmlid, ())
                if parent is None or creating(parent)]

    found = {}
    for xmlid in by_xmlid:
        loads = creating(xmlid)
        if not loads:
            continue
        own = [load for load in loads if load[1].split("/", 1)[0] == xmlid.split(".", 1)[0]]
        refused = [load for load in loads if load[2]] if not own else []
        model, source, _by_record = (own or refused or loads)[0]
        found[xmlid] = (model, source, bool(refused))
    return found


def xmlids(modules, loaded):
    """{model: {res_id: [xml id, ...]}} of the records without noupdate that `modules` own
    or that `loaded` (xml ids) names, each record's xml ids sorted: a record can have
    several, and the update rewrites it when it reaches it under any one of them."""
    found = {}
    for model, xmlid, res_id in sql(
        """
        SELECT model, module || '.' || name, res_id FROM ir_model_data
        WHERE (module = ANY(%s) OR module || '.' || name = ANY(%s))
          AND noupdate IS NOT TRUE AND res_id IS NOT NULL AND model != ALL(%s)
        """,
        (list(modules), list(loaded), list(REGISTRY_MODELS)),
    ):
        found.setdefault(model, {}).setdefault(res_id, []).append(xmlid)
    for by_id in found.values():
        for names in by_id.values():
            names.sort()
    return found


def edited(model, ids):
    """[(id, write_uid, write_date)] of the records among `ids` a person wrote last, a
    deleted user's (write_uid NULL) included; [] for a model the registry does not know
    or that keeps no write_uid."""
    if model not in env:  # noqa: F821 -- a module's leftover xml id
        return []
    records = env[model]  # noqa: F821
    if not records._auto or not records._log_access:
        return []
    query = ('SELECT id, write_uid, write_date FROM "%s" WHERE id = ANY(%%s)'
             " AND write_uid IS DISTINCT FROM %%s" % records._table)
    if model in GENERATED:
        query += " AND NOT (%s)" % GENERATED[model]
    return sql(query, (list(ids), SUPERUSER))


def users(uids):
    """{uid: name} of `uids`, archived users included, the name on one line."""
    return {uid: " ".join(name.split()) for uid, name in sql(
        "SELECT u.id, p.name FROM res_users u JOIN res_partner p ON p.id = u.partner_id"
        " WHERE u.id = ANY(%s)",
        ([uid for uid in uids if uid is not None],),
    )}


def canonical(arch):
    """`arch` as a tree, whitespace between tags and comments dropped, attributes
    sorted: two archs that read the same here differ only in layout. A text that
    does not parse comes back as it is."""
    from lxml import etree

    try:
        root = etree.fromstring(arch.strip().encode(), etree.XMLParser(remove_comments=True))
    except (etree.XMLSyntaxError, ValueError, AttributeError):
        return arch
    for node in root.iter():
        if node.text is not None and not node.text.strip():
            node.text = None
        if node.tail is not None and not node.tail.strip():
            node.tail = None
    return etree.tostring(root, method="c14n").decode()


def view_archs(names):
    """{view id: (stored arch, arch in its file)} of the views `names` maps to the xml id
    the check names them by; the file's is None when the view's file, or its record
    there, cannot be read."""
    from odoo.addons.base.models.ir_ui_view import get_view_arch_from_file
    from odoo.tools.misc import file_path

    archs = {}
    for view in env["ir.ui.view"].with_context(lang="en_US").browse(sorted(names)):  # noqa: F821
        from_file = None
        try:
            # read_arch_from_file falls back to the stored arch: only a record found in
            # the file, under the xml id Odoo looks up, is a file arch
            xmlid = view.xml_id or view.key
            if view.arch_fs and xmlid and get_view_arch_from_file(file_path(view.arch_fs), xmlid):
                from_file = view.with_context(read_arch_from_file=True).arch
        except Exception:
            UNREADABLE.append("ir.ui.view %s" % names[view.id])
        archs[view.id] = (view.arch_db, from_file)
    return archs


def unchanged(names):
    """The ids among the views of `names` ({view id: xml id}) whose stored arch equals the
    arch in their file."""
    return {
        view_id for view_id, (stored, from_file) in view_archs(names).items()
        if from_file is not None and canonical(stored or "") == canonical(from_file)
    }


def skipped_by_loader(xmlid, model, loads):
    """Whether the update skips `xmlid` of `model`: the files that load it all do so under
    noupdate, or it is the _inherits parent Odoo names `<child xml id>_<model>` of a record
    loaded so (a cron's server action)."""
    suffix = "_" + model.replace(".", "_")
    if xmlid.endswith(suffix) and xmlid not in loads:
        xmlid = xmlid[:-len(suffix)]
    return loads.get(xmlid) == {"noupdate"}


def read_only():
    """A fresh transaction that refuses every write: the check runs on production."""
    env.cr.rollback()  # noqa: F821
    env.cr.execute("SET TRANSACTION READ ONLY")  # noqa: F821


def report_ui_edits(names):
    if not names:
        print("UI_EDITS_ERROR UI_EDITS_MODULES is empty: name the -u list, or all")
        return
    read_only()
    modules = update_set(names)
    creates = []
    loads = update_loads(modules, creates)
    recreate = recreated(creates)
    foreign = [xmlid for xmlid, scopes in loads.items()
               if "update" in scopes and xmlid.split(".", 1)[0] not in modules]
    kept = []  # (xml id, model, write_uid, write_date) of each record the update rewrites
    skipped = 0
    same = set()
    for model, by_id in sorted(xmlids(modules, foreign).items()):
        rewritten = {}
        for res_id, write_uid, write_date in edited(model, by_id):
            names = [xmlid for xmlid in by_id[res_id] if not skipped_by_loader(xmlid, model, loads)]
            if names:
                rewritten[res_id] = (names[0], write_uid, write_date)
            else:
                skipped += 1  # every name of it lands in a file only under noupdate
        if model == "ir.ui.view" and rewritten:
            same = unchanged({res_id: row[0] for res_id, row in rewritten.items()})
        kept += [(xmlid, model, write_uid, write_date) for res_id, (xmlid, write_uid, write_date)
                 in rewritten.items() if not (model == "ir.ui.view" and res_id in same)]
    names_by_uid = users({row[2] for row in kept}) if kept else {}
    for xmlid, model, write_uid, write_date in sorted(kept):
        who = "a deleted user" if write_uid is None else names_by_uid.get(write_uid, "?")
        print("UI_EDIT %s %s on %s by %s (uid %s)" % (model, xmlid, str(write_date)[:19], who, write_uid))
    missing = {xmlid for xmlid, (_model, _source, stops) in recreate.items() if stops}
    for prefix, lines in (("DATA_RECREATE", recreate.keys() - missing), ("DATA_MISSING", missing)):
        for xmlid in sorted(lines):
            print("%s %s %s from %s" % (prefix, recreate[xmlid][0], xmlid, recreate[xmlid][1]))
    unreadable = sorted(set(UNREADABLE))
    for name in unreadable:
        print("UI_UNREADABLE %s" % name)
    print("UI_EDITS_DONE modules=%d listed=%d unchanged_views=%d noupdate_in_file=%d unreadable=%d recreated=%d"
          " missing=%d" % (len(modules), len(kept), len(same), skipped, len(unreadable),
                           len(recreate) - len(missing), len(missing)))


report_ui_edits(MODULES)
