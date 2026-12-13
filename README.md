# nixodoo-copier-template

A [Copier](https://copier.readthedocs.io) template that generates a complete Odoo development
environment on Nix flakes: native processes, systemd user services, a project-local PostgreSQL
cluster, and a Python environment locked with uv.

No container, no global install, no `pip` in sight. The same generated project also runs as a test
or production server.

## Quickstart

```bash
nix profile add github:okolovmark/nixodoo-copier-template#nixodoo-tools   # copier, uv and the rest
copier copy --trust gh:okolovmark/nixodoo-copier-template my-odoo-project
cd my-odoo-project

nix run .#create-env          # .env: ports, database credentials
nix run .#update-repos        # clone Odoo and the addon repos, build the symlink farm
nix run .#bootstrap-deps      # import Odoo's requirements.txt into uv.lock
nix profile add .#dev-server  # odoo, psql, ruff and friends into your profile
nix run .#setup-dev           # .env, addon repos, the postgres cluster (+ S3, ssh, editor settings)
systemctl --user enable --now postgres<dev_service_suffix>.service   # e.g. postgres-acme.service
```

Every pipeline run then gets its own worktree env (`wt-start.sh <slug>`): its own Odoo on its own
port and its own restore of the prod dump; a developer machine runs no main Odoo, nginx or
database. The generated `README.md` walks through the test and production flows the same way.

You need [Nix](https://nixos.org/download) with flakes enabled, git 2.31 or later and a systemd
user session. The developer tools come from this repository's own flake: `nixodoo-tools` is one
profile for every generated project on the machine, with copier and the uv its first task locks
with, node, gh, pre-commit, ccze and entire. Each is also a package of its own, for keeping a
copy of a tool you already have (the generated README, Tools). The browser the worktree envs'
`wt-browser.sh` drives is the flake's `session-browser` package, installed once beside it, with
Mailpit, the mailbox every session env on the machine sends its mail to; the demo's voice,
`session-browser-voice`, is built by the first demo recorded.
Claude Code, which keeps itself current, comes from
[Anthropic's installer](https://code.claude.com/docs/en/setup).
Starting from nothing:

```bash
sh <(curl --proto '=https' --tlsv1.2 -L https://nixos.org/nix/install) --daemon
echo 'experimental-features = nix-command flakes' >> ~/.config/nix/nix.conf
sudo systemctl restart nix-daemon
```

## What it generates

- **Odoo 16.0 to 20.0**, the branches of
  [okolovmark/nixodoo-addons](https://github.com/okolovmark/nixodoo-addons) where the task, release
  note and support modules come from, on Python 3.10 to 3.14 and PostgreSQL 13 to 18, chosen at
  generation time; 16.0 and 20.0 are verified end to end, 17.0, 18.0 and 19.0 are rendered and
  flake-checked in CI.
- **Three toolchains** as flake packages: `dev-server`, `test-server`, `prod-server`, the first two
  wrapping `odoo` and the Postgres client tools against this project's cluster; `prod-server`
  carries Odoo alone - no proxy, no database client.
- **Pinned sources**: `repos.yaml` for Odoo, `addons.yaml` for OCA and custom addon repos, pinned by
  branch or commit, with a symlink farm builder.
- **Generated configuration**: `.env`, `odoo.conf` with a random master password, systemd user
  units, a log-rotation timer, and an nginx reverse proxy for test - development runs in worktree
  envs, and production is left to whatever already fronts it.
- **Python dependencies straight from Odoo's own `requirements.txt`**, locked with uv and built with
  uv2nix, so the flake and your shell agree.
- **The full setup, the same in every project**
  ([ADR 0006](docs/adr/0006-every-project-runs-the-full-setup-on-odoo-16-or-20.md)): Claude Code
  integration (`CLAUDE.md`, guard hooks, Odoo skills including semantic code navigation over the
  official language server, a requirements interview, deploy and production-operations runbooks),
  memory in [kb](https://github.com/okolovmark/kb), an addons repo of the project's own developed
  in worktree envs by the development pipeline, tickets in the project's production Odoo on the
  AI-driven task stack with task keys, release notes, the Support item, project member access,
  decision records in Odoo, and OCA `queue_job`.
- **Optional extras**, each behind a question: the Team Dashboard (or OCA `project_timeline`), the
  Timelog timer on 16.0 to 18.0, status posting to Teams, Entire session recording, a local Odoo MCP
  server, S3 backup restore with native neutralization, SSH helpers for the prod and test boxes.

The full inventory, including every skill and agent, is in [docs/features.md](docs/features.md).

## The choices that matter

Copier asks about twenty questions; most have a sensible default derived from your Odoo version.
These are the ones worth a thought:

| Question | Default | Why you might change it |
| --- | --- | --- |
| `odoo_version` | `20.0` | `16.0` to `20.0`; everything else follows from it |
| `custom_repo_pattern` / `custom_repo_name` | required / `<project_name>-addons` | your own addons repo, which every project has |
| `scripts_repo` | `<owner of the addons repo>/<project_name>-scripts` | the private repo of the ticket scripts and their run records, cloned into `scripts/` |
| `odoo_prod_url` | required | the production Odoo the tickets and decision records live in |
| `service_suffix` | empty | set it to run two generated projects on one test or production server |
| `dev_service_suffix` | `service_suffix`, else `-` and the first word of `project_name` | never empty: a developer machine runs each project's own units and nix profile |
| `project_dir_var` | `ODOO<major>_PROJECT_DIR` | same reason, for the project-root variable |
| `status_mcp` | `none` | post work status to Teams |
| `use_team_dashboard` / `task_timeline` | `false` | the Team Dashboard, or OCA `project_timeline`, for planned dates |
| `odoo_mcp_server` | empty | production Odoo through a local MCP server, when the claude.ai connector on the machine serves another company's Odoo |
| `backup_s3_bucket` | empty | restore production dumps locally |
| `prod_ssh_host` / `test_ssh_hosts` | empty | the deploy and prod-ops runbooks |

Every question and its default: [docs/questions.md](docs/questions.md).

## Keeping a project current

```bash
copier update --trust    # copier from the tools profile
```

Template improvements land in the generated project. A few files are yours and are never overwritten
(`odools.toml`, the estimate calibration table); for the rest, resolve conflicts in favour of the
project where you have edited it. Hook arrays in `.claude/settings.json` deserve a second look after
an update: copier can add a second key with the same name, and JSON keeps only the last one.

The profile installed with `nix profile add .#dev-server` (or `test-server` / `prod-server`) stays
at the commit it was installed from. What an update adds to it, a tool or a Python dependency,
reaches it with `nix profile upgrade dev-server` from the updated checkout. The tools profile moves
to what this repository pins now with `nix profile upgrade --refresh nixodoo-tools`: without
`--refresh` Nix may reuse the commit it fetched last. A project updated from a release before
v0.127.0 moves its tools to the profile in a few steps, on each developer machine (the generated
README, Updating From The Template).

## More

- [docs/features.md](docs/features.md) — everything a generated project contains
- [docs/questions.md](docs/questions.md) — every question copier asks
- [docs/notes.md](docs/notes.md) — gotchas worth knowing before they bite
- `nix flake check` shellchecks every generated script; `python3 tests/test_nudge_find_code.py`
  runs the hook regression corpus; `claude plugin test` in a mod's folder runs that mod's tests
  (CI runs every mod a render ships)

## License

MIT
