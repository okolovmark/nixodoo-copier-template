# Migrations & schema stability

Facts verified on Odoo 16 source (`odoo/modules/loading.py`, `migration.py`,
`models.py`); the mechanisms are version-independent unless marked.

## Contents

- Migrations run only on UPGRADE, never on first install
- A migration can silently not run even on an upgrade
- An override must never change a core field's computed schema
- Removing a model: what the loader will NOT clean up
- Data removed from XML: what an update leaves behind
- Moving records to another module duplicates its `noupdate` records
- A record created by hand in production is adopted, never re-created
- A new stored field's `default=` is written into every existing row
- Re-testing a migration locally
- A database already at a version skips that version's migrations

## Migrations run only on UPGRADE, never on first install

A cross-cutting data-cleanup migration must NOT live in a module that is a
first-time install on the target — its `migrations/` are skipped there. Put it
in an **already-installed** module the deploy will `-u`: bump that manifest
version and add `migrations/<version>/post-migrate.py`
(`env = api.Environment(cr, SUPERUSER_ID, {})`, guard `if not version: return`).

## A migration can silently not run even on an upgrade

`MigrationManager` can decide there is nothing to run while the file sits in
the right directory at the right version — the module reaches the new version,
the deploy exits 0, the log simply never says `Running upgrade`. Known
suspects: `_get_files` globs version dirs once at graph build and drops
versions whose glob was empty; module path resolution takes the first hit when
a box holds two checkouts.

**Verify the EFFECT, never the exit code**: after any deploy that depends on a
migration, count the rows it was supposed to change. Keep a standalone twin of
the migration body so it can be run by hand when the loader skips it.

## An override must never change a core field's computed schema

`load_module_graph` computes the expected schema **once per updated package**
with a partial registry, then once more with the full registry. An override in
a late-loading module that changes a core field's computed schema makes the
passes disagree — and each one rewrites the database to its own answer, on
every deploy, forever, against a live service.

Three attributes do it:

| attribute on a late module's override | what flips |
|---|---|
| `required=True` | implied `ondelete` (restrict vs set null) AND the column's NOT NULL |
| explicit `ondelete=` differing from the base module's implied one | the FK |
| `digits=` on a plain `Float` | column TYPE (`numeric` vs `float8`) → full table rewrite |

It is destructive, not just wasteful: `check_foreign_keys` drops-then-adds on a
mismatch, the DROP swallows a lost deadlock while the ADD has no savepoint — so
duplicate constraints accumulate, or the registry fails to load mid-deploy.
Explicit `ondelete=` on the late module does NOT help (the earlier pass does
not see the field at all); moving the override earlier only narrows the window.

**The rule: an override may change behaviour, never the computed schema.** Move
the invariant to a `_sql_constraints` CHECK, an `@api.ondelete` guard, or an
explicit check in `create` (note `create` validates `@api.constrains` only over
field names present in the values, so a constraint alone cannot cover a create
that omits the field).

Diagnose in one command — a clean deploy prints **nothing**:

```bash
odoo -c <conf> -u <module> --workers 0 --stop-after-init \
     --log-handler odoo.schema:DEBUG --logfile= 2>&1 | grep -E "odoo.schema:"
```

Duplicates accumulated so far:

```sql
SELECT c.relname, a.attname, count(*) FROM pg_constraint fk
JOIN pg_class c ON fk.conrelid = c.oid
JOIN pg_attribute a ON a.attrelid = c.oid AND fk.conkey[1] = a.attnum
WHERE fk.contype = 'f' AND array_length(fk.conkey, 1) = 1
GROUP BY 1, 2 HAVING count(*) > 1 ORDER BY 3 DESC;
```

## Removing a model: what the loader will NOT clean up

1. **The table survives.** `ir.model._drop_table` drops a table only while the
   model still resolves in the registry; a model deleted from source logs
   *"could not be dropped because it did not exist in the registry"* and keeps
   its table. Drop it in a post-migrate (`DROP TABLE IF EXISTS x CASCADE`).
2. **Stored view arches still naming a removed field break the form** — search
   `ir.ui.view` with `active_test=False` on `arch_db like '<field>'`, strip the
   nodes with lxml, write back. Catches hand-edits made straight in prod.
3. **Delete the module's own `ir.cron` records in the migration, in dependency
   order** — otherwise `_process_end` deletes the cron's `ir.actions.server`
   parent before the `ir_cron` row and the whole registry load dies on the FK.
4. Dead `queue_job` rows keyed by `model_name` are not cleaned either.
5. **`DROP TABLE` deadlocks against a live service** — a migration that drops
   a table needs a stopped-service deploy. Odoo commits per module, so a
   failure can leave the DB half-migrated under a running old registry;
   recovery = stop, re-run the same `-u` detached, start.

## Data removed from XML: what an update leaves behind

- **A removed `<field>` line keeps its old value.** The loader writes only the
  fields present in the record (`odoo/tools/convert.py` `_tag_record`), so a
  database that has the old value keeps it through every update while a fresh
  install gets the default. To turn a setting off, write the neutral value
  (`0`, `eval="False"`, `[(5, 0, 0)]`) and read the record back after `-u`.
- **A removed view stays until the end of the update.** Records a module no
  longer declares are deleted by `ir.model.data._process_end`, called once at
  the end of `load_modules` (`odoo/modules/loading.py:551` in 16). Until then the
  old view is still in its base view's inheritance tree: a new view on the same
  base is validated together with it and fails with `Field "<x>" does not
  exist` when the old view names a field the new code removed. A database
  restored from a dump taken before the removal was deployed hits it; update
  the removing change first, or unlink the stale view in a pre-migration.
- **A deleted `ir.cron` leaves its server action.** `ir.cron` `_inherits`
  `ir.actions.server`, and unlinking the cron (by hand or with
  `<delete model="ir.cron">`) does not unlink the parent. Its XML id
  `<module>.<cron_xmlid>_ir_actions_server` carries the cron's `noupdate` flag,
  so for a cron from `noupdate` data `_process_end` never removes it either.
  Delete the action too. A one-shot `<delete>` left in a data file logs a
  warning on every later update once its target is gone; remove the file after
  it ran, or use `<delete search="[...]"/>`.

## Moving records to another module duplicates its `noupdate` records

`_process_end` deletes only records whose XML id has `noupdate` false
(`odoo/addons/base/models/ir_model.py`, the `noupdate` condition of its
query). When models or data move from one module to another, the old module's
`noupdate` records (crons, sequences, configuration) stay, and the new module
creates a second copy under its own XML id: a cron then runs twice. A record
that still has a second XML id loses only the stale one.

Move the XML ids instead, before the receiving module's reflection and data
load (its `pre_init_hook` on a first install, its pre-migration on an update;
`odoo/modules/loading.py` `load_module_graph`):
`UPDATE ir_model_data SET module = '<new>' WHERE module = '<old>' AND name = ANY(%s)`,
guarded against an existing `(module, name)` row, so the loader adopts the
records in place. First check whether the moved code ever reached the deployed
branch: if not, the target database has nothing to move.

## A record created by hand in production is adopted, never re-created

A role, group, sequence or configuration record someone created in the UI has
no XML id. A module version that declares the same record then creates a
second one on update - a duplicate, or a failed update on a unique constraint.

- Adopt it in a pre-migration of the version that declares it: find the one
  existing record (several or none: log and adopt nothing) and create its XML
  id (`ir.model.data` `_update_xmlids`, or an `INSERT` into `ir_model_data`)
  with the `noupdate` flag of the data file. Where the record `_inherits`
  another, give the parent the XML id a fresh install gives it,
  `<xmlid>_<parent_model_with_underscores>` (`odoo/models.py` `_load_records`;
  a role's group is `<xmlid>_res_groups`).
- Never add the module's XML id by hand in production ahead of the code: any
  update of that module before the code lands finds an XML id its data files do
  not declare, and `_process_end` deletes the record.
- Migrations do not run on a fresh install, where the data file creates the
  record normally.

## A new stored field's `default=` is written into every existing row

When the column is created, Odoo fills it from `field.default` for every
existing row (`UPDATE ... WHERE col IS NULL`; `odoo/models.py` `_init_column`
in 16, `Field._init_column_data` in 20), never from `default_get()`. A default
meant for new records stamps a made-up value onto all history. To keep existing
rows empty, drop `default=` and override `default_get`, which `create()` still
applies through `_add_missing_default_values`.

## Re-testing a migration locally

```sql
UPDATE ir_module_module SET latest_version = '<previous>' WHERE name = '<module>';
```

then re-run `-u`. Odoo commits per module, so a load that failed late still
left earlier phases committed — account for that when reading the result.
Validate a data migration with a real `-u` on a clone, never a shell-imported
function call: lazy flushes (e.g. a `qty_invoiced` recompute crash) only fire
under the full update.

## A database already at a version skips that version's migrations

`MigrationManager` runs a migration folder only when
`installed < folder version <= manifest version` (`odoo/modules/migration.py`).
A dev database that was updated to your branch's version bump records that
version; if the base branch then ships its own migrations under the same
number, a rebased update skips them there, while production runs them. After a
rebase, compare the module's version on the base branch with your bump: if the
base took it, bump to the next number and set the dev database back
(`UPDATE ir_module_module SET latest_version = '<dump version>' WHERE name = '<module>'`)
before re-running `-u`.
