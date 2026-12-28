# Every question copier asks

Defaults in the table; anything you leave empty turns its feature off, except `custom_repo_pattern` and `odoo_prod_url`, which every project answers. See [the README](../README.md#the-choices-that-matter) for the ones worth thinking about, and [ADR 0006](adr/0006-every-project-runs-the-full-setup-on-odoo-16-or-20.md) for what every project gets without a question.

| Question | Default |
|---|---|
| `project_name` | `odoo-dev-env` |
| `odoo_version` | `20.0` (16.0 to 20.0, the branches of okolovmark/nixodoo-addons) |
| `python_version` | per Odoo version (16→3.10, 17 to 20→3.12; 20 refuses < 3.12) |
| `postgres_version` | 15 for Odoo 16, 17 for 17 to 20 (20 needs ≥ 16) |
| ports (http / gevent / nginx / postgres) | derived from the Odoo major (`16.0` → 1669/1672/16069/16432) |
| `session_port_base` (first of the hundred HTTP ports the session envs take on a developer machine, each session's gevent/longpolling port 1000 above; a second project on the same Odoo version on one machine takes another hundred, e.g. `3200` beside a 20.0 project on `3100`; `wt-start` warns when another project's ports overlap) | derived from the Odoo major: `(major + 11) × 100` (`16.0` → 2700, `20.0` → 3100) |
| `db_name` / `db_user` / `db_password` | `develop` / `odoo` / `odoo` |
| `project_dir_var` (project-root env var; make unique to run two projects on one Odoo version) | `ODOO<major>_PROJECT_DIR` |
| `service_suffix` (systemd unit + nix profile suffix on a test or production server; set e.g. `-20` so a second generated project can coexist on one box — `odoo-20.service`, own profile `~/.local/state/nix/profiles/<project>`) | empty = classic names + `~/.nix-profile` |
| `dev_service_suffix` (never empty: the unit suffix on a developer machine — `postgres<sfx>.service`, `odoo<sfx>-wt@.service` — whose dev-server always lives in its own profile `~/.local/state/nix/profiles/<project>`, never on PATH; setup refuses a suffix another project's units already hold) | `service_suffix`, else `-` and the first word of `project_name` |
| `queue_job_channels` (`[queue_job] channels` of every odoo.conf the project writes, e.g. `root:3,root.ai_help:2`; OCA `queue_job` is always wired in) | `root:3` |
| `editor` | `none` (or `vscode` → settings generator; `odools.toml` always ships) |
| `default_repo_pattern` | `https://github.com/OCA/{}.git` |
| `custom_repo_pattern` / `custom_repo_name` (the project's own addons repo, developed in worktree envs) | required / `<project_name>-addons` |
| `module_prefix` / `ticket_prefix` | first word of project name / `TASK` |
| `status_mcp` | `none` (or `teams` → my-status + teams-message skills + bootstrap questions; Teams write goes through the claude.ai Microsoft 365 connector) |
| `odoo_prod_url` (the production Odoo the tickets and decision records live in; ticket links, a task by its key at `/tasks/<key>`) | required |
| `odoo_prod_version` (the Odoo version of that production: the ticket skills — odoo-tickets, pipeline, estimate, my-status — write its task fields: the estimate in `planned_hours` on 16.0 and `allocated_hours` from 17.0, `date_deadline` a Date on 16.0 and a Datetime from 17.0, a closing `state` from 17.0, a file in `datas` and from 20.0 in `raw`; a project whose tickets live in an older production, such as one being ported to a new Odoo version until its cutover, names that version, while its own code stays on `odoo_version`) | `odoo_version` |
| `odoo_mcp_server` (the name of a local Odoo MCP server, [odoo-fast-mcp](https://github.com/okolovmark/odoo-fast-mcp), each developer registers for this checkout at Claude Code local scope, e.g. `shop-odoo`; set it when the claude.ai Odoo connector on the machine is signed in to another company's Odoo. The skills then name its tools (`mcp__<server>__…`), connect it first and check that `connect`'s result names the host of `odoo_prod_url` before any write, attach files through its `begin_upload`, and never use the connector; `guard-odoo-mcp.py` refuses `create`, `write`, `unlink`, `execute`, `message_post` or `begin_upload` with a `model` through any other MCP server) | empty → the claude.ai Odoo connector |
| `odoo_mcp_profile` (asked with `odoo_mcp_server`: the skills call `connect(env_profile="<profile>")`, so odoo-fast-mcp reads `ODOO_URL_<PROFILE>`, `ODOO_DATABASE_<PROFILE>`, `ODOO_USERNAME_<PROFILE>`, `ODOO_PASSWORD_<PROFILE>` from its own environment; `default` reads the unsuffixed `ODOO_*`) | `prod` |
| `use_team_dashboard` (the Team Dashboard: `addons.yaml` pulls `project_team_dashboard` from okolovmark/nixodoo-addons, on top of `project_ai_driven` and `hr_timesheet`: Project > Planning > Team Dashboard by project, manager or department, a multi-project Gantt chart with sub-tasks, dependency lags, baselines and an Excel export, Project > Planning > Backlog, the In Progress / Backlog stage flags; it declares `planned_date_start` / `planned_date_end` under OCA project_timeline's names without needing it, rolls them up from sub-tasks (`is_planned_from_subtasks`), and in a project flagged AI-driven the Deadline follows the planned end when the plan changes (on 16.0 it becomes the date of the planned end in the saving user's time zone, from 17.0 the planned end itself), and a Deadline set by hand stays until the next change; `task_timeline` is then yes and not asked, and on 16.0 to 19.0 `addons.yaml` also lists the glue `project_team_dashboard_timeline`, which installs itself where OCA project_timeline is installed too (none on 20.0: OCA project_timeline has no 20.0 version)) | `false` → the ticket skills read `is_planned_from_subtasks` only where `fields_get` lists it |
| `use_timesheet_systray` (the header Timelog timer: `addons.yaml` pulls `project_timesheet_systray` from okolovmark/nixodoo-addons and OCA `project_timesheet_time_control` from the OCA `project` repo; asked on 16.0 to 18.0 only, as OCA renamed the timer module `hr_timesheet_time_control` from 19.0 and the Timelog item is not ported onto it; the OCA entry is a document of its own, so a project that already lists the `project` repo keeps its entry) | `false` → no Timelog item |
| `task_timeline` (prod Odoo runs OCA project_timeline: `planned_date_start` / `planned_date_end`; not asked with `use_team_dashboard`, which declares both: yes then, whether project_timeline runs or not) | `false` → a task is scheduled by `date_deadline` alone |
| `kb_scope` (the kb scope the project works in: `kb-setup` registers the checkout in it, the session start and the skills read and write it, and the developer's Odoo identity record is the scope's; a project that replaces another, such as one being ported to a new Odoo version with the same tickets, pinned rules and decision records, names that project's scope, and `kb-setup` adds the checkout as one more directory of it, kb 1.1.0 or later, the other checkout staying the scope's primary directory where its tags and git source are read) | `project_name` |
| `extra_ticket_prefixes` (more ticket prefixes the pipeline takes as task keys, e.g. a second project's) | empty → `ticket_prefix` alone (and `KB` for a kb task) |
| `backup_s3_bucket` | empty → no backup tooling |
| `seed_dump_dir` (the folder of the dumps a new session env restores, the newest `*.dump` in it; a project whose production still runs an older Odoo version names a folder under `backup/` of its own, e.g. `backup/rehearsal`, for dumps of this version, the latest rehearsal result of its data migration, while `backup/` keeps production's dump for the migration alone; a restore refuses a dump of another Odoo version either way) | `backup` |
| `prod_ssh_host` (+user/url; `prod_local_ssh_host` adds a `prod-local` alias for the office-LAN address), `test_ssh_hosts` (YAML mapping alias → host, +user/port/url pattern with `{alias}`) | empty → no SSH helpers |
| `prod_remote_project_dir` / `prod_remote_odoo_conf` / `prod_db_name` / `prod_link_addons_cmd` (where this same project sits on the box, for the deploy and prod-ops skills) | `~/<project_name>` / `<that dir>/odoo.conf` / `odoo` / `nix run .#update-repos` |

## What every project gets without a question

- **Claude Code**: `CLAUDE.md`, `.claude/` (skills, agents, hooks, mods) and `odools.toml`.
- **kb**: the SessionStart hook prints `kb index` and `kb today` into every session (needs `kb` from
  okolovmark/kb, which `nix run .#kb-setup` installs; one line says so while it is missing); the
  pipeline takes a kb task as `KB-<id>`; the skills read the developer's Odoo identity from the
  project's own record `user_identity_<project_name with _ for ->` (the hook names the `kb add`
  that creates it while it is missing).
- **Worktree envs**: every pipeline run gets its own Odoo, port and restore of the prod dump; a
  developer machine runs no main Odoo, nginx or database.
- **Production Odoo** runs, from okolovmark/nixodoo-addons through `addons.yaml`:
  - `project_ai_driven`: `project.task` fields `key` (a task's key like PROJ-123, opened at
    `/tasks/<key>`), `task_type`, `tshirt_estimate`, `priority_level`, `solution`, `resolution`,
    `pull_request_ids`, `brief`, `uat_user_ids`, `module_ids`, `session_ids`, models
    `project.task.question`, `project.task.testcase`, `project.task.checklist.item`,
    `project.task.session` and `project.pull.request`. A pull request is a record: the pipeline
    writes its link to the task when it opens it, the deploy stamps it merged and deployed, a task
    without one closes with a resolution. A test case's result is its `state` (`not_run`,
    `passed`, `failed`, `waiting`, `not_applicable`) with who verified it, when and how. A task's
    Actual Hours and the Estimate Coefficient its estimate applied keep the estimate's
    calibration in Odoo. The skills need 16.0.2.32.0, 17.0.2.33.0, 18.0.2.33.0, 19.0.2.33.0 or
    20.0.2.29.0 or later on the branch of the project's version.
  - `project_member_access`: a project's Access mode (Standard, Public or Private) and members
    with a role (Reader, Contributor, Editor or Admin). On 20.0 it is part of `project_ai_driven`.
  - `project_support_request`: the Support item in the header, where every internal user files a
    request as a task of the project flagged `develops_this_odoo`, as its UAT user, unassigned and
    unestimated; that project's first unfolded stage stays out of its Stages Requiring a Type and
    an Estimate.
  - `release_notes`: a `release.note` per task, loaded unpublished from the `notes/<key>.html`
    file its PR adds to the holder module `<module_prefix>_release_notes` of the addons repo, and
    published by its Deployed by user; the pipeline writes it after Documentation (Phase 4b), the
    deploy stamps the deployer on it (Step 7.5).

  and `project_decision_record`: the decision records, `project.decision.record`, keys
  `<project key>-ADR-<n>` issued by Odoo, read through kb.
