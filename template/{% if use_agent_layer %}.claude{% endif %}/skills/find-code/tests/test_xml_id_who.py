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


def check(what, cond):
    print(f"  {'ok  ' if cond else 'FAIL'} {what}")
    if not cond:
        failures.append(what)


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
    write(root, "src/repo/mod_c/__manifest__.py", "{}")
    write(root, "src/repo/mod_c/views/c.xml", '<odoo><field name="x">my_view_tree_2</field></odoo>\n')

    print("module-qualified id")
    defs, refs = lsp.xml_id_who("mod_a.view_tree", root=str(root))
    check("one definition, in mod_a", defs == ["src/repo/mod_a/views/a.xml:2"])
    check("mod_a's bare ref, its env.ref and mod_b's qualified ref",
          sorted(refs) == sorted(["src/repo/mod_a/views/a.xml:4", "src/repo/mod_a/wizard/w.py:1",
                                  "src/repo/mod_b/views/b.xml:4"]))
    check("mod_b's bare ref (its own record) is not mod_a's", "src/repo/mod_b/views/b.xml:6" not in refs)

    print("bare id")
    defs, refs = lsp.xml_id_who("view_tree", root=str(root))
    check("both modules' definitions", len(defs) == 2)
    check("a longer token is not a reference", not any("mod_c" in r for r in refs))

    print("a model name")
    check("no definition for a model name", lsp.xml_id_who("res.partner", root=str(root)) == ([], []))

if failures:
    print(f"\n{len(failures)} check(s) failed")
    sys.exit(1)
print("\nall checks passed")
