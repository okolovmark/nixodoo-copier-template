#!/usr/bin/env python3
"""Corpus for what the OCA queue_job wiring renders per Odoo version, and the Odoo unit's .odoo.env.

Run from the repo root: python3 tests/test_queue_job_render.py

OCA queue_job lists openupgradelib in its external_dependencies from 19.0 on, and Odoo refuses to
install a module whose external dependency is missing: on 20.0 a project could not install
queue_job. queue_job_cron is not ported to 19.0 and 20.0 (there it is 18.0, installable False),
yet addons.yaml linked it. reportlab needs rlpycairo to draw a barcode as an image from Python 3.12 on,
and pycairo behind it is built from source. What else follows the Odoo version is checked here for all five (ADR
0010): the timeline glue and the Timelog timer where their modules exist, the release note's links,
a task's closing state and its Actual Hours; a task's fields follow the version of the production
the tickets live in (odoo_prod_version), the code the project's own. The Odoo service had no way to receive
a secret such as an API key a module reads from its environment: odoo.service now reads the
project's .odoo.env (optional), which git ignores. The folder of the session seed dumps
(seed_dump_dir) stays under backup/, which git ignores, and one of its own turns the pipeline and
the bootstrap away from production's dump. Each case renders a file with an answer set and reads
it back. CI runs this file once per push (the queue-job-render job).
"""

import pathlib
import re
import sys
import tomllib

import jinja2
import yaml

TEMPLATE = pathlib.Path("template")
BASE = dict(
    project_name="p", odoo_version="20.0", odoo_major="20", python_version="3.14",
    default_repo_pattern="https://github.com/OCA/{}.git", custom_repo_name="p-addons",
    custom_repo_pattern="git@example.com:acme/{}.git", use_timesheet_systray=False, use_team_dashboard=False,
    service_suffix="", project_dir_var="P_DIR", nix_profile_rel=".nix-profile", seed_dump_dir="backup",
)
CASES = []


def case(fn):
    CASES.append(fn)
    return fn


def copier_filters(env):
    """The jinja2-ansible-filters copier renders with, as far as the template uses them."""
    env.filters["regex_search"] = lambda value, pattern: re.search(pattern, value)
    env.filters["regex_replace"] = lambda value, pattern, replacement="": re.sub(pattern, replacement, value)
    return env


def render(name, **answers):
    env = copier_filters(jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True,
                                            loader=jinja2.FileSystemLoader(".")))
    return env.from_string((TEMPLATE / name).read_text()).render(**{**BASE, **answers})


MAJORS = (16, 17, 18, 19, 20)


def version(major):
    return dict(odoo_version=f"{major}.0", odoo_major=str(major), python_version="3.12" if major == 20 else "3.10",
                odoo_prod_version=f"{major}.0")


def question(name):
    """A copier.yml question, parsed as copier parses the file (a YAML error fails here too)."""
    return yaml.safe_load(pathlib.Path("copier.yml").read_text())[name]


def expr(text, **answers):
    """A copier.yml expression (a Jinja string), rendered with these answers."""
    return copier_filters(jinja2.Environment()).from_string(text).render(**answers)


def dependencies(**answers):
    return tomllib.loads(render("pyproject.toml.jinja", **answers))["project"]["dependencies"]


def queue_modules(**answers):
    docs = [d for d in yaml.safe_load_all(render("addons.yaml.jinja", **answers)) if d]
    return [m for d in docs for m in d.get("queue", [])]


@case
def openupgradelib_comes_with_queue_job_from_19():
    for major in MAJORS:
        found = "openupgradelib" in dependencies(**version(major))
        assert found == (major >= 19), (major, found)


@case
def reportlab_gets_an_image_renderer_from_python_3_12():
    """reportlab 3 drew the image of a barcode itself; reportlab 4, pinned from 3.12 on, does not."""
    for minor in range(10, 15):
        answers = {"odoo_version": "18.0", "odoo_major": "18", "python_version": f"3.{minor}"}
        assert ("rlpycairo" in dependencies(**answers)) == (minor >= 12), minor
        flake = render("flake.nix.jinja", **answers, postgres_version=16)
        assert ("pycairo = prev.pycairo.overrideAttrs" in flake) == (minor >= 12), minor


@case
def queue_job_cron_is_linked_only_where_it_installs():
    for major in MAJORS:
        want = ["queue_job", "queue_job_cron"] if major <= 18 else ["queue_job"]
        assert queue_modules(**version(major)) == want, (major, queue_modules(**version(major)))


def addons_modules(repo, **answers):
    docs = [d for d in yaml.safe_load_all(render("addons.yaml.jinja", **answers)) if d]
    return [m for d in docs for m in d.get(repo, [])]


@case
def the_timeline_glue_is_linked_up_to_19():
    for major in MAJORS:
        found = "project_team_dashboard_timeline" in addons_modules(
            "nixodoo-addons", **version(major), use_team_dashboard=True)
        assert found == (major <= 19), (major, found)


@case
def the_timelog_timer_is_asked_and_linked_up_to_18():
    q = question("use_timesheet_systray")
    for major in MAJORS:
        answers = {**version(major), "use_timesheet_systray": True}
        asked = expr(q["when"], **answers) == "True"
        refused = expr(q["validator"], **answers)
        assert asked == (major <= 18) and bool(refused) == (major > 18), (major, asked, refused)
        if asked:
            assert addons_modules("project", **answers) == ["project_timesheet_time_control"], major
            assert "project_timesheet_systray" in addons_modules("nixodoo-addons", **answers), major


def skill_text(name):
    """The template of a whole skill: SKILL.md, then the files of its references/."""
    folder = TEMPLATE / ".claude/skills" / name
    return "\n".join(path.read_text() for path in (folder / "SKILL.md.jinja", *sorted(folder.glob("references/*.jinja"))))


def skill(name, **answers):
    env = copier_filters(jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True))
    return env.from_string(skill_text(name)).render(**{**BASE,
        "module_prefix": "acme", "ticket_prefix": "ACME", "status_mcp": "", "odoo_prod_url": "https://o.example.com",
        "team_dashboard_deadline": False, "task_timeline": False, "deadline_of_end": "x", "prod_ssh_host": "",
        "odoo_channel": "Odoo connector", "odoo_channel_noun": "connector", "odoo_mcp": "", "identity_slug": "u",
        **answers})


@case
def the_release_note_links_an_action_the_way_each_version_routes_it():
    for major in MAJORS:
        text = skill("release-note", **version(major))
        want = "/odoo/action-purchase.purchase_rfq" if major >= 18 else "/web#action=purchase.purchase_rfq"
        assert f'href="{want}"' in text, (major, want)


@case
def a_closing_write_carries_the_state_from_17_and_actual_hours_on_all():
    for major in MAJORS:
        text = skill("odoo-tickets", **version(major))
        assert ('"state": "1_done"' in text) == (major >= 17), major
        assert "**Actual Hours go in the closing write**" in text, major


@case
def the_seed_dump_dir_stays_under_backup_which_git_ignores():
    q = question("seed_dump_dir")
    assert q["default"] == "backup", q
    for answer in ("backup", "backup/rehearsal", "backup/odoo-20.0", "backup/a/b_c"):
        assert expr(q["validator"], seed_dump_dir=answer) == "", answer
    for answer in ("", "rehearsal", "backups", "/srv/dumps", "backup/", "backup/../x", "backup/.hidden", "backup/a b"):
        assert expr(q["validator"], seed_dump_dir=answer), answer
    assert "backup" in (TEMPLATE / ".gitignore").read_text().splitlines()


@case
def a_seed_dump_dir_of_its_own_turns_the_sessions_away_from_productions_dump():
    # a project whose production still runs an older Odoo: no download-backup for the sessions
    answers = {"seed_dump_dir": "backup/rehearsal", "backup_s3_bucket": "b", "custom_repo_name": "p-addons"}
    pipeline = skill("pipeline", **answers)
    assert "a dump of Odoo 20.0 in `backup/rehearsal/`" in pipeline and "`--fresh=<the task's modules>`" in pipeline
    assert "download-backup" not in pipeline.split("(Prereq:", 1)[1].split("\n\n", 1)[0], pipeline
    default = skill("pipeline", backup_s3_bucket="b")
    assert "(Prereq: a seed dump in `backup/` — if `wt-start`" in default and "--fresh" not in default
    bootstrap = render(".claude/skills/worktree-env/scripts/wt-bootstrap.sh.jinja", **answers)
    assert "put a dump of Odoo 20.0 into backup/rehearsal/" in bootstrap and "download-backup" not in bootstrap
    assert "wt-start.sh <slug> --fresh=<modules>" in bootstrap
    assert "nix run .#download-backup" in render(".claude/skills/worktree-env/scripts/wt-bootstrap.sh.jinja",
                                                 seed_dump_dir="backup", backup_s3_bucket="b")


@case
def the_odoo_unit_reads_the_projects_odoo_env_if_there():
    script = render("nix/scripts/create-systemd-service.sh.jinja")
    unit = script.split('cat > "$ODOO_SERVICE_FILE" << EOF\n', 1)[1].split("\nEOF\n", 1)[0]
    assert "EnvironmentFile=-$PROJECT_DIR/.odoo.env" in unit.splitlines(), unit


@case
def git_ignores_the_odoo_env():
    lines = (TEMPLATE / ".gitignore").read_text().splitlines()
    assert ".odoo.env" in lines and ".env" in lines, lines


def ticket_skill(name, **answers):
    """A skill as copier renders it, its filters too (the pipeline's repo_org takes regex_replace)."""
    import re
    env = jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True,
                             loader=jinja2.FileSystemLoader("."))
    env.filters["regex_replace"] = lambda value, pattern, replacement="": re.sub(pattern, replacement, value)
    return env.from_string(skill_text(name)).render(**{
        **BASE, "module_prefix": "acme", "ticket_prefix": "ACME", "status_mcp": "teams",
        "odoo_prod_url": "https://o.example.com", "prod_ssh_host": "", "odoo_channel": "Odoo connector",
        "odoo_channel_noun": "connector", "odoo_mcp": "", "identity_slug": "u", **answers})


@case
def a_twenty_project_with_a_sixteen_ticket_production_writes_sixteens_task_fields():
    # a project ported to 20.0 whose tickets stay in its 16.0 production until the cutover
    q = question("odoo_prod_version")
    assert expr(q["default"], odoo_version="20.0") == "20.0" and q["choices"] == [f"{m}.0" for m in MAJORS], q
    deadline_of_end = expr(question("deadline_of_end")["default"], odoo_version="20.0", odoo_prod_version="16.0")
    assert deadline_of_end == "its date part", deadline_of_end
    ported = dict(version(20), odoo_prod_version="16.0", task_timeline=True, use_team_dashboard=True,
                  team_dashboard_deadline=True, deadline_of_end=deadline_of_end)
    native = dict(ported, odoo_prod_version="20.0", deadline_of_end="the same date and time")
    for name in ("odoo-tickets", "pipeline", "estimate", "{% if status_mcp == 'teams' %}my-status{% endif %}"):
        old, new = ticket_skill(name, **ported), ticket_skill(name, **native)
        assert "planned_hours" in old and "allocated_hours" not in old, name
        assert "allocated_hours" in new and "planned_hours" not in new, name
        assert '"state": "1_done"' not in old and "1_done" not in old, name
        assert ("1_done" in new) == (name != "estimate"), name
        assert ('"raw": b64' in new, '"datas"' in new) == (name == "odoo-tickets", False), name
        assert ('"datas": b64' in old, '"raw"' in old) == (name == "odoo-tickets", False), name
    tickets = ticket_skill("odoo-tickets", **ported)
    assert "`date_deadline` (`date`)" in tickets and "the date in the saving user's time zone" in tickets
    assert "A closing write carries `state`" not in tickets and "(its date part)" in tickets
    status = ticket_skill("{% if status_mcp == 'teams' %}my-status{% endif %}", **ported)
    assert '["is_closed", "=", false]' in status and "kanban_state" in status, status
    # the project's own code stays on 20.0
    pipeline = ticket_skill("pipeline", **ported)
    assert "off `origin/20.0`" in pipeline and "--base 20.0" in pipeline, pipeline
    assert "origin/16.0" not in pipeline and "--base 16.0" not in pipeline, pipeline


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
