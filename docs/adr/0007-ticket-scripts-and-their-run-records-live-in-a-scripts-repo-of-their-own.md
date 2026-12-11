---
state: accepted
date: 2026-12-11
areas: [workflow]
---
# Ticket scripts and their run records live in a scripts repo of their own

Status: accepted (the maintainer, 2026-12-11)

A project's ticket scripts (data fixes, backfills, one-time setups) and the record of every run
they made lived under `scripts/` of its env repo, one pull request per script and often another
per run record. On the project that measured it, a month brought 339 commits to the env repo: 36
changed a script, 34 more only edited a run record, and 59 merged pull requests touched nothing
else. The env repo should change only with the environment, so the scripts moved to a private
repo of the project's own (`scripts_repo`), which update-repos clones at `scripts/`; the paths
`scripts/<TICKET>/` stay. Scripts and run records go straight to its main, with no pull request.

The run record stays beside the script, as plain text the runner writes and pushes: a log per run
and a line in `RUNS.md`, production status first. A record kept only in the production Odoo was
rejected, though it was the first answer: a script that breaks Odoo would leave its record
unreadable when it is needed most, and hand-written HTML records cost tokens to read and write.
The task gets one short Deploy note for a commit run on production. Also rejected: keeping the
scripts in the env repo and reading its history without them (`git log -- . ':!scripts'`), which
removes neither the pull request per run nor the daily commits every clone pulls.

Accepted risk: a script reaches production without review. What stays: the dry run on a copy, the
side-effects runner, and the runner's refusal to commit anything but the file as pushed (sha1).
