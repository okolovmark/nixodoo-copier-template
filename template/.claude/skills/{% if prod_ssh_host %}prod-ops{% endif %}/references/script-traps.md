# Production scripts — traps

What makes a dry run write, a commit keep a wrong state, or a script act as
nobody. Verified on Odoo 16 and 20 source unless marked.

## Contents

- Run as a person with a time zone, not as the superuser
- A dry run is not dry once anything commits
- Commit only after asserting the end state
- Every changed record goes to the task
- Deleting rows the ORM refuses
- Stock move lines: recompute and assert each move's state

## Run as a person with a time zone, not as the superuser

`odoo shell` opens its environment as the superuser (`odoo/cli/shell.py`),
which has no tz on a database without demo data. `fields.Date.context_today`
then falls back to the UTC date (`odoo/fields.py` `context_today`), so a date
written in the company's evening is a day off; `create_uid` / `write_uid` and
the chatter name the system instead of a person; and no access right applies.
Switch at the top of the script:

```python
user = env["res.users"].search([("login", "=", "<your login>")])
env = env(user=user.id, context=dict(env.context, tz="<company zone>", allowed_company_ids=[...]))
```

`env(user=...)` leaves superuser mode: an `AccessError` in the dry run means the
account lacks a right. Report it; add `sudo()` only where the repair needs it
(`ir.logging`, for one) and say so in the script.

Business dates of a company in one fixed zone come from a constant passed as
the context `tz`, never from `env.user.tz` or a cron user's tz; a date bug is
not fixed by giving the superuser or a cron's user a time zone.

## A dry run is not dry once anything commits

A closing rollback undoes nothing written before a commit, and
`env.cr.commit()` commits the whole transaction, not the fields one had in
mind.

- Odoo 16: rendering a PDF report outside test mode commits.
  `_render_qweb_pdf` sets `commit_assetsbundle` in the context
  (`odoo/addons/base/models/ir_actions_report.py:758`) and building an asset
  bundle then calls `cr.commit()` (`odoo/addons/base/models/assetsbundle.py:387`).
  Render with `with_context(commit_assetsbundle=False)`, or render HTML only
  (`_render_qweb_html`). 17 and later have no such commit.
- A script that contains a commit never prints "nothing written": it says
  which writes were kept and which rolled back.
- Prove a dry or read-only run afterwards, per table it could touch:
  `SELECT count(*) FROM <table> WHERE write_date >= '<script start, UTC>'`.

## Commit only after asserting the end state

"Commit at the end if no exception" keeps a wrong state that raised nothing:
re-priced lines, a skipped approval. After the writes, assert the expected end
state (totals, line values, review rows, states) and commit only when every
check holds; otherwise print expected against actual and roll back. A
rehearsal on a worktree env's copy follows the same rule, and a "what happens
if" question gets a rolled-back probe (a savepoint), not a commit.

## Every changed record goes to the task

With the script and its run, the task gets a CSV of every record the commit
changed or created: model, id, display name, field, old value, new value. Build
it from the script's `ir.logging` journal and the created records, read back
after the commit; a reader then sees what changed without querying the
database.

## Deleting rows the ORM refuses

`@api.ondelete` methods run on every `unlink`, under `sudo()` too
(`odoo/models.py` `unlink`, the `_ondelete_methods` loop): a line of a
confirmed sale order or a stock move that is not draft or cancelled cannot be
unlinked through the ORM, and raw SQL is the only route. Make it reversible:

1. Re-derive every precondition from the live database inside the script, one
   printed line per check.
2. Audit the foreign keys pointing at the table from `pg_constraint`
   (`confdeltype`: `c` cascade, `n` set null, `r` / `a` restrict) with a row
   count per column; abort on a restricting key that holds rows.
3. Capture every row that will disappear as a ready restore statement
   (`cr.mogrify`): an `INSERT` of the row itself, an `UPDATE` per set-null
   dependent, an `INSERT` per cascade dependent, whose rows vanish entirely.
4. Journal each deleted record with its restore statements (`ir.logging`).
5. Replay what the ORM would have recomputed: `env.invalidate_all()`,
   `modified([...])` on the parents, `env.flush_all()`; print the stored
   totals before and after rather than asserting they did not move.
6. Rehearse delete, restore and a column-by-column diff in one transaction
   that ends in a rollback and has no commit path; expect zero mismatches.

A restore moves the table's id sequence past the restored ids (`setval`), or
the next create collides.

## Stock move lines: recompute and assert each move's state

Odoo 16: a `stock.move.line` write under the `bypass_reservation_update`
context returns before the reservation and state bookkeeping
(`stock/models/stock_move_line.py:351`), while `unlink` recomputes the moves'
state at that moment. A script that unlinks lines and then sets the remaining
line's reserved quantity with the bypass leaves the move in the state computed
after the unlink, e.g. `partially_available` while fully reserved.

In any version, call `_recompute_state()` on the touched moves after the last
line write, and assert each touched move's state as well as the picking's: a
picking reads Ready (`assigned`) while one of its moves is partially available
when its shipping policy is "As soon as possible" (`stock/models/stock_picking.py`
`_compute_state`).
