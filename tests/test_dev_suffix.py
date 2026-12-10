#!/usr/bin/env python3
"""A developer machine runs its own unit names and nix profile, never the server's.

- dev_service_suffix: never empty; its default is service_suffix, else '-' and the first word of
  project_name.
- wt-common.sh: sessions run odoo (and psql, pg_restore) from the dev profile, and from the server
  profile on a shared test server that has no dev profile.
- migrate-dev-suffix: moves a machine set up with the server's names onto the developer ones, in
  an order that never leaves a unit pointing at a missing odoo, and changes nothing on a second run.
  systemctl and nix are stubs that keep the unit files and profiles in a scratch HOME and log
  every call.

Usage: uv run --no-project --with jinja2 --with pyyaml python tests/test_dev_suffix.py
"""

import os
import pathlib
import re
import subprocess
import sys
import tempfile

import jinja2
import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
os.chdir(ROOT)
WT = ROOT / ("template/{% if use_agent_layer %}.claude{% endif %}/skills"
             "/{% if custom_repo_name %}worktree-env{% endif %}/scripts")
MIGRATE = ROOT / "template/nix/scripts/migrate-dev-suffix.sh.jinja"
ENV = jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True,
                         loader=jinja2.FileSystemLoader("."))
ENV.filters["regex_search"] = lambda value, pattern: re.search(pattern, value)   # copier's filter

failures = []


def check(what, cond, detail=""):
    print(f"  {'ok  ' if cond else 'FAIL'} {what}")
    if not cond:
        failures.append(what)
        if detail:
            print(f"       {detail}")


def answers(**over):
    base = dict(project_name="acme-odoo-16", project_dir_var="ACME_DIR", service_suffix="",
                odoo_version="16.0", odoo_major="16", custom_repo_name="acme-addons", module_prefix="acme",
                db_user="odoo", db_password="odoo", postgres_port=16432, backup_s3_bucket="",
                dev_in_worktrees=True, prod_db_name="odoo")
    base.update(over)
    base.setdefault("dev_service_suffix", default_of("dev_service_suffix", base))
    for key in ("nix_profile_rel", "dev_nix_profile_rel"):
        base.setdefault(key, default_of(key, base))
    return base


COPIER = yaml.safe_load((ROOT / "copier.yml").read_text())


def default_of(question, values):
    return ENV.from_string(COPIER[question]["default"]).render(**values)


def validator_of(question, values):
    return ENV.from_string(COPIER[question]["validator"]).render(**values).strip()


print("dev_service_suffix")
check("default from the project name when service_suffix is empty",
      default_of("dev_service_suffix", dict(project_name="acme-odoo-16", service_suffix="")) == "-acme")
check("default is service_suffix when there is one",
      default_of("dev_service_suffix", dict(project_name="shop-odoo-20", service_suffix="-shop")) == "-shop")
check("an empty answer is refused", validator_of("dev_service_suffix", dict(dev_service_suffix="")) != "")
check("-acme passes", validator_of("dev_service_suffix", dict(dev_service_suffix="-acme")) == "")
check("the dev profile is the project's own",
      default_of("dev_nix_profile_rel", dict(project_name="acme-odoo-16")) == ".local/state/nix/profiles/acme-odoo-16")


def write_exe(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)


def common_view(home, proj):
    (proj / "scripts").mkdir(parents=True, exist_ok=True)
    common = proj / "scripts/wt-common.sh"
    common.write_text(ENV.from_string((WT / "wt-common.sh.jinja").read_text()).render(**answers()))
    out = subprocess.run(["bash", "-c", f'source "{common}"; echo "$ODOO_PROFILE|$PSQL"'],
                         capture_output=True, text=True, env={**os.environ, "HOME": str(home), "ACME_DIR": str(proj)})
    return out.stdout.strip()


print("wt-common.sh profile")
with tempfile.TemporaryDirectory() as tmp:
    home, proj = pathlib.Path(tmp, "home"), pathlib.Path(tmp, "proj")
    dev, server = home / ".local/state/nix/profiles/acme-odoo-16/bin", home / ".nix-profile/bin"
    write_exe(server / "odoo", "#!/bin/sh\n")
    write_exe(server / "psql", "#!/bin/sh\n")
    view = common_view(home, proj)
    check("a server with no dev profile runs the server profile's odoo and psql",
          view == f"{server.parent}|{server}/psql -X -h localhost -p 16432 -U odoo", view)
    write_exe(dev / "odoo", "#!/bin/sh\n")
    write_exe(dev / "psql", "#!/bin/sh\n")
    view = common_view(home, proj)
    check("a developer machine runs the dev profile's", view.startswith(f"{dev.parent}|{dev}/psql -X"), view)

STUBS = {
    # unit state lives in $HOME/state/<unit>.{active,enabled}; unit files in ~/.config/systemd/user
    "systemctl": r'''#!/usr/bin/env bash
echo "systemctl $*" >> "$HOME/log"
[ "$1" = --user ] && shift
q=""; [ "$1" = -q ] && { q=1; shift; }
st="$HOME/state"; mkdir -p "$st"
case "$1" in
  is-active) [ -e "$st/$2.active" ] || exit 3; [ -n "$q" ] || echo active ;;
  is-enabled) [ -e "$st/$2.enabled" ] || { [ -n "$q" ] || echo disabled; exit 1; }; [ -n "$q" ] || echo enabled ;;
  start) shift; for u in "$@"; do touch "$st/$u.active"; done ;;
  stop) shift; for u in "$@"; do rm -f "$st/$u.active"; done ;;
  enable) shift; for u in "$@"; do touch "$st/$u.enabled"; done ;;
  disable) shift; for u in "$@"; do rm -f "$st/$u.enabled"; done ;;
  list-units) pat="${@: -1}"; for f in "$st"/*.active; do [ -e "$f" ] || continue; u="$(basename "$f" .active)";
              [[ "$u" == $pat ]] && echo "$u loaded active running x"; done ;;
esac
exit 0
''',
    # profiles are folders under HOME holding a `manifest` list of element names
    "nix": r'''#!/usr/bin/env bash
echo "nix $*" >> "$HOME/log"
[ "$1 $2" = "profile list" ] || [ "$1 $2" = "profile add" ] || [ "$1 $2" = "profile remove" ] || exit 1
op="$2"; shift 2; [ "$1" = --profile ] && { prof="$2"; shift 2; }
case "$op" in
  list) [ -f "$prof/manifest" ] && while read -r n; do printf 'Name:               \e[1m%s\e[0m\n\n' "$n"; done < "$prof/manifest" ;;
  add) mkdir -p "$prof/bin"; touch "$prof/manifest.json"; echo dev-server >> "$prof/manifest"
       printf '#!/bin/sh\n' > "$prof/bin/odoo"; chmod +x "$prof/bin/odoo" ;;
  remove) grep -vx "$1" "$prof/manifest" > "$prof/m" || true; mv "$prof/m" "$prof/manifest"; rm -f "$prof/bin/odoo" ;;
esac
''',
    "setup-postgres": '#!/usr/bin/env bash\necho "setup-postgres" >> "$HOME/log"\n'
                      'touch "$HOME/.config/systemd/user/postgres-acme.service" '
                      '"$HOME/.config/systemd/user/postgres-acme-log-cap.timer"\n',
}


def migrate_box(tmp, dev_machine=True):
    home, proj, bin_ = tmp / "home", tmp / "proj", tmp / "bin"
    units = home / ".config/systemd/user"
    units.mkdir(parents=True)
    (home / "state").mkdir()
    for name, text in STUBS.items():
        write_exe(bin_ / name, text)
    write_exe(proj / ".claude/skills/worktree-env/scripts/wt-bootstrap.sh",
              '#!/usr/bin/env bash\necho wt-bootstrap >> "$HOME/log"\ntouch "$HOME/.config/systemd/user/odoo-acme-wt@.service"\n')
    (proj / ".copier-answers.yml").write_text("project_name: acme-odoo-16\n")
    (units / "odoo-wt@.service").touch()
    for slug in ("one", "two"):
        (home / f"state/odoo-wt@{slug}.service.active").touch()
    if dev_machine:
        old = home / ".nix-profile"
        (old / "bin").mkdir(parents=True)
        (old / "manifest.json").touch()
        (old / "manifest").write_text("dev-server\nkb\n")
        write_exe(old / "bin/odoo", "#!/bin/sh\n")
        for unit in ("postgres.service", "postgres-log-cap.service", "postgres-log-cap.timer"):
            (units / unit).touch()
        for flag in ("postgres.service.active", "postgres.service.enabled", "postgres-log-cap.timer.active"):
            (home / "state" / flag).touch()
    script = tmp / "migrate.sh"
    script.write_text(ENV.from_string(MIGRATE.read_text()).render(**answers()))
    return home, proj, bin_, script


def run(home, proj, bin_, script):
    (home / "log").write_text("")
    env = {"HOME": str(home), "PATH": f"{bin_}:/usr/bin:/bin"}
    out = subprocess.run(["bash", str(script)], cwd=proj, capture_output=True, text=True, env=env)
    return out.returncode, out.stdout + out.stderr, (home / "log").read_text().splitlines()


print("migrate-dev-suffix on a developer machine")
with tempfile.TemporaryDirectory() as tmp:
    home, proj, bin_, script = migrate_box(pathlib.Path(tmp))
    code, out, log = run(home, proj, bin_, script)
    check("exits 0", code == 0, out)
    new_prof = str(home / ".local/state/nix/profiles/acme-odoo-16")
    add = next((i for i, l in enumerate(log) if l == f"nix profile add --profile {new_prof} .#dev-server"), None)
    boot = next((i for i, l in enumerate(log) if l == "wt-bootstrap"), None)
    remove = next((i for i, l in enumerate(log) if l == f"nix profile remove --profile {home}/.nix-profile dev-server"), None)
    check("installs into the project profile before the units are written, removes from the old one last",
          None not in (add, boot, remove) and add < boot < remove, "\n".join(log))
    stop_one = log.index("systemctl --user stop odoo-wt@one.service") if "systemctl --user stop odoo-wt@one.service" in log else None
    pg_stop = log.index("systemctl --user stop postgres.service") if "systemctl --user stop postgres.service" in log else None
    check("sessions stop before the cluster does", None not in (stop_one, pg_stop) and stop_one < pg_stop, "\n".join(log))
    state = {p.name for p in (home / "state").iterdir()}
    check("postgres-acme.service runs and is enabled",
          {"postgres-acme.service.active", "postgres-acme.service.enabled"} <= state, sorted(state))
    check("the sessions run again under the new name",
          {"odoo-acme-wt@one.service.active", "odoo-acme-wt@two.service.active"} <= state, sorted(state))
    check("no old unit is left", not any(n.startswith(("postgres.service", "odoo-wt@")) for n in state)
          and not (home / ".config/systemd/user/odoo-wt@.service").exists()
          and not (home / ".config/systemd/user/postgres.service").exists(), sorted(state))
    check("kb stays in the default profile", (home / ".nix-profile/manifest").read_text().split() == ["kb"])
    code, out, log = run(home, proj, bin_, script)
    check("a second run changes nothing", code == 0 and "Nothing to do" in out
          and not any(l.startswith(("nix profile add", "nix profile remove", "systemctl --user stop", "setup-postgres"))
                      for l in log), out + "\n".join(log))

print("migrate-dev-suffix on a shared test server")
with tempfile.TemporaryDirectory() as tmp:
    home, proj, bin_, script = migrate_box(pathlib.Path(tmp), dev_machine=False)
    code, out, log = run(home, proj, bin_, script)
    check("exits 0", code == 0, out)
    check("installs no dev-server and touches no cluster",
          not any(l.startswith(("nix profile add", "nix profile remove", "setup-postgres")) for l in log), "\n".join(log))
    state = {p.name for p in (home / "state").iterdir()}
    check("only the sessions are renamed",
          {"odoo-acme-wt@one.service.active", "odoo-acme-wt@two.service.active"} == state, sorted(state))

print("wt-seed-dump.sh")
with tempfile.TemporaryDirectory() as tmp:
    tmp = pathlib.Path(tmp)
    home, proj = tmp / "home", tmp / "proj"
    dev = home / ".local/state/nix/profiles/acme-odoo-16/bin"
    write_exe(dev / "odoo", "#!/bin/sh\n")
    write_exe(dev / "psql", '#!/bin/sh\necho 1\n')
    write_exe(dev / "pg_dump", '#!/bin/sh\nfor a; do last="$a"; done\n'
              'while [ $# -gt 0 ]; do [ "$1" = -f ] && out="$2"; shift; done\necho "$last" > "$out"\n')
    scripts = proj / "scripts"
    scripts.mkdir(parents=True)
    for name in ("wt-common.sh", "wt-seed-dump.sh"):
        (scripts / name).write_text(ENV.from_string((WT / f"{name}.jinja").read_text()).render(**answers()))
    env = {**os.environ, "HOME": str(home), "ACME_DIR": str(proj)}

    def seed(*args):
        r = subprocess.run(["bash", str(scripts / "wt-seed-dump.sh"), *args], capture_output=True, text=True, env=env)
        return r.returncode, r.stdout + r.stderr

    (proj / ".worktrees/_env/plain").mkdir(parents=True)
    check("an env that is not vanilla is refused", seed("plain")[0] == 1)
    (proj / ".worktrees/_env/van").mkdir(parents=True)
    (proj / ".worktrees/_env/van/vanilla").touch()
    (proj / ".worktrees/_env/van/db").write_text("wt_van\n")
    code, out = seed("van")
    dumps = sorted((proj / "backup").glob("*.dump"))
    check("a vanilla env's DB becomes backup/odoo_<timestamp>.dump",
          code == 0 and len(dumps) == 1 and re.fullmatch(r"odoo_\d{4}-\d\d-\d\d-\d\d-\d\d-\d\d\.dump", dumps[0].name)
          and dumps[0].read_text().strip() == "wt_van", out)
    check("a second seed is refused while backup/ holds a dump", seed("van")[0] == 3)

if failures:
    print(f"\n{len(failures)} check(s) failed")
    sys.exit(1)
print("\nall checks passed")
