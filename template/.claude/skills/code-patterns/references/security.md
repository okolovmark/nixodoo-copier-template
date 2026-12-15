# Security — groups, roles, menus, create checks, context flags

Facts verified on Odoo 16 and 20 source (OCA modules on their 16.0 branch)
unless marked.

## Contents

- With OCA base_user_role installed, roles own every user's groups
- `<menuitem groups="...">` only adds groups on an update
- `groups=` on a view node does not hide the list's Archive action
- A new group on an existing edit path locks everyone out until assigned
- A `create()` check that reads `vals` misses `default_<field>`
- A context key is a request parameter: flags no client can send

## With OCA base_user_role installed, roles own every user's groups

`res.users.create` and `res.users.write` end in `set_groups_from_roles()`
(`base_user_role/models/user.py`), on every save, whatever the save changed; the
"Update user roles" cron runs the same sync every 3 hours. For a user holding at
least one role line the sync sets the groups to the union of the enabled roles'
groups and removes every other group. Users with no role line are skipped.

- A group ticked by hand on a role holder disappears in the same save, with no
  error. A new access group reaches role holders only through a role that
  implies it: ship the role with the group.
- Removing a user's last role line (`res.users.role.line.unlink` forces the
  sync) leaves the user with no group at all.
- A role line created on its own (`create` on `res.users.role.line`, e.g. over
  RPC) syncs nothing until the user is saved, the role's *Update users* runs or
  the cron fires.
- Never give the admin user a role: its groups get rebuilt from roles only, and
  removing the role again strips the rest. Test role-addressed behaviour with a
  separate test user.
- Group membership restored by SQL leaves the stored `share` flag of
  `res.users` stale (a stored compute on the groups) and the running service's
  `ormcache` of group checks too: recompute `share` (`user._compute_share()` in
  a shell, then commit) and restart the service.
- Read the groups back after any grant; that is the only proof it stuck.

The 19.0 branch keeps a user's self-writable groups and the last administrator
through the sync; the rest holds there too.

## `<menuitem groups="...">` only adds groups on an update

`odoo/tools/convert.py` `_tag_menuitem` turns each name in `groups=` into
`Command.link`, and a name prefixed with `-` into `Command.unlink`; it never
emits `Command.set`. On a database that already has the menu, changing
`groups="A"` to `groups="B"` leaves both A and B, and a group linked by hand in
the UI survives every update.

- Remove a group explicitly: `groups="-module_name.group_a,module_name.group_b"`.
- A test asserting a menu's groups by equality passes on a fresh install and
  fails on a restored production database carrying hand-added links: assert
  containment (`assertIn`) unless the exact set is the point of the test.

## `groups=` on a view node does not hide the list's Archive action

`get_views()` builds its `models` field list from the view arch cached for all
groups (`ir.ui.view` `_get_view_cache`); `groups=` only strips nodes from the
per-user arch afterwards (`_postprocess_access_rights`). The list controller
offers Archive / Unarchive when `active` is in those fields and not readonly
(`web/static/src/views/list/list_controller.js`, `archiveEnabled`), so
`groups=` on `<field name="active"/>` hides the column and keeps the action. The
form controller reads the arch's fields, so there the action does disappear.

To hide it from a group, make `active` readonly for non-members where the
fields are described:

```python
@api.model
def fields_get(self, allfields=None, attributes=None):
    res = super().fields_get(allfields, attributes)
    if "active" in res and not self.env.user.has_group("module_name.group_manager"):
        res["active"]["readonly"] = True
    return res
```

Test it through the `active` entry `get_views()` returns under `models`, as a
non-member, not through the arch. Hiding is not a guard: refuse the write of
`active` on the server as well.

## A new group on an existing edit path locks everyone out until assigned

Moving an edit path that users have today behind a new group (a field's
`groups=`, a button, a write check) takes it away from everyone at the deploy:
the group ships with no members, and with base_user_role installed it gets
members only through a role. Settle who holds it before the deploy and assign
it right after; say so in the deploy plan.

## A `create()` check that reads `vals` misses `default_<field>`

`BaseModel.create` fills missing values in `_prepare_create_values` →
`_add_missing_default_values` (`odoo/models.py:3974` in 16), below every
`create` override in the MRO. An override sees the raw `vals`: a key the caller
left out arrives later from a `default_<field>` context key or from an
`ir.default` row, which an internal user may create for themselves.

- Never let the absence of a key mean "allowed": require the deciding field in
  `vals`, or resolve the effective value (`self.default_get([...])`) before
  deciding, or check the created record after `super()`.
- A writable boolean marker is settable by the caller: it can corroborate a
  grant, never be its only basis.
- Test the bypass with `with_context(default_<field>=...)`; a test passing the
  forbidden value in `vals` stays green while the hole is open.

## A context key is a request parameter: flags no client can send

Every RPC call takes a `context`, so any key read with `env.context.get(...)`
can be sent by any user. A flag that relaxes a check needs a value no JSON can
carry:

- **A module-level `object()` sentinel**, compared with `is`:
  `_TRUSTED = object()`, set with `with_context(acme_trusted=_TRUSTED)` by the
  one caller allowed to, checked with `self.env.context.get("acme_trusted") is
  _TRUSTED`. It travels with the recordset like any context key.
- **A `contextvars.ContextVar`** set in a context manager around the call, when
  the flag must reach code that rebuilds its environment (a re-entrant core
  method). It is no cache key: invalidate the fields whose compute reads it on
  the way in and on the way out.
