#!/usr/bin/env python3
"""Corpus for nix/scripts/dev-fixup.sql, run by psql against a throwaway PostgreSQL cluster.

Run from the repo root: python3 tests/test_dev_fixup.py

The restore runs the file without ON_ERROR_STOP. Its queue_job requeue was a bare UPDATE, so a
project without OCA queue_job printed `ERROR: relation "queue_job" does not exist` on every
restore. Each case makes a database with the tables a restored copy would have, runs the file
the way wt-restore.sh and download-backup do, and reads psql's output and the rows back. Skips
when initdb is not on PATH. CI runs this file once per push (the dev-fixup job).
"""

import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

FIXUP = pathlib.Path("template/nix/scripts/dev-fixup.sql").resolve()
CASES = []


def case(fn):
    CASES.append(fn)
    return fn


class Cluster:
    """A throwaway cluster on a unix socket in a scratch dir, trust auth, no TCP."""

    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory(dir="/tmp" if os.path.isdir("/tmp") else None)
        self.pgdata = pathlib.Path(self.tmp.name, "pgdata")
        subprocess.run(["initdb", "-D", str(self.pgdata), "--auth=trust", "--no-locale", "-E", "UTF8"],
                       check=True, capture_output=True, timeout=120)
        with open(self.pgdata / "postgresql.conf", "a") as f:
            f.write(f"unix_socket_directories = '{self.pgdata}'\nlisten_addresses = ''\n")
        self.ctl = ["pg_ctl", "-D", str(self.pgdata), "-l", str(self.pgdata.parent / "start.log"), "-w"]
        subprocess.run([*self.ctl, "start"], check=True, capture_output=True, timeout=60)
        return self

    def __exit__(self, *exc):
        subprocess.run([*self.ctl, "-m", "fast", "stop"], capture_output=True, timeout=60)
        self.tmp.cleanup()

    def psql(self, db, *args, check=True):
        return subprocess.run(["psql", "-X", "-h", str(self.pgdata), "-d", db, *args],
                              check=check, capture_output=True, text=True, timeout=60)

    def database(self, name, sql):
        self.psql("postgres", "-c", f"CREATE DATABASE {name}")
        self.psql(name, "-v", "ON_ERROR_STOP=1", "-c", sql)


USERS = ("CREATE TABLE res_users (id int PRIMARY KEY, login varchar, password varchar, active bool);"
         "INSERT INTO res_users VALUES (1, '__system__', NULL, false), (2, 'someone@example.com', 'x', false);")
JOBS = ("CREATE TABLE queue_job (id int PRIMARY KEY, state varchar);"
        "INSERT INTO queue_job VALUES (1, 'started'), (2, 'enqueued'), (3, 'done'), (4, 'failed');")


def run_fixup(cluster, db):
    """psql -f the file as the restore does (no ON_ERROR_STOP); returns stdout+stderr."""
    proc = cluster.psql(db, "-f", str(FIXUP), check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout + proc.stderr


@case
def a_copy_without_queue_job_restores_without_an_error():
    with Cluster() as cluster:
        cluster.database("no_jobs", USERS)
        out = run_fixup(cluster, "no_jobs")
        assert "ERROR" not in out, out
        users = cluster.psql("no_jobs", "-At", "-c", "SELECT login, active FROM res_users WHERE id = 2").stdout
        assert users.strip() == "admin|t", users


@case
def a_copy_with_queue_job_gets_its_started_and_enqueued_jobs_requeued():
    with Cluster() as cluster:
        cluster.database("with_jobs", USERS + JOBS)
        out = run_fixup(cluster, "with_jobs")
        assert "ERROR" not in out, out
        jobs = cluster.psql("with_jobs", "-At", "-c", "SELECT string_agg(state, ',' ORDER BY id) FROM queue_job").stdout
        assert jobs.strip() == "pending,pending,done,failed", jobs


if __name__ == "__main__":
    if not shutil.which("initdb"):
        print("skipped: initdb not on PATH")
        sys.exit(0)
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
