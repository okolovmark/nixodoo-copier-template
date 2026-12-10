#!/usr/bin/env python3
"""Corpus for what the OCA queue_job wiring renders per Odoo version, and the Odoo unit's .odoo.env.

Run from the repo root: python3 tests/test_queue_job_render.py

OCA queue_job lists openupgradelib in its external_dependencies from 19.0 on, and Odoo refuses to
install a module whose external dependency is missing: on 20.0 a project could not install
queue_job. queue_job_cron is not ported to 19.0 and 20.0 (there it is 18.0, installable False),
yet addons.yaml linked it. The Odoo service had no way to receive
a secret such as an API key a module reads from its environment: odoo.service now reads the
project's .odoo.env (optional), which git ignores. Each case renders a file with an answer set
and reads it back. CI runs this file once per push (the queue-job-render job).
"""

import pathlib
import sys
import tomllib

import jinja2
import yaml

TEMPLATE = pathlib.Path("template")
BASE = dict(
    project_name="p", odoo_version="20.0", odoo_major="20", python_version="3.14",
    default_repo_pattern="https://github.com/OCA/{}.git", custom_repo_name="p-addons",
    custom_repo_pattern="git@example.com:acme/{}.git", use_timesheet_systray=False, use_team_dashboard=False,
    service_suffix="", project_dir_var="P_DIR", nix_profile_rel=".nix-profile",
)
CASES = []


def case(fn):
    CASES.append(fn)
    return fn


def render(name, **answers):
    env = jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True,
                             loader=jinja2.FileSystemLoader("."))
    return env.from_string((TEMPLATE / name).read_text()).render(**{**BASE, **answers})


def version(major):
    return dict(odoo_version=f"{major}.0", odoo_major=str(major), python_version="3.12" if major == 20 else "3.10")


def dependencies(**answers):
    return tomllib.loads(render("pyproject.toml.jinja", **answers))["project"]["dependencies"]


def queue_modules(**answers):
    docs = [d for d in yaml.safe_load_all(render("addons.yaml.jinja", **answers)) if d]
    return [m for d in docs for m in d.get("queue", [])]


@case
def openupgradelib_comes_with_queue_job_on_20():
    for major in (16, 20):
        found = "openupgradelib" in dependencies(**version(major))
        assert found == (major == 20), (major, found)


@case
def queue_job_cron_is_linked_only_where_it_installs():
    for major in (16, 20):
        want = ["queue_job", "queue_job_cron"] if major == 16 else ["queue_job"]
        assert queue_modules(**version(major)) == want, (major, queue_modules(**version(major)))


@case
def the_odoo_unit_reads_the_projects_odoo_env_if_there():
    script = render("nix/scripts/create-systemd-service.sh.jinja")
    unit = script.split('cat > "$ODOO_SERVICE_FILE" << EOF\n', 1)[1].split("\nEOF\n", 1)[0]
    assert "EnvironmentFile=-$PROJECT_DIR/.odoo.env" in unit.splitlines(), unit


@case
def git_ignores_the_odoo_env():
    lines = (TEMPLATE / ".gitignore").read_text().splitlines()
    assert ".odoo.env" in lines and ".env" in lines, lines


if __name__ == "__main__":
    failed = 0
    for fn in CASES:
        try:
            fn()
            print(f"  ok   {fn.__name__}")
        except AssertionError as exc:
            failed += 1
            print(f"  FAIL {fn.__name__}: {exc}")
    print("PASS" if not failed else f"{failed} FAILED")
    sys.exit(1 if failed else 0)
