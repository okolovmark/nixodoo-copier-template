# Notes and gotchas

Things that surprised somebody once, kept out of [the README](../README.md) so it stays short.

- The project ships no Odoo MCP server. Production Odoo is the claude.ai Odoo connector each
  developer connects with their own account (a server such as
  [okolovmark/odoo-fast-mcp](https://github.com/okolovmark/odoo-fast-mcp) behind it); a worktree
  env is read with `odoo shell` on its own conf or `psql`.
- That connector is one per claude.ai account, and every Claude Code session carries it. On a
  machine with two projects whose production Odoos belong to different companies it is signed in
  to one of them, and the other project's skills, told "the connector is production", would read
  and write the wrong company's Odoo. Such a project answers `odoo_mcp_server`: each developer
  registers a local odoo-fast-mcp server for that checkout at Claude Code local scope (`claude mcp
  add --scope local <server> -- uvx --from git+https://github.com/okolovmark/odoo-fast-mcp
  odoo-fast-mcp --env <file>`, the file holding `ODOO_*_<PROFILE>`, or the unsuffixed `ODOO_*` for
  the profile `default`), the skills connect it with `connect(env_profile=odoo_mcp_profile)` and
  check the host its result names (`get_connection_status` names none) against `odoo_prod_url`
  before any write, attach files through its `begin_upload` (since odoo-fast-mcp 2ab4ddc: a link
  to a listener the server opens on 127.0.0.1, so the shell that runs the curl must reach the
  host's loopback; an older server, or a shell that cannot reach it, falls back to base64 for
  small files and the demo video dropped on the chatter by hand), and `guard-odoo-mcp.py`
  (PreToolUse, rendered only then) refuses an Odoo write (`create`, `write`, `unlink`, `execute`,
  `message_post`, `begin_upload` whose input has a `model`) through any other MCP server. Corpus:
  `python3 tests/test_guard_odoo_mcp.py` (needs jinja2).
- The developer's Odoo identity (login, uid, partner, default project, stage ids, chats)
  is the kb record `user_identity_<project_name, - as _>` in the project's own scope. kb is
  user-level and a slug is unique on the machine, so the global `user_identity` the skills once
  read was another company's identity in a second project. The kb SessionStart hook prints one
  line naming the `kb add --kind reference --slug …` that creates it while it is missing. A
  project that had the global record copies it over: `kb show user_identity`, then that `kb add`
  with the body.
- Development runs in worktree envs only: no main Odoo, no nginx and no main database on a
  developer machine (ADR 0006). `setup-dev` runs no `setup-prod`/`setup-test`, the `dev-server`
  profile carries no nginx, and `download-backup` without an `odoo.conf` only fetches the dump. A
  session's websocket works on its own port (`workers = 0`).
- The `find-code` skill ships `lsp.py`, a daemon/CLI over
  [odoo-ls](https://github.com/odoo/odoo-ls) reading the generated `odools.toml`. Install
  the server once with `python3 .claude/skills/find-code/lsp.py bump <version>` (use
  1.5.1 or newer — earlier find-usages misses `with_company()` chains and XML `<field>`
  usages); it lands in `~/.local/share/odoo-ls/<version>` behind a `current` symlink, so
  an editor pointed at that symlink runs the same server as the CLI.
- `nudge-find-code.py` (PreToolUse) bounces a recursive grep whose pattern is an
  identifier and points at `lsp.py` instead; re-running the same grep passes. Budget:
  three bounces per session, one per distinct pattern; `FINDCODE_NUDGE=0` disables.
  Regression corpus: `python3 tests/test_nudge_find_code.py`.
- `odools.toml` and `.claude/skills/estimate/references/calibration.md` are
  generated once (`_skip_if_exists`): the first because `addons_paths` is
  hand-tuned per project, the second because it holds measured actuals. Template
  updates never overwrite either. The estimate anchors ship as a **prior** from
  the project this skill came from — replace them with your own spread once the
  table has rows.
- `docs/accounting-policy.md` is generated once too (`_skip_if_exists`): the accountant's
  decisions go there. There is no skill with the accounting standards on purpose: on three test
  tasks, one run each way, agents without one raised the same accounting question. What they
  could not know is what the company decided.
- `nudge-ui-design.py` (PreToolUse on Edit/Write) bounces the first edit of a
  view arch, an OWL template or a stylesheet in a session with a hint to load
  the `ui-design` skill; the retried edit passes, and the hook stays quiet for
  the rest of the session or once the transcript shows the skill loaded. The
  `dev` and `review` agents preload the skill. `UIDESIGN_NUDGE=0` disables.
  Corpus: `python3 tests/test_nudge_ui_design.py`.
- The `deploy` skill writes to production, so its write steps are named scripts
  under `skills/deploy/scripts/` with validated arguments, never inline remote
  commands: that is one permission decision instead of a fresh judgement call
  every deploy. Nothing there runs before the skill has shown its plan, and Claude
  cannot grant itself the permission entry — it composes it and you paste it.
- The deploy skill merges the PR itself, under a **deploy lock** on the box
  (`prod-deploy-lock.sh`: an atomic `mkdir` of `<prod project dir>/.deploy-lock`
  with holder, PR and time inside). Several developers deploying from their own
  clones used to learn of each other's deploys from a chat message; the lock is
  the machine check — taken before the merge, released after the result, kept
  raised (`state=failed`) when the deploy broke prod, and never broken by the
  skill on its own. `prod-deploy-modules.sh` refuses to run without it.
  Corpus: `python3 tests/test_prod_deploy_lock.py`.
- `nudge-kb-truncation.py` (PreToolUse) refuses a Bash command that
  reads kb through a truncating filter: `head`, `tail`, `cut -c`, a `sed -n` range, an
  `awk NR` filter, `grep -m`, `less`. Unlike the find-code nudge it has no session budget
  and re-running does not make it pass, because a dropped sentence leaves no trace. Read
  the record whole, one field of it whole (`kb show <ref> --field body`), or send it to a
  file; `kb log` is exempt as a journal; `# truncation-ok` in the command is the deliberate escape. `KB_TRUNCATION_GUARD=0`
  disables it. Corpus: `python3 tests/test_kb_truncation_nudge.py`.
- `guard-kb-task.py` (PreToolUse) refuses `kb add` of a task (no
  `--kind`, or `--kind task`) unless the command carries `# user-picked-kb`. Work outside the
  task at hand is asked about first, per item: here, a kb task, a ticket, or skip. Filing
  every finding unasked cost 65 archived tasks in one day (2026-10-28), 22 from a single
  session's sweep of review findings. Memory records (`--kind note|howto|feedback|reference|decision`)
  and `--once` notices pass; `$(…)`, backticks, chains and heredoc bodies are parsed, and
  unbalanced quotes are judged on the raw text rather than let through. `KB_TASK_GUARD=0`
  disables it. Corpus: `python3 tests/test_guard_kb_task.py`.
- With `use_entire`, every session pushes a checkpoint, so `refs/entire/*` and the loose-object
  count climb until any git command trips `gc.auto` and an unbounded `git repack` runs inside
  whatever process made that call — measured at 1325 refs and 76,636 loose objects: 16 GB RSS,
  ~600 % CPU, an OOM-killed editor, and a repack that restarts from scratch on the next launch.
  The generated README carries the caps and the capped `systemd-run` pack under
  [Entire and git auto-gc](../template/README.md.jinja).
- A worktree session's `odoo.conf` is written by `wt-start.sh`, not by `create-odoo-config`,
  so it follows the answers on its own: `queue_job` in `server_wide_modules` and its channels,
  `gevent_port` from Odoo 17 (`longpolling_port` on 16), the database role
  from `db_user` / `db_password`. Reports read the `report.url` system parameter, not any
  config option, so `wt-start` pins it to the session's own `http://127.0.0.1:<port>`; without
  it a session on a restored production dump renders reports against the dump's
  `web.base.url`, i.e. production. Corpus: `python3 tests/test_wt_start_conf.py` (needs
  jinja2), which CI runs once per push in its `wt-scripts` job.
- A new `revision:` in `addons.yaml` moves nothing on disk: the shared checkouts under `src/`,
  which every worktree env links, move only with `nix run .#update-repos`. `wt-start.sh` refuses
  a new env on a checkout off its pin (exit 3; `WT_SKIP_PIN_CHECK=1` goes on), warns of a
  pinned repo not cloned, and `wt-list.sh` names both after its table.
- A flake app runs from a store copy, so it cannot see which checkout its flake came from, and the
  `nix/scripts` apps write into the directory they are run in: `nix run <kaertech checkout>#setup-ssh-access`
  run from the ariel checkout put Kaertech's ssh hosts and a key pair into ariel (2026-12-03). Every
  app that writes there (setup-dev and the scripts it chains, setup-test, kb-setup, download-backup,
  bootstrap-deps, create-backup-timer, ...) first checks that the `project_name` in the directory's
  `.copier-answers.yml` is its own, and refuses in one line otherwise; kb-setup checks the git root,
  so it still runs from a subdirectory. The guard is one macro, `includes/checkout-guard.sh.jinja`,
  outside `template/` and rendered inline into each script: a new app that writes into its
  directory imports it before its first write, or joins the read-only list in the corpus. A test
  that renders such a script needs `loader=jinja2.FileSystemLoader(".")`, run from the repo root.
  Corpus: `python3 tests/test_checkout_guard.py` (needs jinja2).
