---
state: accepted
date: 2026-12-10
areas: [workflow]
---
# Decision records live where the project chooses, and agents read them through kb

Status: accepted (the maintainer, 2026-12-10, in a grill)

A project's decision records were files in `docs/adr/`, numbered `NNNN`. Two parallel branches
could take one number (`adr-number.sh` catches it, after the fact), every record took a commit and a
pull request review, its key was a file number, and an agent found one only by grep. A project
whose work is tracked in production Odoo, and whose team writes records too, wanted them where its
tasks are, keyed like its tasks.

The copier question `adr_mode` now says where they live:

- **git** (the default): `docs/adr/NNNN-slug.md` on the default branch, with a YAML front matter
  (`state`, `date`, `supersedes`, `amends`, `modules`, `areas`, `tasks`); `adr-number.sh` stays.
- **odoo**: records of `project.decision.record` in production Odoo (`project_decision_record`),
  keys `<project key>-ADR-<n>` issued by Odoo, states Draft, Accepted, Superseded and Retired.
- **kb**: in kb alone (`kb add --kind adr`).

Agents read them the same way in every mode, through kb (`kb search --kind adr`, `kb context`):
`kb sync odoo` copies the Odoo records with the tasks, `kb sync git` copies the files from the
default branch at the session start. A project in git mode without kb reads the files, as before.
odoo needs kb and production Odoo tickets, kb needs kb. In git and kb mode the copier answer
`adr_key_prefix` keys the records in kb, `<prefix>-ADR-<n>`, and `nix run .#kb-setup` writes it into
kb's config with `kb scope adr`.

Rejected:

- **Files named by their task key** (`SHOP-1204-slug.md`): no clash and no number to guard, but a
  record still takes a commit and a review, and agents still grep for it.
- **kb as the truth, pushed to Odoo**: two writers, and every edit made in Odoo to reconcile.
- **Odoo alone, read through the connector**: no `kb context` by area, and one more round trip per
  lookup.
- **The mode found at run time** (Odoo has the model, `docs/adr/` exists, else kb): every skill
  would carry the text of all three modes.

Consequences:

- In odoo mode a record is no longer reviewed together with the code in its pull request. Accepting,
  superseding and retiring one, and editing an accepted one, take the project's admin rights, and
  the pipeline adds the keys of the records a run wrote to its pull request's body, a private
  repository's only.
- A public repository stays in git mode: its readers have no access to the project's Odoo or kb.
