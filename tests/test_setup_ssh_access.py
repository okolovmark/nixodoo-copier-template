#!/usr/bin/env python3
"""Corpus for nix/scripts/setup-ssh-access.sh: the project's .ssh/config follows the answers.

Run from the repo root: python3 tests/test_setup_ssh_access.py

It wrote .ssh/config only when the file was missing, so a host changed in the answers (a prod
box moved to its LAN address) never reached a checkout that had run it once. Each case renders
the script with an answer set and runs it in a scratch project whose key pair already exists
(ssh-keygen is never reached). CI runs this file once per push (the ssh-config job).

It also wrote into whatever directory it was run from: `nix run <kaertech checkout>#setup-ssh-access`
run from the ariel checkout put Kaertech's hosts into ariel's .ssh/config and made an odoo16 key
pair there. It now refuses unless the directory's .copier-answers.yml names its own project.
"""

import pathlib
import subprocess
import sys
import tempfile

import jinja2

SRC = pathlib.Path("template/nix/scripts/{% if prod_ssh_host %}setup-ssh-access.sh{% endif %}.jinja")
BASE = dict(project_name="ci-ssh", odoo_major="16", prod_ssh_host="203.0.113.1", prod_ssh_user="ubuntu",
            prod_local_ssh_host="", test_ssh_hosts={"test": "203.0.113.2"}, test_ssh_user="ubuntu", test_ssh_port=22)
CASES = []


def case(fn):
    CASES.append(fn)
    return fn


def answers_file(root, project_name):
    """The checkout's .copier-answers.yml, laid out as copier writes it (keys sorted)."""
    (root / ".copier-answers.yml").write_text(
        "# Changes here will be overwritten by Copier; NEVER edit manually\n"
        "_commit: v0.122.2\n_src_path: gh:okolovmark/nixodoo-copier-template\n"
        f"odoo_version: '16.0'\nprod_ssh_host: 203.0.113.1\nproject_name: {project_name}\n"
        "python_version: '3.12'\n"
    )


def attempt(root, script_dir=None, **answers):
    """Render the script (into script_dir, default root) and run it with root as the cwd."""
    env = jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True,
                             loader=jinja2.FileSystemLoader("."))
    script = (script_dir or root) / "setup-ssh-access.sh"
    script.write_text(env.from_string(SRC.read_text()).render(**{**BASE, **answers}))
    return subprocess.run(["bash", str(script)], cwd=root, capture_output=True, text=True, timeout=20)


def run(root, **answers):
    if not (root / ".copier-answers.yml").exists():
        answers_file(root, BASE["project_name"])
    (root / ".ssh").mkdir(exist_ok=True)
    for name in ("odoo16", "odoo16.pub"):
        (root / ".ssh" / name).touch()
    proc = attempt(root, **answers)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout


def hosts(config):
    """{alias: HostName} of a config."""
    found, alias = {}, None
    for line in config.read_text().splitlines():
        words = line.split()
        if words[:1] == ["Host"]:
            alias = words[1]
        elif words[:1] == ["HostName"]:
            found[alias] = words[1]
    return found


@case
def a_new_checkout_gets_the_config():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        out = run(root)
        config = root / ".ssh/config"
        assert "Wrote" in out and hosts(config) == {"prod": "203.0.113.1", "test": "203.0.113.2"}, out
        assert f"IdentityFile {root}/.ssh/odoo16" in config.read_text()
        assert config.stat().st_mode & 0o777 == 0o644 and not list(root.glob(".ssh/config.*")), list(root.iterdir())


@case
def every_host_shares_one_connection():
    # A burst of ssh calls (one per script step) trips `ufw limit 22/tcp` on a public box: the 7th
    # new connection from one address within 30 s is refused. A shared master keeps it to one.
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        run(root, prod_local_ssh_host="10.0.0.5")
        blocks = (root / ".ssh/config").read_text().split("Host ")[1:]
        assert [b.split()[0] for b in blocks] == ["prod", "prod-local", "test"], blocks
        for block in blocks:
            lines = {line.strip() for line in block.splitlines()}
            assert {"ControlMaster auto", "ControlPath ~/.ssh/cm-%C", "ControlPersist 10m"} <= lines, block


@case
def agent_forwarding_calls_bypass_the_shared_connection():
    # A master opened without -A forwards no agent to the sessions that reuse it, so a deploy's
    # `git pull` on the box would fail. Every `ssh -A` in the template opens its own connection.
    calls = [
        (path.name, line.strip())
        for path in pathlib.Path("template").rglob("*")
        if path.is_file()
        for line in path.read_text(errors="replace").splitlines()
        if "ssh -A " in line
    ]
    assert calls, "no `ssh -A` call found: the scan is looking in the wrong place"
    assert all("ssh -A -o ControlPath=none" in line for _, line in calls), [
        c for c in calls if "ssh -A -o ControlPath=none" not in c[1]
    ]


@case
def a_changed_host_replaces_the_config_and_keeps_the_old_one():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        run(root, prod_local_ssh_host="10.0.0.5")
        config = root / ".ssh/config"
        before = config.read_text()
        out = run(root, prod_ssh_host="10.0.0.5")
        assert hosts(config) == {"prod": "10.0.0.5", "test": "203.0.113.2"}, config.read_text()
        assert (root / ".ssh/config.bak").read_text() == before, out
        assert "-  HostName 203.0.113.1" in out and "-Host prod-local" in out and f"+++ {config}\n" in out, out
        assert sorted(p.name for p in (root / ".ssh").iterdir()) == ["config", "config.bak", "odoo16", "odoo16.pub"]


@case
def an_unchanged_config_is_left_alone():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        run(root)
        config = root / ".ssh/config"
        stamp = config.stat().st_mtime_ns
        out = run(root)
        assert "up to date" in out and config.stat().st_mtime_ns == stamp, out
        assert not (root / ".ssh/config.bak").exists() and len(list((root / ".ssh").iterdir())) == 3, out


@case
def another_projects_checkout_is_left_alone():
    # The 2026-12-03 run: the kaertech flake's script, the ariel checkout as the cwd, which had
    # its own config and key already. Nothing in it may change and no odoo16 key may appear.
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as store:
        root = pathlib.Path(tmp)
        answers_file(root, "ariel-odoo-20")
        (root / ".ssh").mkdir()
        (root / ".ssh/config").write_text("Host prod\n  HostName 198.51.100.7\n")
        (root / ".ssh/odoo20").write_text("ariel key\n")
        before = {p.name: p.read_bytes() for p in (root / ".ssh").iterdir()}
        proc = attempt(root, script_dir=pathlib.Path(store), project_name="kaertech-odoo-16")
        assert proc.returncode == 1 and proc.stdout == "", proc.stdout + proc.stderr
        assert proc.stderr == (
            f"setup-ssh-access: {root} is the ariel-odoo-20 checkout, not the kaertech-odoo-16 checkout;"
            " run it from the kaertech-odoo-16 checkout\n"
        ), proc.stderr
        assert {p.name: p.read_bytes() for p in (root / ".ssh").iterdir()} == before, list((root / ".ssh").iterdir())


@case
def a_directory_that_is_no_checkout_gets_no_ssh_dir():
    # A subdirectory of the checkout, or anywhere else: no .copier-answers.yml, so no .ssh is made.
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as store:
        root = pathlib.Path(tmp)
        proc = attempt(root, script_dir=pathlib.Path(store))
        assert proc.returncode == 1 and proc.stderr.count("\n") == 1, proc.stdout + proc.stderr
        assert "not the ci-ssh checkout (no project_name in a .copier-answers.yml there)" in proc.stderr, proc.stderr
        assert list(root.iterdir()) == [], list(root.iterdir())


@case
def the_answers_file_template_names_the_project_on_its_own_line():
    # The guard reads `project_name: <name>` off one line of the answers file copier renders.
    tpl = pathlib.Path("template/{{ _copier_conf.answers_file }}.jinja").read_text()
    assert "{{ _copier_answers|to_nice_yaml -}}" in tpl, tpl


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
