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
    out = subprocess.run(["bash", "-c", f'source "{common}"; echo "$ODOO_PROFILE|$(command -v psql)|$PSQL"'],
                         capture_output=True, text=True,
                         env={**os.environ, "HOME": str(home), "ACME_DIR": str(proj)})
    return out.returncode, (out.stdout + out.stderr).strip()


print("wt-common.sh profile")
with tempfile.TemporaryDirectory() as tmp:
    home, proj = pathlib.Path(tmp, "home"), pathlib.Path(tmp, "proj")
    dev, server = home / ".local/state/nix/profiles/acme-odoo-16/bin", home / ".nix-profile/bin"
    write_exe(server / "odoo", "#!/bin/sh\n")
    write_exe(server / "psql", "#!/bin/sh\n")
    code, view = common_view(home, proj)
    check("a server with no dev profile runs the server profile's odoo and psql",
          view == f"{server.parent}|{server}/psql|psql -X -h localhost -p 16432 -U odoo", view)
    write_exe(dev / "odoo", "#!/bin/sh\n")
    write_exe(dev / "psql", "#!/bin/sh\n")
    code, view = common_view(home, proj)
    check("a developer machine runs the dev profile's, first on PATH",
          view.startswith(f"{dev.parent}|{dev}/psql|"), view)
    units = home / ".config/systemd/user"
    units.mkdir(parents=True)
    (units / "odoo-wt@.service").write_text("[Service]\nEnvironment=OTHER_DIR=/elsewhere\n")
    check("another project's old session unit does not stop the scripts", common_view(home, proj)[0] == 0)
    (units / "odoo-wt@.service").write_text(f"[Service]\nEnvironment=ACME_DIR={proj}\n")
    code, view = common_view(home, proj)
    check("this project's old session unit stops them until the move (exit 6)",
          code == 6 and "migrate-dev-suffix" in view, view)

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
                      '[ ! -e "$HOME/fail-once" ] || { rm "$HOME/fail-once"; exit 1; }\n'
                      'touch "$HOME/.config/systemd/user/postgres-acme.service" '
                      '"$HOME/.config/systemd/user/postgres-acme-log-cap.timer"\n',
    "create-systemd-service": '#!/usr/bin/env bash\necho "create-systemd-service $UNIT_SUFFIX $NIX_PROFILE_REL" >> "$HOME/log"\n'
                              'd="$HOME/.config/systemd/user"; touch "$d/odoo$UNIT_SUFFIX.service" '
                              '"$d/odoo$UNIT_SUFFIX-logrotate.service" "$d/odoo$UNIT_SUFFIX-logrotate.timer"\n',
    "create-nginx-service": '#!/usr/bin/env bash\necho "create-nginx-service $UNIT_SUFFIX" >> "$HOME/log"\n'
                            'touch "$HOME/.config/systemd/user/nginx$UNIT_SUFFIX.service"\n',
}


def migrate_box(tmp, dev_machine=True, worktrees=True, elements=("dev-server", "kb")):
    home, proj, bin_ = tmp / "home", tmp / "proj", tmp / "bin"
    units = home / ".config/systemd/user"
    units.mkdir(parents=True)
    (home / "state").mkdir()
    for name, text in STUBS.items():
        write_exe(bin_ / name, text)
    write_exe(proj / ".claude/skills/worktree-env/scripts/wt-bootstrap.sh",
              '#!/usr/bin/env bash\necho "wt-bootstrap ${WT_MIGRATING:-}" >> "$HOME/log"\n'
              'touch "$HOME/.config/systemd/user/odoo-acme-wt@.service"\n')
    (proj / ".copier-answers.yml").write_text("project_name: acme-odoo-16\n")
    (proj / "odools.toml").write_text('python_path = "${userHome}/.nix-profile/bin/python3"\n')
    if worktrees:
        (units / "odoo-wt@.service").touch()
        for slug in ("one", "two"):
            (home / f"state/odoo-wt@{slug}.service.active").touch()
    else:
        for unit in ("odoo.service", "nginx.service", "odoo-logrotate.service", "odoo-logrotate.timer"):
            (units / unit).touch()
        for flag in ("odoo.service.active", "odoo.service.enabled", "nginx.service.active", "nginx.service.enabled",
                     "odoo-logrotate.timer.enabled"):
            (home / "state" / flag).touch()
    if dev_machine:
        old = home / ".nix-profile"
        (old / "bin").mkdir(parents=True)
        (old / "manifest.json").touch()
        (old / "manifest").write_text("".join(f"{e}\n" for e in elements))
        write_exe(old / "bin/odoo", "#!/bin/sh\n")
        for unit in ("postgres.service", "postgres-log-cap.service", "postgres-log-cap.timer"):
            (units / unit).touch()
        for flag in ("postgres.service.active", "postgres.service.enabled", "postgres-log-cap.timer.active"):
            (home / "state" / flag).touch()
    script = tmp / "migrate.sh"
    script.write_text(ENV.from_string(MIGRATE.read_text()).render(**answers(dev_in_worktrees=worktrees)))
    return home, proj, bin_, script


def states(home):
    return {p.name for p in (home / "state").iterdir()}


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
    boot = next((i for i, l in enumerate(log) if l == "wt-bootstrap 1"), None)
    remove = next((i for i, l in enumerate(log) if l == f"nix profile remove --profile {home}/.nix-profile dev-server"), None)
    check("installs into the project profile before the units are written, removes from the old one last",
          None not in (add, boot, remove) and add < boot < remove, "\n".join(log))
    stop_one = log.index("systemctl --user stop odoo-wt@one.service") if "systemctl --user stop odoo-wt@one.service" in log else None
    pg_stop = log.index("systemctl --user stop postgres.service") if "systemctl --user stop postgres.service" in log else None
    check("sessions stop before the cluster does", None not in (stop_one, pg_stop) and stop_one < pg_stop, "\n".join(log))
    state = states(home)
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
    state = states(home)
    check("only the sessions are renamed",
          {"odoo-acme-wt@one.service.active", "odoo-acme-wt@two.service.active"} == state, sorted(state))

print("migrate-dev-suffix: a long profile list")
with tempfile.TemporaryDirectory() as tmp:
    elements = ["dev-server"] + [f"tool-{i:03d}-with-a-long-name-to-fill-the-pipe" for i in range(200)]
    home, proj, bin_, script = migrate_box(pathlib.Path(tmp), elements=elements)
    code, out, log = run(home, proj, bin_, script)
    check("dev-server is found in a list longer than a pipe buffer",
          code == 0 and any(l.startswith("nix profile add --profile") for l in log), out)

print("migrate-dev-suffix: odools.toml")
with tempfile.TemporaryDirectory() as tmp:
    home, proj, bin_, script = migrate_box(pathlib.Path(tmp))
    run(home, proj, bin_, script)
    check("python_path names the project profile",
          (proj / "odools.toml").read_text().strip()
          == 'python_path = "${userHome}/.local/state/nix/profiles/acme-odoo-16/bin/python3"',
          (proj / "odools.toml").read_text())

print("migrate-dev-suffix: a run that failed halfway")
with tempfile.TemporaryDirectory() as tmp:
    home, proj, bin_, script = migrate_box(pathlib.Path(tmp))
    (home / "fail-once").touch()
    code, out, log = run(home, proj, bin_, script)
    check("the first run stops at the cluster", code != 0, out)
    code, out, log = run(home, proj, bin_, script)
    check("the second run finishes it: cluster and sessions run under the new names",
          code == 0 and {"postgres-acme.service.active", "odoo-acme-wt@one.service.active",
                         "odoo-acme-wt@two.service.active"} <= states(home), out + str(sorted(states(home))))
    check("and leaves no state file", not (home / ".local/state/migrate-dev-suffix/acme-odoo-16").exists())

print("migrate-dev-suffix without session envs, on a developer machine")
with tempfile.TemporaryDirectory() as tmp:
    home, proj, bin_, script = migrate_box(pathlib.Path(tmp), worktrees=False)
    code, out, log = run(home, proj, bin_, script)
    check("exits 0", code == 0, out)
    stop_odoo = log.index("systemctl --user stop odoo.service") if "systemctl --user stop odoo.service" in log else None
    pg_stop = log.index("systemctl --user stop postgres.service") if "systemctl --user stop postgres.service" in log else None
    check("the main Odoo stops before the cluster", None not in (stop_odoo, pg_stop) and stop_odoo < pg_stop, "\n".join(log))
    check("the units are written with the developer names and profile",
          "create-systemd-service -acme .local/state/nix/profiles/acme-odoo-16" in log, "\n".join(log))
    s = states(home)
    check("odoo, nginx run and are enabled as before; the timer is enabled, not started",
          {"odoo-acme.service.active", "odoo-acme.service.enabled", "nginx-acme.service.active",
           "nginx-acme.service.enabled", "odoo-acme-logrotate.timer.enabled"} <= s
          and "odoo-acme-logrotate.timer.active" not in s, sorted(s))

print("migrate-dev-suffix without session envs, on a server")
with tempfile.TemporaryDirectory() as tmp:
    home, proj, bin_, script = migrate_box(pathlib.Path(tmp), dev_machine=False, worktrees=False)
    before = states(home)
    code, out, log = run(home, proj, bin_, script)
    check("touches none of the server's units", code == 0 and states(home) == before
          and (home / ".config/systemd/user/odoo.service").exists()
          and not any(l.startswith(("create-", "setup-postgres", "nix profile add")) for l in log),
          out + "\n".join(log))

print("a dev_service_suffix another project's units hold")
with tempfile.TemporaryDirectory() as tmp:
    tmp = pathlib.Path(tmp)
    home, proj, other = tmp / "home", tmp / "acme", tmp / "acme-19"
    units = home / ".config/systemd/user"
    units.mkdir(parents=True)
    (other / ".copier-answers.yml").parent.mkdir(parents=True)
    (other / ".copier-answers.yml").write_text("project_name: acme-odoo-19\n")
    (proj / ".copier-answers.yml").parent.mkdir(parents=True)
    (proj / ".copier-answers.yml").write_text("project_name: acme-odoo-16\n")
    (proj / ".postgres").mkdir()
    (proj / ".postgres/postgresql.conf").write_text("")
    (units / "postgres-acme.service").write_text(f"[Service]\nEnvironment=PGDATA={other}/.postgres\n")
    (units / "odoo-acme-wt@.service").write_text(f"[Service]\nEnvironment=ACME19_DIR={other}\n")
    env = {**os.environ, "HOME": str(home), "ACME_DIR": str(proj)}
    script = tmp / "setup-postgres.sh"
    script.write_text(ENV.from_string((ROOT / "template/nix/scripts/setup-postgres.sh.jinja").read_text())
                      .render(**answers()))
    r = subprocess.run(["bash", str(script)], cwd=proj, capture_output=True, text=True, env=env)
    check("setup-postgres refuses to take over another project's cluster unit",
          r.returncode == 1 and "acme-odoo-19" in r.stderr
          and f"PGDATA={other}/.postgres" in (units / "postgres-acme.service").read_text(), r.stdout + r.stderr)
    scripts = proj / "scripts"
    scripts.mkdir()
    for name in ("wt-common.sh", "wt-bootstrap.sh"):
        (scripts / name).write_text(ENV.from_string((WT / f"{name}.jinja").read_text()).render(**answers()))
    # the session unit runs the main checkout's cron guard
    (proj / ".claude/skills/worktree-env/scripts").mkdir(parents=True, exist_ok=True)
    (proj / ".claude/skills/worktree-env/scripts/wt-crons.sh").write_text("")
    r = subprocess.run(["bash", str(scripts / "wt-bootstrap.sh")], capture_output=True, text=True, env=env)
    check("wt-bootstrap refuses to take over another project's session unit",
          r.returncode == 1 and "acme-odoo-19" in r.stderr
          and str(other) in (units / "odoo-acme-wt@.service").read_text(), r.stdout + r.stderr)
    (units / "odoo-acme-wt@.service").write_text(f"[Service]\nEnvironment=ACME_DIR={tmp}/moved-away\n")
    r = subprocess.run(["bash", str(scripts / "wt-bootstrap.sh")], capture_output=True, text=True, env=env)
    check("a unit naming a folder that is gone (this project moved) is rewritten",
          r.returncode == 0 and str(proj) in (units / "odoo-acme-wt@.service").read_text(), r.stdout + r.stderr)

print("wt-seed-dump.sh")
with tempfile.TemporaryDirectory() as tmp:
    tmp = pathlib.Path(tmp)
    home, proj = tmp / "home", tmp / "proj"
    dev = home / ".local/state/nix/profiles/acme-odoo-16/bin"
    write_exe(dev / "odoo", "#!/bin/sh\n")
    write_exe(dev / "psql", '#!/bin/sh\ncase "$*" in *wt_gone*) ;; *) echo 1 ;; esac\n')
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
    (proj / ".worktrees/_env/gone").mkdir(parents=True)
    (proj / ".worktrees/_env/gone/vanilla").touch()
    (proj / ".worktrees/_env/gone/db").write_text("wt_gone\n")
    code, out = seed("gone")
    check("an env whose database is gone is refused", code == 1 and "does not exist" in out, out)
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
