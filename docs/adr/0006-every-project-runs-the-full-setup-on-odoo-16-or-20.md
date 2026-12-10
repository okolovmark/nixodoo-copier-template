---
state: accepted
date: 2026-12-10
amends: [4]
areas: [workflow]
---
# Every project runs the full setup, on Odoo 16.0 or 20.0

Status: accepted (the maintainer, 2026-12-10)

The template asked whether a project wanted each part of its workflow: Claude Code and the agent
layer, kb, an addons repo of its own (and with it worktree envs), tickets in production Odoo, the
AI-driven task stack and its task keys, the pipeline, release notes, the Support item, OCA
`queue_job`, project member access, where decision records live, and the OCA pull request field.
Every project generated from it answers yes to all of them, on Odoo 16.0 or 20.0. Each question
cost a branch in the templates it touched, often several nested, the text of both paths in every
skill that names it, and a row in the CI matrix to keep the path nobody runs from rotting.

These are now the setup itself, with no question:

- **Claude Code and the agent layer**: `CLAUDE.md`, `.claude/` (skills, agents, hooks, mods) and
  `odools.toml`.
- **kb** for memory, the session start, kb tasks in the pipeline as `KB-<id>`, and the developer's
  Odoo identity as the project's own record.
- **An addons repo of the project's own**, developed in worktree envs only: `custom_repo_pattern`
  is required and `custom_repo_name` stays asked. A developer machine runs no main Odoo, no nginx
  and no main database. The test and production server profiles are unchanged.
- **Tickets in the project's production Odoo** (`odoo_prod_url` required), running
  `project_ai_driven` with task keys opened at `/tasks/<key>`; a pull request is a record there, so
  the OCA `project_task_pull_request` path (`pr_uri` as a text field) is gone.
- **The pipeline**, **release notes**, **the Support item**, **OCA `queue_job`** (its channels
  still asked) and **project member access**.
- **Decision records in production Odoo** (`project.decision.record`), read through kb.
- **Odoo 16.0 or 20.0**, the two branches of okolovmark/nixodoo-addons, where the task, release
  note and support modules come from; the Python, PostgreSQL and port defaults follow the two.

Still asked, because projects differ on them: the Team Dashboard (and without it OCA
`project_timeline`), the header Timelog timer on 16.0, Teams status posting, Entire session
recording, a local Odoo MCP server in place of the claude.ai connector, the S3 backups, the prod
and test boxes, `service_suffix` and the rest of the infrastructure.

This amends [0004](0004-decision-records-live-where-the-project-chooses-and-agents-read-them-through-kb.md):
the template no longer offers its git and kb modes, nor `adr_key_prefix` and `adr-number.sh`. They
remain kb's: kb still reads decision records from `docs/adr/` files (`kb sync git`) or keeps them
alone, for repositories that are not generated from this template, this one included.

Rejected:

- **Keep the questions with these defaults**: the branches and their CI rows stay, and a path no
  project takes still has to be kept working.
- **Keep the other Odoo versions without the addons stack**: no project runs them, and the
  okolovmark/nixodoo-addons modules every project now needs have no branch for them.

Consequences:

- A project that answered no to any of these gets it on its next `copier update`; one on 17.0,
  18.0 or 19.0 cannot update until it moves to 16.0 or 20.0.
- Production must run the modules `addons.yaml` lists from okolovmark/nixodoo-addons and
  `project_decision_record`, at the versions the skills read.
- The rendered files of a project that already answered yes everywhere do not change, except where
  a comment named a question that is gone.
