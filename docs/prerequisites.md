# Prerequisites

What a machine needs before it runs a project generated from this template. Everything here is
installed once per machine and serves every such project; what a project needs of its own is in its
README.

| Machine | Needs |
| --- | --- |
| Developer | git, [Nix](#nix), [the tools](#tools), [the session browser](#session-browser), [Claude Code](#claude-code), [kb](#kb); [VS Code extensions](#vs-code-extensions) if you use VS Code |
| Test or production server | git and [Nix](#nix) |

git 2.31 or later comes from your system (`git --version`), and so does the systemd user session the
services run in.

## Nix

[How Nix works](https://nixos.org/guides/how-nix-works/)

```bash
sh <(curl --proto '=https' --tlsv1.2 -L https://nixos.org/nix/install) --daemon
```

Enable flakes, then restart the daemon:

```bash
mkdir -p ~/.config/nix
echo 'experimental-features = nix-command flakes' >> ~/.config/nix/nix.conf
sudo systemctl restart nix-daemon
```

## Tools

The tools a developer runs beside a project come from one Nix profile: uv and uvx, copier, node, npm
and npx, gh, pre-commit, ccze and entire, one pinned version each. Odoo, ruff and the Postgres client
come with each project's own `dev-server` profile (its README, Quick Setup For Development).

**Normally, install the whole profile:**

```bash
nix profile add github:okolovmark/nixodoo-copier-template#nixodoo-tools
```

`nix profile upgrade --refresh nixodoo-tools` moves every tool in it to the versions the template
pins now. Without `--refresh` Nix may reuse the commit it fetched last and install the same
versions again, with no error.

Where a tool has two copies on PATH, the first one runs: `type -a uv` lists them in that order.
The profile comes before the system's own directories (`/usr/bin`), so its tools take over from
copies installed there. `~/.local/bin` comes before the profile: Ubuntu's default `~/.profile`
puts it in front, and so does uv's installer. A uv or entire there keeps running instead of the
profile's, and `bootstrap-deps` locks with that uv. Unless you keep them on purpose, remove them:

```bash
rm -f ~/.local/bin/{uv,uvx,entire,git-remote-entire}
hash -r
```

**Optionally, install only the tools you lack.** When a tool of the profile takes over from a copy
you already have, what that copy was set up with stops applying: a `gh` wrapped to supply your
login, a `node` version another project of yours needs, a `pre-commit` you configured yourself.
To keep yours, skip the whole profile and install the other tools one by one. Each is a package
of its own (`uv` brings uvx, `node` brings npm and npx); delete the names of the ones you keep:

```bash
nix profile add 'github:okolovmark/nixodoo-copier-template#'{uv,copier,node,gh,pre-commit,ccze,entire}
```

They upgrade by the same names, for example `nix profile upgrade --refresh uv copier node`. On a
machine that has none of these tools yet, the whole profile is the simpler choice.

`npm install -g` cannot write into the profile; give npm a prefix of your own first
(`npm config set prefix ~/.local`).

## Session browser

The browser a project's `wt-browser.sh` drives (the pinned playwright-cli and the ffmpeg it records
with; Chrome is the system's), with Mailpit, the mailbox session envs send their mail to
(`wt-start.sh` runs it as the user unit `mailpit.service`, UI at http://127.0.0.1:8025), is a package
of its own, outside the tools profile:

```bash
nix profile add github:okolovmark/nixodoo-copier-template#session-browser
```

`nix profile upgrade --refresh session-browser` moves it to the version the template pins now.

The demo's voice (every `wt-browser.sh <slug> record` take: Kokoro v1.0 read by sherpa-onnx,
about 370 MB) is a third package, `session-browser-voice`, which `record` builds itself the first
time it runs; nothing to install by hand.

## Claude Code

Claude Code is not in the tools profile: install it as
[Anthropic documents](https://code.claude.com/docs/en/setup), and it keeps itself current. How a
project reaches its production Odoo from Claude Code is in the project's README.

## kb

Claude's persistent memory lives in [kb](https://github.com/okolovmark/kb): records, tasks and one
record per session, on the team's kb server, where every developer writes their own kb and reads the
others'. A project's SessionStart hook opens the session and prints the pinned rules and a one-line
standup count; `kb today` and `kb index` list the rest. kb is user-level: one binary in your Nix
profile and one database on the server for every project.

The server's admin gives you, in person, the handle, a password and a copy of the server's
certificate, `server.crt` (kb's docs/server.md). Then, in each project's checkout:

```bash
nix run .#kb-setup -- --host <server> --user <handle> --sslrootcert server.crt   # the first time on a machine
nix run .#kb-setup                # install kb when missing, run kb-setup, register this checkout
nix run .#kb-setup -- --upgrade   # the same, taking the latest kb first
```

The script installs `github:okolovmark/kb` into your user profile when kb is missing. Then it runs
kb's own `kb-setup`, which connects kb to the server as you (asking for the password the first time)
and puts kb's Claude Code plugin on `CLAUDE_CODE_PLUGIN_DIRS`. Last, it registers the checkout in the
project's kb scope. It is safe to re-run. Until kb is installed and the checkout registered, every
session start says so in one line.

## VS Code extensions

- [Ruff](https://marketplace.visualstudio.com/items?itemName=charliermarsh.ruff)
- [ty](https://marketplace.visualstudio.com/items?itemName=astral-sh.ty)
- [Odoo IDE](https://marketplace.visualstudio.com/items?itemName=trinhanhngoc.vscode-odoo)
- [Python](https://marketplace.visualstudio.com/items?itemName=ms-python.python)
- [Python Debugger](https://marketplace.visualstudio.com/items?itemName=ms-python.debugpy)
- [Claude Code](https://marketplace.visualstudio.com/items?itemName=anthropic.claude-code)
- [GitHub Copilot Chat](https://marketplace.visualstudio.com/items?itemName=GitHub.copilot-chat), optional

## Entire and git auto-gc

Only for a project that records its sessions with [Entire](https://entire.io) (its README says so).
`entire` comes with [the tools](#tools), at the version the projects are verified against
(`entire version`). The `.claude/` hooks call it on every phase and carry on silently when it is
missing, so nothing breaks without it.

Every session pushes a checkpoint, so `refs/entire/*` and the loose-object count grow with use.
Past `gc.auto` (6700 loose objects) any git command fires `git maintenance run --auto`, and on a
tree that size an unbounded `git repack` is heavy enough to take the machine down. Measured on one
project at 1325 `refs/entire/*` and 76,636 loose objects (17 GB of a 19 GB `.git`): 16 GB
RSS and ~600 % CPU, which OOM-killed the editor whose git call had launched it. The repack dies
with the editor, nothing gets packed, and the next editor start repeats it from scratch.

Bound the repack and keep it out of the editor's process tree, in every checkout entire records: the
project's own and the addons repo nested in its `src/`.

```bash
git config maintenance.auto false     # no repack inside an editor's own git call
git config pack.threads 2
git config pack.windowMemory 256m
git config pack.deltaCacheSize 128m
```

That leaves nothing packing automatically, so pack deliberately when the loose count climbs into
the tens of thousands (`git count-objects -v`), capped, as a transient unit that outlives the
editor:

```bash
systemd-run --user --unit="git-gc-$(basename "$PWD")" --collect \
  --property=MemoryMax=8G --property=MemorySwapMax=0 \
  --property=CPUQuota=250% --property=Nice=10 \
  --property=IOSchedulingClass=idle \
  --working-directory="$PWD" \
  "$(command -v git)" gc --no-detach
```

Read the run's real memory off `anon` in the unit's `memory.stat`, which stays below 1 GB under
these limits. `MemoryCurrent` is not that figure: it sits near the cap throughout as mmap'd pack
cache the cgroup reclaims, so `memory.events` counts `max` hits at `oom_kill 0`. The measured
tree above took 28 minutes of wall clock and came out at an 11 GB `.git` — 54 loose objects in
2 packs, `git fsck --connectivity-only` clean, every `refs/entire/*` intact.
