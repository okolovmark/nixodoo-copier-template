#!/usr/bin/env python3
"""Corpus for the checkout guard (includes/checkout-guard.sh.jinja) of the nix/scripts apps.

Run from the repo root: python3 tests/test_checkout_guard.py

A flake app runs from a store copy and takes its checkout from the directory it is run in, so
`nix run <kaertech checkout>#setup-ssh-access` run from the ariel checkout wrote Kaertech's ssh
hosts and a key pair into ariel (2026-12-03). kb-setup, the setup-dev chain and the other apps that
write into that directory trusted it the same way: `nix run <kaertech checkout>#kb-setup` run from
the ariel checkout registered the kaertech kb scope at ariel's path. Each of them now refuses,
before it writes or calls anything, unless the directory's .copier-answers.yml names its own
project. Each case renders the scripts with an answer set that turns every one of them on and runs
them with every command they call stubbed, in a scratch HOME. CI runs this file once per push (the
checkout-guard job).
"""

import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

import jinja2

SCRIPTS = pathlib.Path("template/nix/scripts")
OURS, THEIRS = "kaertech-odoo-16", "ariel-odoo-20"
ANSWERS = dict(
    project_name=OURS, odoo_version="16.0", odoo_major="16", python_version="3.10", postgres_port="16432",
    db_user="odoo", db_password="odoo", db_name="develop", odoo_http_port="1669", odoo_gevent_port="1672",
    nginx_port="16069", project_dir_var="ODOO16_PROJECT_DIR", service_suffix="", nix_profile_rel=".nix-profile",
    nix_profile_flag="", tickets_mcp="odoo", use_kb=True, use_queue_job=True, queue_job_channels="root:1",
    backup_s3_bucket="example-pgdump", backup_s3_region="", prod_backup_timer=True,
    prod_backup_oncalendar="*-*-* 18:30:00 UTC", editor="vscode", prod_ssh_host="203.0.113.1",
    prod_ssh_user="ubuntu", prod_local_ssh_host="", test_ssh_hosts={"test": "203.0.113.2"},
    test_ssh_user="ubuntu", test_ssh_port=22, custom_repo_name="odoo-addons-16", dev_in_worktrees=True,
)
# Apps that write nothing into the directory they run in: the odoo launcher, the ssh helpers and
# the welcome text read $<project_dir_var>; prod-backup reads odoo.conf and writes only to S3 (run
# by its timer from the checkout create-backup-timer, which has the guard, wrote into the unit).
READ_ONLY = {"odoo", "prod-server", "test-server", "welcome-message", "prod-backup"}
# Every command a guarded app calls, stubbed: a call in STUB_LOG means the app got past its guard.
STUBS = [
    "create-env", "set-project-dir", "update-repos", "setup-postgres", "create-aws-config", "setup-ssh-access",
    "create-vscode-settings", "setup-prod", "setup-test", "create-odoo-config", "create-systemd-service",
    "create-nginx-config", "create-nginx-service", "yq", "uv", "initdb", "pg_ctl", "psql", "pg_restore",
    "pg_isready", "systemctl", "ssh-keygen", "aws", "nix", "kb", "kb-setup", "odoo",
]
CASES = []


def case(fn):
    CASES.append(fn)
    return fn


def apps(**answers):
    """{app: rendered script source} for every nix/scripts app this answer set renders."""
    env = jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True,
                             loader=jinja2.FileSystemLoader("."))
    found = {}
    for src in sorted(SCRIPTS.iterdir()):
        name = env.from_string(src.name).render(**{**ANSWERS, **answers}).removesuffix(".jinja")
        if name.endswith(".sh"):
            text = src.read_text()
            if src.name.endswith(".jinja"):
                text = env.from_string(text).render(**{**ANSWERS, **answers})
            found[name.removesuffix(".sh")] = text
    return found


GUARDED = sorted(set(apps()) - READ_ONLY)


class Scratch:
    """A scratch HOME, a bin of stubs and the rendered apps; checkouts are made inside it."""

    def __init__(self, tmp, **answers):
        self.root = pathlib.Path(tmp)
        self.home = self.root / "home"
        self.home.mkdir()
        (self.home / ".bashrc").write_text("# rc\n")
        self.store = self.root / "store"
        self.store.mkdir()
        for app, text in apps(**answers).items():
            (self.store / app).write_text(text)
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        for name in STUBS:
            (bin_dir / name).write_text(f'#!/bin/sh\necho "{name} $*" >> "$STUB_LOG"\n')
            (bin_dir / name).chmod(0o755)
        self.log = self.root / "calls.log"
        self.env = {**os.environ, "HOME": str(self.home), "STUB_LOG": str(self.log),
                    "PATH": f"{bin_dir}:{os.environ['PATH']}", "POSTGRES_BIN": str(bin_dir / "initdb"),
                    "LOGROTATE_BIN": str(bin_dir / "nix"), "NGINX_BIN": str(bin_dir / "nix"),
                    "DEV_FIXUP_SQL": "/dev/null", "DEV_FIXUP_PROJECT_SQL": ""}
        self.env.pop("ODOO16_PROJECT_DIR", None)

    def checkout(self, name, project_name=None, answers_text=None):
        """A checkout with some files of its own; project_name None: no .copier-answers.yml."""
        path = self.root / name
        (path / ".ssh").mkdir(parents=True)
        (path / ".ssh/config").write_text("Host prod\n  HostName 198.51.100.7\n")
        (path / ".env").write_text("PGPORT=21432\n")
        (path / "odoo.conf").write_text("[options]\ndb_name = develop\n")
        if answers_text is None and project_name is not None:
            answers_text = (
                "# Changes here will be overwritten by Copier; NEVER edit manually\n"
                f"_commit: v0.122.2\n_src_path: gh:okolovmark/nixodoo-copier-template\nodoo_version: '20.0'\n"
                f"project_name: {project_name}\npython_version: '3.14'\n"
            )
        if answers_text is not None:
            (path / ".copier-answers.yml").write_text(answers_text)
        return path

    def run(self, app, cwd):
        self.log.unlink(missing_ok=True)
        return subprocess.run(["bash", str(self.store / app)], cwd=cwd, env=self.env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=30)

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []


def tree(*dirs):
    """Every file and directory under dirs, with its bytes: what a refused run must leave as it was."""
    return {str(p): (p.read_bytes() if p.is_file() else None) for d in dirs for p in sorted(d.rglob("*"))}


@case
def every_app_that_writes_into_its_directory_has_the_guard():
    # A new script lands in GUARDED by default: it then needs the guard, or a place in READ_ONLY.
    assert len(GUARDED) >= 17 and READ_ONLY <= set(apps()), (GUARDED, set(apps()))
    for app in GUARDED:
        source = next(p for p in SCRIPTS.iterdir() if f"{app}.sh" in p.name).read_text()
        assert '{% from "includes/checkout-guard.sh.jinja" import checkout_guard with context %}' in source, app
        assert f'{{{{ checkout_guard("{app}"' in source, app
    for app in READ_ONLY:
        assert "checkout_guard" not in next(p for p in SCRIPTS.iterdir() if f"{app}.sh" in p.name).read_text(), app


@case
def another_projects_checkout_is_left_alone():
    # The 2026-12-03 run for every app: this project's script, the other project's checkout as the
    # directory. Nothing in it or in HOME may change, and no command may be called.
    for answers in (dict(dev_in_worktrees=True), dict(dev_in_worktrees=False)):
        with tempfile.TemporaryDirectory() as tmp:
            s = Scratch(tmp, **answers)
            theirs = s.checkout("ariel", THEIRS)
            before = tree(theirs, s.home)
            for app in GUARDED:
                proc = s.run(app, theirs)
                assert proc.returncode == 1 and proc.stdout == "", (app, proc.stdout + proc.stderr)
                assert proc.stderr == (f"{app}: {theirs} is the {THEIRS} checkout, not the {OURS} checkout;"
                                       f" run it from the {OURS} checkout\n"), (app, proc.stderr)
                assert s.calls() == [], (app, s.calls())
                assert tree(theirs, s.home) == before, app


@case
def a_directory_with_no_answers_file_is_refused():
    # Anywhere else, kb-setup under `set -euo pipefail` included: one line, nothing written.
    with tempfile.TemporaryDirectory() as tmp:
        s = Scratch(tmp)
        nowhere = s.root / "nowhere"
        nowhere.mkdir()
        for app in GUARDED:
            proc = s.run(app, nowhere)
            assert proc.returncode == 1 and proc.stdout == "", (app, proc.stdout + proc.stderr)
            assert proc.stderr == (f"{app}: {nowhere} is not the {OURS} checkout (no project_name in a"
                                   f" .copier-answers.yml there); run it from the {OURS} checkout\n"), (app, proc.stderr)
            assert list(nowhere.iterdir()) == [] and s.calls() == [], (app, s.calls())


@case
def a_subdirectory_of_the_checkout_is_refused():
    # .env, odoo.conf, .postgres, src/ would land in the subdirectory: the checkout's root it is.
    with tempfile.TemporaryDirectory() as tmp:
        s = Scratch(tmp)
        sub = s.checkout("ours", OURS) / "src"
        sub.mkdir()
        for app in sorted(set(GUARDED) - {"kb-setup"}):
            proc = s.run(app, sub)
            assert proc.returncode == 1 and f"{app}: {sub} is not the {OURS} checkout" in proc.stderr, \
                (app, proc.stderr)
            assert list(sub.iterdir()) == [] and s.calls() == [], (app, s.calls())


@case
def kb_setup_registers_the_scope_only_at_its_own_checkouts_root():
    # kb-setup takes the git root, so it runs from anywhere inside its checkout, and refuses the
    # root of another project's checkout instead of registering its own scope there.
    with tempfile.TemporaryDirectory() as tmp:
        s = Scratch(tmp)
        ours, theirs = s.checkout("ours", OURS), s.checkout("ariel", THEIRS)
        for root in (ours, theirs):
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            (root / "src").mkdir()
        proc = s.run("kb-setup", ours / "src")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert f"kb scope add {OURS} {ours}" in s.calls(), s.calls()
        proc = s.run("kb-setup", theirs / "src")
        assert proc.returncode == 1 and s.calls() == [], (proc.stderr, s.calls())
        assert proc.stderr.startswith(f"kb-setup: {theirs} is the {THEIRS} checkout, not the {OURS} checkout;"), \
            proc.stderr


@case
def the_projects_own_checkout_gets_past_the_guard():
    # What runs after the guard fails in many ways against stubs; none of it is the refusal.
    with tempfile.TemporaryDirectory() as tmp:
        s = Scratch(tmp)
        for app in GUARDED:
            ours = s.checkout(f"ours-{app}", OURS)
            proc = s.run(app, ours)
            assert "run it from the" not in proc.stderr, (app, proc.stderr)
        s.run("setup-dev", s.root / "ours-setup-dev")
        assert [c.split()[0] for c in s.calls()][:2] == ["create-env", "set-project-dir"], s.calls()


@case
def the_answers_file_is_read_quoted_with_crlf_and_by_the_exact_name():
    # copier quotes a name YAML would read as something else; an editor may leave CRLF endings.
    with tempfile.TemporaryDirectory() as tmp:
        s = Scratch(tmp)
        for n, (text, passes) in enumerate([
            (f"project_name: '{OURS}'\n", True),
            (f'_commit: v1\r\nproject_name: "{OURS}"\r\nzz: 1\r\n', True),
            (f"project_name:   {OURS}  \n", True),
            (f"project_name: {OURS}-old\n", False),
            (f"old_project_name: {OURS}\n", False),
        ]):
            root = s.checkout(f"c{n}", answers_text=text)
            proc = s.run("create-vscode-settings", root)
            assert (proc.returncode == 0) == passes, (text, proc.stdout + proc.stderr)
            assert (root / ".vscode/settings.json").exists() == passes, text


@case
def the_answers_file_template_names_the_project_on_its_own_line():
    # The guard reads `project_name: <name>` off one line of the answers file copier renders.
    tpl = pathlib.Path("template/{{ _copier_conf.answers_file }}.jinja").read_text()
    assert "{{ _copier_answers|to_nice_yaml -}}" in tpl, tpl


if __name__ == "__main__":
    if not shutil.which("git"):
        sys.exit("git is not on PATH")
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
