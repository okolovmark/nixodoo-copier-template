# Developer tools come from the template repository, the project's flake carries Odoo

Status: accepted (the maintainer, 2026-12-09, in the review of #207)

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
  puts that command right after the Nix installation, so whoever clones a project later never
  needs the template itself. Each tool is also a package of its own.
- **The project's flake carries Odoo** and what runs it: `odoo`, python, the Postgres client,
  the session-env browser, and `ruff`, which the project's own hooks run from that profile.
- **git stays on the system** (2.31 or later): it clones the template and the project before
  any profile exists. `update-repos` brings its own.
- **`bootstrap-deps` and copier's first task lock with the uv on PATH**, the profile's; the
  profile's copier puts that uv first for its tasks.

Pins: nixos-26.05 for everything but two tools whose stable versions are unusable, Claude Code
(nixos-26.05 stays at 2.1.223) from `github:sadjow/claude-code-nix`, and entire (0.6.2 there)
from its own 0.11.5 release archives, `git-remote-entire` included, by the hashes in the
release's `checksums.txt`.

## Considered options

- **The tools in each project's `dev-server` profile.** Rejected: installed once per project,
  and off PATH for a project with `service_suffix`.
- **Claude Code and entire left to each machine** (the vendor installers). Rejected by the
  maintainer: the README would keep install steps the profile can take over.
- **entire built from source** (`buildGoModule` over nixos-26.05's 0.6.2 recipe). Rejected:
  it ships `entire` alone, and the release archive is the artifact the README verified.

## Consequences

- A tool's version moves only when this repository's `flake.lock` moves and the developer runs
  `nix profile upgrade nixodoo-tools`. Claude Code releases most days; its lock needs bumping
  more often than the rest.
- The profile's bin usually comes first on PATH, so it shadows a `claude`, `gh` or `entire` a
  developer manages elsewhere (NixOS, home-manager), with whatever their wrapper adds. They
  install the other packages one by one instead.
- A project generated before this decision has uv, git, ccze and pre-commit in its `dev-server`
  profile. Upgrade that profile (`nix profile upgrade dev-server`, after `copier update`) before
  adding `nixodoo-tools`, or the two clash on `bin/uv` in the same profile.
