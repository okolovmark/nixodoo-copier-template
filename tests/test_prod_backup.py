#!/usr/bin/env python3
"""Corpus for nix/scripts/prod-backup.sh: the names it uploads are the ones download-backup reads.

Run from the repo root: python3 tests/test_prod_backup.py

prod-backup runs nightly on the prod box (prod_backup_timer). download-backup lists the bucket
root, keeps the names that are no prefix and takes the newest by sort, and worktree-env names its
databases from the date in that name, so the dump must land at the root as
<db>_<YYYY-MM-DD-HH-MM-SS>.dump and the filestore under a prefix. Each case renders the script and
runs it in a scratch project with pg_dump, pg_restore and aws stubbed (the stub aws logs its
arguments and the region and credentials it was given); tar and gzip are the real ones. CI runs
this file once per push (the prod-backup job).
"""

import os
import pathlib
import re
import subprocess
import sys
import tempfile

import jinja2

SRC = pathlib.Path(
    "template/nix/scripts/{% if backup_s3_bucket and prod_backup_timer %}prod-backup.sh{% endif %}.jinja")
ANSWERS = dict(backup_s3_bucket="example-pgdump", backup_s3_region="ap-southeast-2")
NAME = re.compile(r"^odoo_\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2}$")
STUBS = {
    "pg_dump": ('echo "pg_dump $* PGHOST=${PGHOST-} PGUSER=${PGUSER-} PGPASSWORD=${PGPASSWORD-unset}" >> "$STUB_LOG"; '
                '[ -z "${FAIL_PG_DUMP-}" ] || exit 1; '
                'while [ $# -gt 0 ]; do [ "$1" = -f ] && { echo dump > "$2"; }; shift; done'),
    "pg_restore": 'echo "pg_restore $*" >> "$STUB_LOG"; [ -z "${FAIL_PG_RESTORE-}" ] || exit 1',
    "aws": ('echo "aws $* REGION=${AWS_DEFAULT_REGION-unset} CREDS=${AWS_SHARED_CREDENTIALS_FILE-unset}" '
            '>> "$STUB_LOG"'),
}
CASES = []


def case(fn):
    CASES.append(fn)
    return fn


def scratch():
    return tempfile.TemporaryDirectory(dir="/tmp" if os.path.isdir("/tmp") else None)


def odoo_conf(project, db="odoo", extra=""):
    return (f"[options]\nadmin_passwd = x\ndata_dir = {project}/.local/share/Odoo\n"
            f"db_host = /run/postgresql\ndb_port = 5432\ndb_user = odoo\ndb_password = False\n"
            f"db_name = {db}\n{extra}\n[queue_job]\nchannels = root:1\n")


def run(root, conf=None, filestore=True, answers=None, extra_env=None, expect_ok=True):
    script = root / "prod-backup.sh"
    template = jinja2.Environment(keep_trailing_newline=True).from_string(SRC.read_text())
    script.write_text(template.render(**(answers or ANSWERS)))
    project = root / "project"
    project.mkdir(exist_ok=True)
    (project / "odoo.conf").write_text(odoo_conf(project) if conf is None else conf)
    if filestore:
        store = project / ".local/share/Odoo/filestore/odoo/ab"
        store.mkdir(parents=True, exist_ok=True)
        (store / "abcdef").write_text("attachment")
    bin_dir = root / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name, body in STUBS.items():
        (bin_dir / name).write_text(f"#!/bin/sh\n{body}\n")
        (bin_dir / name).chmod(0o755)
    env = {**os.environ, "STUB_LOG": str(root / "calls.log"), "TMPDIR": str(root),
           "PATH": f"{bin_dir}:{os.environ['PATH']}", **(extra_env or {})}
    env.pop("AWS_DEFAULT_REGION", None)
    proc = subprocess.run(["bash", str(script)], cwd=project, env=env, capture_output=True, text=True, timeout=60)
    if expect_ok:
        assert proc.returncode == 0, proc.stdout + proc.stderr
    else:
        assert proc.returncode != 0, proc.stdout + proc.stderr
    return proc


def calls(root, prefix):
    log = root / "calls.log"
    lines = log.read_text().splitlines() if log.exists() else []
    return [line for line in lines if line.startswith(prefix)]


def uploads(root):
    # aws s3 cp --only-show-errors <source> <destination> REGION=... CREDS=...
    return [line.split()[5] for line in calls(root, "aws s3 cp")]


@case
def the_dump_lands_at_the_root_under_the_name_download_backup_reads():
    with scratch() as tmp:
        root = pathlib.Path(tmp)
        proc = run(root)
        dump, files = uploads(root)
        assert dump.startswith("s3://example-pgdump/") and dump.endswith(".dump"), dump
        stem = dump.removeprefix("s3://example-pgdump/").removesuffix(".dump")
        assert NAME.match(stem) and "/" not in stem, stem
        assert files == f"s3://example-pgdump/filestore/{stem}.tar.gz", files
        assert f"backup ok: {stem}" in proc.stdout, proc.stdout


@case
def the_connection_and_the_database_are_odoo_confs():
    with scratch() as tmp:
        root = pathlib.Path(tmp)
        run(root, conf=odoo_conf(root / "project", db="shop"), filestore=False)
        dump = calls(root, "pg_dump")
        assert len(dump) == 1 and " -d shop " in dump[0], dump
        assert "PGHOST=/run/postgresql PGUSER=odoo PGPASSWORD=unset" in dump[0], dump
        assert uploads(root)[0].startswith("s3://example-pgdump/shop_"), uploads(root)


@case
def the_region_and_the_projects_credentials_reach_every_aws_call():
    with scratch() as tmp:
        root = pathlib.Path(tmp)
        run(root)
        aws = calls(root, "aws")
        creds = f"CREDS={root / 'project'}/.aws/credentials"
        assert len(aws) == 2 and all("REGION=ap-southeast-2" in c and creds in c for c in aws), aws


@case
def without_a_region_answer_the_cli_keeps_its_own_default():
    with scratch() as tmp:
        root = pathlib.Path(tmp)
        run(root, answers=dict(ANSWERS, backup_s3_region=""))
        assert all("REGION=unset" in c for c in calls(root, "aws")), calls(root, "aws")


@case
def an_archive_pg_restore_cannot_list_is_not_uploaded():
    with scratch() as tmp:
        root = pathlib.Path(tmp)
        run(root, extra_env={"FAIL_PG_RESTORE": "1"}, expect_ok=False)
        assert calls(root, "pg_restore") and not calls(root, "aws"), calls(root, "")


@case
def a_failed_dump_uploads_nothing():
    with scratch() as tmp:
        root = pathlib.Path(tmp)
        run(root, extra_env={"FAIL_PG_DUMP": "1"}, expect_ok=False)
        assert not calls(root, "pg_restore") and not calls(root, "aws"), calls(root, "")


@case
def no_db_name_in_odoo_conf_stops_before_any_dump():
    with scratch() as tmp:
        root = pathlib.Path(tmp)
        proc = run(root, conf="[options]\ndb_name = False\n", expect_ok=False)
        assert "names no db_name" in proc.stderr, proc.stderr
        assert not calls(root, ""), calls(root, "")


@case
def a_db_name_outside_options_does_not_count():
    with scratch() as tmp:
        root = pathlib.Path(tmp)
        proc = run(root, conf="[options]\ndb_host = False\n[other]\ndb_name = odoo\n", expect_ok=False)
        assert "names no db_name" in proc.stderr, proc.stderr


@case
def no_filestore_still_uploads_the_dump():
    with scratch() as tmp:
        root = pathlib.Path(tmp)
        proc = run(root, filestore=False)
        assert len(uploads(root)) == 1 and uploads(root)[0].endswith(".dump"), uploads(root)
        assert "no filestore at" in proc.stdout, proc.stdout


@case
def the_work_folder_is_removed():
    with scratch() as tmp:
        root = pathlib.Path(tmp)
        run(root)
        work = [p for p in root.glob("prod-backup.*") if p.is_dir()]
        assert not work, work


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
