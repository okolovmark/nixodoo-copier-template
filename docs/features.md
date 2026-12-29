# What a generated project contains

The full inventory behind the summary in [the README](../README.md#what-it-generates).

- **Odoo 16.0 to 20.0** (the branches of
  [okolovmark/nixodoo-addons](https://github.com/okolovmark/nixodoo-addons)), **Python 3.10–3.14**,
  **PostgreSQL 13–18** — picked at generation time; 16.0 and 20.0 runtime-verified end-to-end
  (clone → lock → build → `-i base`), 17.0, 18.0 and 19.0 rendered and flake-checked in CI
- **The full setup in every project** ([ADR 0006](adr/0006-every-project-runs-the-full-setup-on-odoo-16-or-20.md)):
  Claude Code and the agent layer, memory in kb, an addons repo of the project's own developed in
  worktree envs only (no main Odoo, nginx or database on a developer machine), tickets in the
  project's production Odoo on `project_ai_driven` with task keys (`/tasks/<key>`), the pipeline,
  release notes, the Support item, project member access, decision records in Odoo and OCA
  `queue_job`
- Nix flake with three installable toolchains (`dev-server`, `test-server`, `prod-server`):
  wrapped `odoo`, `psql`/`pg_dump`/... bound to the project cluster (dev/test; `prod-server`
  ships Odoo without a proxy or a database client), `ruff`
- **The tools profile** from this repository's own flake (`nixodoo-tools`), one for every
  generated project on a machine, installed right after Nix ([prerequisites](prerequisites.md)):
  `uv`/`uvx`, `copier` (its tasks lock with that uv), `node`/`npm`/`npx`, `gh`, `pre-commit`,
  `ccze` and entire, one pinned version each, and each also installable on its own
  ([ADR 0003](adr/0003-developer-tools-come-from-the-template-repository.md))
- **The session browser** (`session-browser`) from the same flake, for the worktree envs:
  `playwright-cli` pinned by `nix/playwright-cli/package-lock.json`, Playwright's
  recording ffmpeg and an ffmpeg for the demo's mp4, installed once per machine; and the demo's voice (`session-browser-voice`: Kokoro v1.0 read by sherpa-onnx), built
  by the first demo recorded, read in every take
- **Vale** (`vale`) from the same flake, with docutils' rst2html for readme fragments: the
  prose linter of the style skill's `ste-lint.py`, built on its first run
- Pinnable source management: `repos.yaml` (odoo) + `addons.yaml` (OCA/custom addon repos,
  branch- or commit-pinned) with an addons symlink farm builder
- Generated configs: `.env`, `odoo.conf` (random master password), systemd user units incl.
  daily log rotation, and an nginx reverse proxy for test only (`prod-server` ships no proxy -
  production keeps its own front end)
- Python deps imported straight from Odoo's own `requirements.txt` and locked with `uv`
- **Claude Code integration**: `CLAUDE.md`, guard hooks (read-only OCA/core,
  dangerous-command blocker, ruff auto-format, an STE-lite check of the readme fragments and
  release notes an agent writes (ASD-STE100's writing rules without its dictionary), and with a local Odoo MCP server no Odoo write
  through any other MCP server), Odoo dev skills (code patterns, style,
  testing, commit conventions, pre-PR checklist, **semantic code navigation** over the
  official Odoo Language Server (`super()` chains across `_inherit`, XML `ref`/model
  targets, find-usages, model inheritance maps), a debug recipe,
  isolated worktree envs, each with its own headless browser (`wt-browser.sh`:
  UI validation, the phone check and a scripted, captioned demo video with no pane to
  keep visible: a recorded scenario test on a fictional cast whose program card lists the
  test cases, each expected result checked on screen, the cases it leaves out listed with
  their reason, one to three users and a live mailbox in the frame, a voice that speaks
  where the screen moves (the captions as their actions run) and leaves the cards to read;
  [ADR 0008](adr/0008-a-demo-shows-a-fictional-cast-only.md)) and their mail in a
  machine-wide Mailpit, an **assess** pass that decides whether an idea is worth
  building at all before anything is specified — go / clarify / kill, where a kill
  is a successful outcome — a **grill** requirements interview for what survives —
  one question at a time, decisions routed to their owner, every exemption and
  state rule confirmed by the requester as a table with real examples, the case
  against, an appetite agreed before options are drawn — and
  **domain-modeling**: a `CONTEXT.md` glossary of canonical terms mapped to Odoo
  models (kept in git, read by kb as one record per term with its area tags) + decision records, both maintained as design conversations resolve; the records live
  in production Odoo (`project.decision.record`, keys `<project key>-ADR-<n>`) and agents read
  them through kb; see [ADR 0004](adr/0004-decision-records-live-where-the-project-chooses-and-agents-read-them-through-kb.md)
  and [ADR 0006](adr/0006-every-project-runs-the-full-setup-on-odoo-16-or-20.md)), `dev`/`review`/`verify`/`judge`/`scenario-writer`/`holdout-labeler`/`documenter` agents,
  memory in kb ([Memory](#memory)), and the workflow skills:
  the **pipeline** orchestrator (task → dev → QC gate → docs → demo video → PR → deploy; after a
  grill the run splits into a mother session that grills and hands off and a child session that
  carries it to its close, see [ADR 0009](adr/0009-a-pipeline-run-is-handed-over-one-way.md);
  acceptance judged apart from the session that develops: a `judge` agent runs every test case and
  the hidden holdout scenarios a `scenario-writer` agent wrote at the end of task reading, see
  [ADR 0011](adr/0011-acceptance-is-judged-apart-from-the-session-that-develops.md), last in the QC
  gate, once the review, the tests and the mutants no longer block, see
  [ADR 0012](adr/0012-the-judge-runs-last-and-the-ui-scenarios-are-its-own.md), and a monthly
  acceptance metric; a mutation check in the QC gate: the review picks three to five Odoo-shaped
  mutants of the changed logic (access, compute dependencies, domains, boundaries, guards), the
  testing skill's `mutate.py` runs each against the classes that must notice and puts the line
  back byte for byte, and a survivor of a behaviour the spec states blocks; a
  user-facing release note written after the docs as a file in the PR, which the deploy skill
  stamps with its deployer and gives the task's demo video), **release-note** (how that
  note is written, and the holder module
  `<module_prefix>_release_notes` that keeps the note files for the shared `release_notes`
  engine), **my-status**
  (status posting, Teams), **teams-message** (readable Teams messages: HTML Teams
  actually renders, recipient verified by email, draft before send),
  **odoo-tickets** (ticket tracking in the project's production Odoo, over the claude.ai Odoo
  connector or a local Odoo MCP server),
  **deploy-checks** (blast-radius classification of a change set + what its update
  would run under an exclusive lock — a migration's DDL, the column of a removed
  field, the re-init of every table a widely inherited model reaches — which decides
  whether the service stops for it + a read-only
  pre-update list of the records an update would overwrite that someone changed
  in the UI + read-only post-deploy invariant check: unbalanced postings, failed
  queue jobs, stuck crons, negative stock), **prod-ops** (working with the prod box outside a
  deploy: read-channel choice — RPC vs local prod-dump DB vs live odoo shell —
  prod forensics, a named-script runner with a dry → commit → read-back
  ladder, and the ticket-script conventions: `scripts/<TICKET>/` in a scripts repo of the
  project's own (cloned into `scripts/`, pushed straight to its main), the docstring header, and
  the run record the runner writes and pushes: a log per run and a `RUNS.md` line), **deploy** (the prod runbook itself: check the PR is mergeable,
  derive the `-u` list from what the pull actually lands, stop on UI edits the
  update would overwrite, show the plan, take
  the box's deploy lock — waiting on another developer's deploy instead of
  colliding with it — merge, one named write script per prod step (updates and
  installs in one run, a restart-only mode for a code-only re-pin, a check that each
  re-pinned checkout of `addons.yaml` or `repos.yaml` sits at its new revision), a
  stopped-service path for exclusive locks, a re-pin and an Odoo core re-pin, T+0/T+60
  invariant checks, release the lock — with the announcement gated on your
  `status_mcp` answer) and **estimate** (effort estimates priced from a calibration table of
  your own closed tickets, not from gut feel; the anchor price is multiplied by
  the coefficient Odoo measures on similar closed tasks from their Actual Hours, and nothing is written back to
  the table; an existing project's `calibration.md` is its own and keeps its rows on an update: drop them by hand
  once their actuals are on the tasks)
- **Claude Code mods** (function-hook plugins under `.claude/skills/<name>/`, loaded in a
  trusted workspace): **odoo-env-band**, a row above the prompt with the checkouts this
  session works in (env repo, addons, its worktree env: branch, changes, ahead/behind as `✓ ±N ↑N
  ↓N`, port, and an `open` button for its address, `http://<db>.<WT_HOST_SUFFIX>:<port>/web`; over ssh,
  where the browser is on another machine, a `link` button that copies the address and names it in a
  toast, and the pane writes it out) after the postgres cluster's state, a
  worktree's port and state beside its label and a bar between each two groups;
  **settings-sync**, `/settings-sync` then `/settings-sync apply`: the team's Claude settings
  (user and project-local) added to a machine's, never overwriting, from two layers, the template's
  (`.claude/skills/settings-sync/baseline/`) and the project's own (`.claude/settings-sync/`, written
  by its maintainer's `sync.py save`), with machine paths and claude.ai connector ids filled in;
  **deploy-watch**, the deploy skill's T+60 re-check as a timer that survives a restart,
  with a countdown, run-now and cancel; **pipeline-gates**, the pipeline's gates as code: no `dev`
  agent and no worktree edit before the user's one go (is the grill finished, do we start) and the
  Teams status that follows it unasked, no
  `gh pr create` before a QC pass that rests on a review, a green test run and a judge with nothing
  blocking, with a phase pane; the holdout store answers only the judge, the scenario-writer and the holdout-labeler
  (every other attempt refused and shown on the run), only the judge records a test case's result
  (and files the High ticket of a fault that is not the task's, which then does not block),
  and its prompt is a fixed template;
  a step that waits on the grill press pushes to the phone and asks in a dialog (Confirm /
  Mechanical / Not yet); the mother's run ends at the hand-off, and a child session runs on the
  status and grill gates the user opened there, each naming that run, behind a QC gate of its
  own; a block of tasks is one run whose progress (done, in work, pending)
  the pane and band show, each task with an open-in-Odoo link (its record URL, or its key's
  `/tasks/<key>`); only the person opens a gate or ends a run by hand
- In every `addons.yaml`: the custom addons repo, OCA `queue_job` (with `queue_job_channels` in
  every `odoo.conf`), and the shared modules of
  [okolovmark/nixodoo-addons](https://github.com/okolovmark/nixodoo-addons): `release_notes`,
  `project_ai_driven`, `project_member_access` (part of `project_ai_driven` on 20.0) and the header Support item
  (`project_support_request`)
- Optional (asked during generation): S3 production-backup restore with **native Odoo
  neutralization** (`odoo neutralize` + dev fixups), SSH helpers for prod/test servers, the
  Team Dashboard (`project_team_dashboard`, plus on 16.0 to 19.0 its glue with OCA project_timeline) with
  `use_team_dashboard`, OCA project_timeline's planned dates without it (`task_timeline`), and on
  16.0 to 18.0 the header Timelog timer (`project_timesheet_systray`, plus OCA
  `project_timesheet_time_control`) with `use_timesheet_systray`
- `nix flake check` shellchecks every project script

## Memory

Memory lives in [kb](https://github.com/okolovmark/kb), and the SessionStart and SessionEnd hooks
open the session record, print the pinned rules and a standup count, under the 10,000
characters Claude Code keeps of a hook's output, and close the session. A compacted session is
asked for its session note first, and a stale kb schema is named. Decision records kb cannot
vouch for (no source, a sync that never ran or keeps failing, a copy older than a day:
`kb adr check`) are named too, with the rule every skill and agent that reads them follows:
"decision records unavailable", never "no decision record covers it". Notices (`kb add --once`) are
the user's: they show in the kb pane and never reach the model's context. `.kb/tags.toml`
seeds the project's kb area vocabulary once, with the areas of the tooling the project has; the
project owns it from then on.
`CLAUDE.md` gets a "Memory: kb" section, so the instructions live in the repository rather
than in Claude Code's per-user `MEMORY.md`; turn auto-memory off locally
(`autoMemoryEnabled: false` in `.claude/settings.local.json`) so the harness stops asking for
memory files there.
