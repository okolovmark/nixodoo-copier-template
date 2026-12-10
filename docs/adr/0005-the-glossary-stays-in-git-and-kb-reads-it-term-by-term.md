---
state: accepted
date: 2026-12-10
areas: [workflow]
---
# The glossary stays in git, and kb reads it term by term

Status: accepted (the maintainer, 2026-12-10, in a grill)

After the decision records (0004) moved where agents read them through kb, the domain glossary,
`CONTEXT.md`, was the last piece of the project's language an agent could only grep. Reading it
whole costs a large file's worth of context on every task, though a task needs a handful of its
terms.

The glossary stays in git: it changes in the same pull requests as the code (a renamed model
renames its term in the same review), so moving it into Odoo or kb would split one change into two.
kb reads it instead. `kb sync git`, which the session start hook now runs in every `adr_mode`, makes
one read-only record of kind `term` per term of `CONTEXT.md` on the default branch, tagged with the
area names the term carries (a module in `_Model_`, or an `_Areas_:` line) and linked to the tasks
and decision records it names, so `kb context` brings a task's terms and `kb search --kind term`
finds one. `nix run .#kb-setup` registers the checkout as the scope's glossary source
(`kb scope glossary`) in every project with kb; no copier question.

Agents keep writing terms in `CONTEXT.md` (domain-modeling, grill); a term reaches kb once its pull
request is merged, so the session that adds one reads it from the file, and the review agent checks
names against the file.

Alternatives: the glossary as Odoo records like the decision records lost because it moves with the
code; one kb record per file or per section lost because a task needs single terms; a copier
question lost because a project without `CONTEXT.md` simply syncs nothing.
