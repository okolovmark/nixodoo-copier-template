---
state: accepted
date: 2026-12-09
areas: [tooling]
---
# Developer tools come from the template repository, the project's flake carries Odoo

Status: accepted (the maintainer, 2026-12-09, in the review of #207); Claude Code left out of the
profile later in the same review, 2026-12-10; the session browser moved out of the project's flake
into a package of this one, the maintainer, 2026-12-10; the install steps moved from the generated
README to [docs/prerequisites.md](../prerequisites.md), the maintainer, 2026-12-28

A developer runs tools beside a generated project that Odoo itself never needs: uv and uvx,
copier, node, npm and npx, gh, pre-commit, ccze, Claude Code and entire. The README had them
installed by hand (curl pipes, nvm, a release download), one version per machine, and uv on a
nixos-25.05 main pin was too old to read `[tool.uv]`. Putting them in the project's
`dev-server` profile pinned them, but two projects on one machine (a second one runs with
`service_suffix`) then installed each tool twice, at two versions, and one of them is not on
PATH.

The maintainer chose one profile for every project on the machine, built by this repository's
own flake:

- **`nixodoo-tools`**, installed once with
  `nix profile add github:okolovmark/nixodoo-copier-template#nixodoo-tools`. A generated README
  carries that command and links [the prerequisites](../prerequisites.md) for the rest, so the steps
  are written once, in this repository, not in every project. Each tool is also a package of its own.
- **The project's flake carries Odoo** and what runs it: `odoo`, python, the Postgres client,
  and `ruff`, which the project's own hooks run from that profile.
- **The session browser is a second package of this flake**, `session-browser`, outside
  `nixodoo-tools`: the pinned playwright-cli, its node, Playwright's recording ffmpeg and an
  ffmpeg for the mp4, which worktree-env's `wt-browser.sh` drives, and Mailpit, the mailbox
  `wt-mail.sh` runs once per machine for every session env's mail. Only a project with worktree
  envs uses it, so the tools profile does not carry it; installed once per machine, it serves
  every such project instead of being built into each one's `dev-server`.
- **git stays on the system** (2.31 or later): it clones the template and the project before
  any profile exists. `update-repos` brings its own.
- **`bootstrap-deps` and copier's first task lock with the uv on PATH**, the profile's; the
  profile's copier puts that uv first for its tasks.
- **Claude Code stays out of it**: Anthropic's installer keeps it current, and its version
  decides nothing a project commits.

Pins: nixos-26.05 for everything but entire, which stays at 0.6.2 there: it comes from its own
0.13.6 release archives, `git-remote-entire` included, by the hashes in the release's
`checksums.txt`. node is that release's `nodejs_26`, the LTS line since 2026-10-28, not its
default `nodejs` (24).

## Considered options

- **The tools in each project's `dev-server` profile.** Rejected: installed once per project,
  and off PATH for a project with `service_suffix`.
- **entire left to each machine** (a release download in the README). Rejected by the
  maintainer: the README would keep install steps the profile can take over.
- **Claude Code in the profile**, from `github:sadjow/claude-code-nix` (nixos-26.05 stays at
  2.1.223). Built, then dropped in the review: its wrapper sets `DISABLE_AUTOUPDATER=1`, so
  everyone would run the version in this repository's `flake.lock` until it moves, for a tool
  that releases most days. It also brought a third-party flake and a second nixpkgs into the lock.
- **entire built from source** (`buildGoModule` over nixos-26.05's 0.6.2 recipe). Rejected:
  it ships `entire` alone, and the release archive is the artifact the README verified.
- **The session browser in each project's `dev-server`**, pinned by the project's own
  `nix/playwright-cli/package-lock.json` (how it shipped until v0.128.0). Dropped by the
  maintainer: every project on the machine built and installed it again.
- **The session browser inside `nixodoo-tools`.** Rejected: every developer would install it,
  and only projects with worktree envs drive it.

## Consequences

- A tool's version moves only when this repository's `flake.lock` moves and the developer runs
  `nix profile upgrade --refresh nixodoo-tools`; without `--refresh` Nix may reuse the commit it
  fetched last.
- The profile's bin comes before the system's directories, so its tools take over from copies
  installed there, with how those are set up. The prerequisites offer the single packages for
  keeping them.
- `~/.local/bin` comes before the profile (Ubuntu's default `~/.profile`, uv's installer). A uv or
  entire there, where earlier READMEs installed both, keeps running instead of the profile's, and
  `bootstrap-deps` locks with that uv, until it is removed.
- A project generated before this decision has uv, git, ccze and pre-commit in its `dev-server`
  profile. Upgrade that profile (`nix profile upgrade dev-server`, after `copier update`) before
  adding `nixodoo-tools`, or the two clash on `bin/uv` in the same profile; then clear the copies
  in `~/.local/bin`. The generated README lists the steps (Updating From The Template).
- `wt-browser.sh` comes with the template version a project is on, the session browser with
  this repository's `main` when it was installed or upgraded. A pin move that changes a command
  the script calls has to keep the old call working until the projects have updated. The script
  looks in the default profile first, then in a dev profile built before v0.128.0.
- A project's `dev-server` built before v0.128.0 still carries the browser. Upgrade it before
  adding `session-browser` to the same profile, or the two clash on `bin/playwright-cli`.
