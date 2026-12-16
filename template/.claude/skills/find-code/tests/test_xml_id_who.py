#!/usr/bin/env python3
"""`lsp.py who` answers for an XML id, which the language server does not index.

xml_id_who() is a text search scoped the way Odoo resolves an id: a bare name in its own
module, `<module>.<name>` from anywhere. A fake tree holds two modules that both define
`view_tree`, so a reference can only be counted for the module it resolves to.

Usage: python3 .claude/skills/find-code/tests/test_xml_id_who.py
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import lsp  # noqa: E402

failures = []


def check(what, cond, detail=None):
    print(f"  {'ok  ' if cond else 'FAIL'} {what}")
    if not cond:
        failures.append(what)
        if detail is not None:
            print(f"       {detail}")


def write(root, rel, text):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    write(root, "src/repo/mod_a/__manifest__.py", "{}")
    write(root, "src/repo/mod_a/views/a.xml",
          '<odoo>\n<record id="view_tree" model="ir.ui.view"/>\n'
          '<record id="action" model="ir.actions.act_window">\n'
          '<field name="view_id" ref="view_tree"/>\n</record>\n</odoo>\n')
    write(root, "src/repo/mod_a/wizard/w.py", 'view = self.env.ref("mod_a.view_tree")\n')
    write(root, "src/repo/mod_b/__manifest__.py", "{}")
    write(root, "src/repo/mod_b/views/b.xml",
          '<odoo>\n<record id="view_tree" model="ir.ui.view"/>\n'
          '<record id="inherit" model="ir.ui.view">\n'
          '<field name="inherit_id" ref="mod_a.view_tree"/>\n</record>\n'
          '<field name="view_id" ref="view_tree"/>\n</odoo>\n')
    # longer tokens, an HTML id and a line naming both modules' records, all inside mod_a
    write(root, "src/repo/mod_a/views/more.xml",
          '<odoo>\n<field name="x">my_view_tree view_tree_2 view_tree.x</field>\n'
          '<template id="page"><div id="view_tree"/></template>\n'
          '<field name="groups" eval="mod_b.view_tree,mod_a.view_tree"/>\n</odoo>\n')
    write(root, "src/repo/mod_a/security/ir.model.access.csv",
          "id,name,model_id:id\naccess_thing,thing,model_thing\n\"access_quoted\",quoted,model_thing\n")
    write(root, "src/repo/mod_a/views/access.xml", '<odoo><field name="x" ref="access_thing"/></odoo>\n')

    print("module-qualified id")
    defs, refs = lsp.xml_id_who("mod_a.view_tree", root=str(root))
    check("one definition, in mod_a", defs == ["src/repo/mod_a/views/a.xml:2"])
    check("mod_a's bare ref, its env.ref and mod_b's qualified ref",
          sorted(refs) == sorted(["src/repo/mod_a/views/a.xml:4", "src/repo/mod_a/wizard/w.py:1",
                                  "src/repo/mod_b/views/b.xml:4", "src/repo/mod_a/views/more.xml:4"]), refs)
    check("mod_b's bare ref (its own record) is not mod_a's", "src/repo/mod_b/views/b.xml:6" not in refs)

    check("a longer token in mod_a is no reference, an HTML id is no definition",
          "src/repo/mod_a/views/more.xml:2" not in refs and "src/repo/mod_a/views/more.xml:3" not in defs + refs, refs)
    check("a line naming mod_b's and mod_a's record counts for mod_a", "src/repo/mod_a/views/more.xml:4" in refs, refs)

    print("bare id")
    defs, refs = lsp.xml_id_who("view_tree", root=str(root))
    check("both modules' definitions, no HTML id among them", len(defs) == 2, defs)

    print("an id from a data CSV")
    defs, refs = lsp.xml_id_who("mod_a.access_thing", root=str(root))
    check("its CSV row is the definition, the ref= its reference",
          defs == ["src/repo/mod_a/security/ir.model.access.csv:2"] and refs == ["src/repo/mod_a/views/access.xml:1"],
          (defs, refs))

    check("a quoted CSV id too",
          lsp.xml_id_who("mod_a.access_quoted", root=str(root))[0] == ["src/repo/mod_a/security/ir.model.access.csv:3"])

    print("a model name")
    check("no definition for a model name", lsp.xml_id_who("res.partner", root=str(root)) == ([], []))

    print("a matching line holding a Unicode line separator")
    # grep ends a line at \n only; str.splitlines() also splits at U+2028 and its kin
    write(root, "src/repo/mod_a/static/src/js/sep.js",
          'const view = "mod_a.view_tree"; const sep = "\u2028";\n')
    try:
        defs, refs = lsp.xml_id_who("mod_a.view_tree", root=str(root))
    except ValueError as error:
        defs, refs = None, error
    check("a line with U+2028 is read whole", defs is not None and "src/repo/mod_a/static/src/js/sep.js:1" in refs, refs)

if failures:
    print(f"\n{len(failures)} check(s) failed")
    sys.exit(1)
print("\nall checks passed")
