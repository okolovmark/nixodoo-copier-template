#!/usr/bin/env python3
"""Corpus for the run records prod-run-odoo-script.sh keeps in the scripts repo (runs_md.py).

Run from the repo root: python3 tests/test_prod_run_records.py

Ticket scripts live in a repo of their own, cloned at scripts/. The runner refuses a script that
is not a committed file of that clone (and, for a commit run, one that differs from origin/main),
then records every run it makes: scripts/<TICKET>/runs/<UTC>_<db>_<mode>.log, its row in
scripts/<TICKET>/RUNS.md (and on production the status line), one commit pushed to main. Each case
renders the runner with a minimal answer set, puts it in front of a bare origin, a developer clone
at <project>/scripts and a fake ssh that answers like odoo-bin shell, and reads what landed on
origin. A second clone plays the colleague who pushes first.
"""

import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

import jinja2

OPS = pathlib.Path("template/.claude/skills/{% if prod_ssh_host %}prod-ops{% endif %}/scripts")
RUNNER = OPS / "prod-run-odoo-script.sh.jinja"
RUNS_MD = OPS / "runs_md.py"
ANSWERS = dict(
    prod_local_ssh_host="", test_ssh_hosts={"t1.lan": "10.0.0.1"}, prod_remote_project_dir="~/proj",
    project_dir_var="TEST_PROJECT_DIR", nix_profile_rel=".nix-profile", prod_remote_odoo_conf="~/proj/odoo.conf",
    prod_db_name="odoo", test_db_name="{short}", scripts_repo="acme/proj-scripts",
    scripts_repo_web="https://github.com/acme/proj-scripts",
)

# Fake ssh: drops -F <cfg>, logs the host, reads the script from stdin and answers per FAKE_SSH:
# ok (the marker of the mode the remote command names), nomarker, fail (exit 1), noconn (exit 255,
# ssh's own line only). FAKE_SSH_HOOK, when set, runs first: the colleague's push mid-run.
FAKE_SSH = r"""#!/usr/bin/env bash
while [ $# -gt 0 ]; do case "$1" in -F|-o) shift 2 ;; -A) shift ;; *) break ;; esac; done
echo "$1" >> "$FAKE_SSH_LOG"
mode="$(printf '%s' "$2" | sed -n 's/.*SCRIPT_MODE=\([a-z]*\).*/\1/p')"
cat > /dev/null
[ -n "${FAKE_SSH_HOOK:-}" ] && bash -c "$FAKE_SSH_HOOK" >/dev/null 2>&1
case "${FAKE_SSH:-ok}" in
  ok) echo RUNNER_REMOTE_START; echo "INFO odoo: Odoo version 16.0"; echo "2 lines to change"; echo "SCRIPT_DONE mode=$mode" ;;
  nomarker) echo RUNNER_REMOTE_START; echo "INFO odoo: Odoo version 16.0"; echo "Traceback: boom" ;;
  fail) echo RUNNER_REMOTE_START; echo "Traceback: boom"; exit 1 ;;
  noconn) echo "ssh: connect to host 10.0.0.9 port 22: No route to host"; exit 255 ;;
  nokey) echo "deploy@10.0.0.9: Permission denied (publickey)."; exit 255 ;;
  dropped) echo RUNNER_REMOTE_START; head -c 300000 /dev/zero | tr '\0' 'x' | fold -w 100; echo; exit 255 ;;
esac
"""


def git(cwd, *args, check=True):
    proc = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True,
                          stdin=subprocess.DEVNULL)
    if check and proc.returncode:
        raise AssertionError(("git", args, proc.stdout + proc.stderr))
    return proc.stdout.strip()


def clone(origin, dest, name):
    subprocess.run(["git", "clone", "-q", str(origin), str(dest)], check=True, stdin=subprocess.DEVNULL,
                   capture_output=True)
    git(dest, "config", "user.name", name)
    git(dest, "config", "user.email", f"{name.lower()}@example.com")
    git(dest, "config", "commit.gpgsign", "false")


class Run:
    def __init__(self, **answers):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="prod-run-records-"))
        self.origin = self.tmp / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        self.project = self.tmp / "project"
        (self.project / ".ssh").mkdir(parents=True)
        (self.project / ".ssh" / "config").write_text("Host prod\n")
        self.repo = self.project / "scripts"
        clone(self.origin, self.repo, "Dana")
        (self.repo / "T-1").mkdir()
        (self.repo / "T-1" / "probe.py").write_text("print('probe')\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "[ADD] T-1 probe")
        git(self.repo, "push", "-q", "origin", "HEAD:main")
        self.other = self.tmp / "other"
        clone(self.origin, self.other, "Lee")
        bindir = self.tmp / "bin"
        bindir.mkdir()
        (bindir / "ssh").write_text(FAKE_SSH)
        (bindir / "ssh").chmod(0o755)
        self.ssh_log = self.tmp / "ssh.log"
        env = jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True)
        self.ops = self.tmp / "ops"
        self.ops.mkdir()
        self.runner = self.ops / "prod-run-odoo-script.sh"
        self.runner.write_text(env.from_string(RUNNER.read_text()).render(**{**ANSWERS, **answers}))
        self.runner.chmod(0o755)
        shutil.copy(RUNS_MD, self.ops / "runs_md.py")
        self.env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}", TEST_PROJECT_DIR=str(self.project),
                        FAKE_SSH_LOG=str(self.ssh_log), GIT_TERMINAL_PROMPT="0")

    def run(self, host="prod", script="scripts/T-1/probe.py", mode="dry", **env):
        self.ssh_log.write_text("")
        proc = subprocess.run([str(self.runner), host, script, mode], cwd=self.project, capture_output=True,
                              text=True, stdin=subprocess.DEVNULL, env={**self.env, **env})
        return proc.returncode, proc.stdout + proc.stderr

    def origin_file(self, path):
        return subprocess.run(["git", "--git-dir", str(self.origin), "show", f"main:{path}"],
                              capture_output=True, text=True).stdout

    def origin_logs(self, ticket="T-1"):
        out = subprocess.run(["git", "--git-dir", str(self.origin), "ls-tree", "--name-only", f"main:{ticket}/runs"],
                             capture_output=True, text=True).stdout
        return sorted(out.split())

    def origin_subjects(self):
        return subprocess.run(["git", "--git-dir", str(self.origin), "log", "--format=%s", "main"],
                              capture_output=True, text=True).stdout.splitlines()

    def cleanup(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


CASES = []


def case(label):
    def deco(fn):
        CASES.append((label, fn))
        return fn
    return deco


def expect(cond, detail):
    if not cond:
        raise AssertionError(detail)


def scenario(fn):
    run = Run()
    try:
        fn(run)
    finally:
        run.cleanup()


@case("a production dry run: its log and RUNS.md row are pushed, the status line says not live")
def _():
    def check(run):
        rc, out = run.run(mode="dry")
        expect(rc == 0 and "RUN_OK host=prod mode=dry" in out, (rc, out))
        logs = run.origin_logs()
        expect(len(logs) == 1 and re.fullmatch(r"\d{8}T\d{6}Z_odoo_dry\.log", logs[0]), logs)
        log = run.origin_file(f"T-1/runs/{logs[0]}")
        for line in ("# ticket:   T-1", "# script:   probe.py", "# who:      Dana", "# host:     prod",
                     "# database: odoo", "# mode:     dry", "# outcome:  ok", "SCRIPT_DONE mode=dry"):
            expect(line in log, (line, log))
        sha1 = subprocess.run(["sha1sum"], input="print('probe')\n", capture_output=True, text=True).stdout.split()[0]
        expect(f"# sha1:     {sha1}" in log, log)
        md = run.origin_file("T-1/RUNS.md")
        expect(md.startswith("# T-1 runs\n\n<!-- runs:begin"), md)
        expect("**Production (`odoo`):** not live; last production run " in md and "dry of `probe.py`, ok." in md, md)
        expect(f"| Dana | prod | odoo | dry | ok | `probe.py` | `{sha1[:10]}` | [log](runs/{logs[0]}) |" in md, md)
        expect(run.origin_subjects()[0] == "[RUN] T-1: probe.py on odoo, dry, ok", run.origin_subjects())
        expect("RECORD_URL=https://github.com/acme/proj-scripts/commit/" in out, out)
    scenario(check)


@case("a production commit run makes the status LIVE; a later dry run keeps it and names itself")
def _():
    def check(run):
        rc, out = run.run(mode="commit")
        expect(rc == 0, (rc, out))
        md = run.origin_file("T-1/RUNS.md")
        expect(re.search(r"\*\*Production \(`odoo`\):\*\* LIVE: last commit \S+ \S+ UTC, commit of `probe\.py`, ok\.", md), md)
        rc, out = run.run(mode="dry")
        expect(rc == 0, (rc, out))
        md = run.origin_file("T-1/RUNS.md")
        status = [line for line in md.splitlines() if line.startswith("**Production")]
        expect(len(status) == 1 and "LIVE: last commit" in status[0]
               and status[0].endswith("Last production run: %s UTC, dry of `probe.py`, ok." % status[0].split("Last production run: ")[1][:16]),
               status)
        expect(len(run.origin_logs()) == 2 and md.count("| Dana | prod | odoo |") == 2, md)
    scenario(check)


@case("a test box run is logged under its database, with no change to the production status")
def _():
    def check(run):
        rc, out = run.run(host="t1.lan", mode="commit")
        expect(rc == 0, (rc, out))
        logs = run.origin_logs()
        expect(len(logs) == 1 and logs[0].endswith("_t1_commit.log"), logs)
        md = run.origin_file("T-1/RUNS.md")
        expect("**Production (`odoo`):** not run." in md and "| Dana | t1.lan | t1 | commit | ok |" in md, md)
        expect(run.ssh_log.read_text().split() == ["t1.lan"], run.ssh_log.read_text())
    scenario(check)


@case("a script outside the scripts repo, uncommitted or changed is refused before any ssh")
def _():
    def check(run):
        loose = run.tmp / "loose.py"
        loose.write_text("print('x')\n")
        (run.repo / "T-1" / "new.py").write_text("print('new')\n")
        (run.repo / "T-1" / "deep").mkdir()
        (run.repo / "T-1" / "deep" / "x.py").write_text("print('x')\n")
        for script in (str(loose), "scripts/T-1/new.py", "scripts/T-1/deep/x.py"):
            rc, out = run.run(script=script)
            expect(rc == 3 and "REFUSED" in out and not run.ssh_log.read_text(), (script, rc, out))
        (run.repo / "T-1" / "probe.py").write_text("print('edited')\n")
        rc, out = run.run()
        expect(rc == 3 and "uncommitted changes" in out and not run.ssh_log.read_text(), (rc, out))
        shutil.rmtree(run.repo / ".git")
        rc, out = run.run()
        expect(rc == 3 and "update-repos" in out, (rc, out))
        expect(run.origin_logs() == [], run.origin_logs())
    scenario(check)


@case("a commit run pushes a committed script first, and refuses one origin/main has newer")
def _():
    def check(run):
        (run.repo / "T-1" / "probe.py").write_text("print('v2')\n")
        git(run.repo, "commit", "-q", "-am", "[IMP] T-1 probe v2")
        rc, out = run.run(mode="commit")
        expect(rc == 0 and "RUN_OK" in out, (rc, out))
        expect(run.origin_file("T-1/probe.py") == "print('v2')\n", run.origin_file("T-1/probe.py"))
        # the colleague pushes v3; this clone still has v2
        git(run.other, "pull", "-q", "--rebase", "origin", "main")
        (run.other / "T-1" / "probe.py").write_text("print('v3')\n")
        git(run.other, "commit", "-q", "-am", "[IMP] T-1 probe v3")
        git(run.other, "push", "-q", "origin", "HEAD:main")
        rc, out = run.run(mode="commit")
        expect(rc == 3 and "not on origin/main as it is here" in out and not run.ssh_log.read_text(), (rc, out))
        rc, out = run.run(mode="dry")
        expect(rc == 0 and "WARN" in out and "a dry run goes ahead" in out, (rc, out))
    scenario(check)


@case("offline the record stays committed locally; the next run pushes both")
def _():
    def check(run):
        url = git(run.repo, "remote", "get-url", "origin")
        git(run.repo, "remote", "set-url", "origin", str(run.tmp / "gone.git"))
        rc, out = run.run(host="t1.lan")
        expect(rc == 0 and "RECORD_PENDING" in out, (rc, out))
        expect(git(run.repo, "log", "-1", "--format=%s") == "[RUN] T-1: probe.py on t1, dry, ok", out)
        git(run.repo, "remote", "set-url", "origin", url)
        rc, out = run.run(host="t1.lan")
        expect(rc == 0 and "RECORDED" in out, (rc, out))
        expect(len(run.origin_logs()) == 2, run.origin_logs())
        md = run.origin_file("T-1/RUNS.md")
        expect(md.count("| Dana | t1.lan | t1 | dry | ok |") == 2, md)
    scenario(check)


@case("a colleague's record pushed mid-run: rebase, RUNS.md rebuilt with both rows, pushed")
def _():
    def check(run):
        # the colleague's run of the same ticket, recorded by the runner from the other clone
        other_project = run.tmp / "other-project"
        (other_project / ".ssh").mkdir(parents=True)
        (other_project / ".ssh" / "config").write_text("Host prod\n")
        (run.other).rename(other_project / "scripts")
        hook = (f"cd {other_project} && git -C scripts pull -q --rebase origin main && "
                f"TEST_PROJECT_DIR={other_project} FAKE_SSH_HOOK= {run.runner} prod scripts/T-1/probe.py commit")
        rc, out = run.run(mode="dry", FAKE_SSH_HOOK=hook)
        expect(rc == 0 and "RECORDED" in out, (rc, out))
        logs = run.origin_logs()
        expect(len(logs) == 2, logs)
        md = run.origin_file("T-1/RUNS.md")
        rows = [line for line in md.splitlines() if line.startswith("| 2")]
        expect(len(rows) == 2 and "| Lee | prod | odoo | commit | ok |" in md and "| Dana | prod | odoo | dry | ok |" in md, md)
        times = [row.split(" | ")[0] for row in rows]
        expect(times == sorted(times), rows)
        expect("LIVE: last commit" in md and "Last production run:" in md and "dry of `probe.py`, ok." in md, md)
        expect("<<<<<<<" not in md, md)
        expect(not (run.repo / ".git" / "rebase-merge").exists(), "rebase left open")
    scenario(check)


@case("a failed run and a missing marker are recorded with their outcome and keep their exit code")
def _():
    def check(run):
        rc, out = run.run(FAKE_SSH="nomarker")
        expect(rc == 1 and "MARKER_MISSING" in out and "RECORDED" in out, (rc, out))
        rc, out = run.run(FAKE_SSH="fail")
        expect(rc == 1 and "SHELL_EXIT=1" in out and "RECORDED" in out, (rc, out))
        md = run.origin_file("T-1/RUNS.md")
        expect("| marker missing |" in md and "| failed (exit 1) |" in md, md)
        expect("not live; last production run" in md and "failed (exit 1)." in md, md)
    scenario(check)


@case("ssh that ran nothing on the box is not a run: no record, its exit code kept")
def _():
    def check(run):
        for mode in ("noconn", "nokey"):
            rc, out = run.run(FAKE_SSH=mode)
            expect(rc == 255 and "NOT_RECORDED" in out, (mode, rc, out))
        expect(run.origin_logs() == [] and not (run.repo / "T-1" / "runs").exists(), run.origin_logs())
    scenario(check)


@case("a connection lost mid-run after 300 KB of output is recorded as failed, the start line left out")
def _():
    def check(run):
        rc, out = run.run(mode="commit", FAKE_SSH="dropped")
        expect(rc == 255 and "RECORDED" in out and "NOT_RECORDED" not in out, (rc, out[-500:]))
        logs = run.origin_logs()
        log = run.origin_file(f"T-1/runs/{logs[0]}")
        expect(len(log) > 300000 and "# outcome:  failed (exit 255)" in log and "RUNNER_REMOTE_START" not in log, len(log))
        expect("not live; last production run" in run.origin_file("T-1/RUNS.md"), run.origin_file("T-1/RUNS.md"))
    scenario(check)


@case("runners at once on one clone take turns; each record names its own commit")
def _():
    def check(run):
        for ticket in ("T-2", "T-3", "T-4"):
            (run.repo / ticket).mkdir()
            (run.repo / ticket / "probe.py").write_text(f"print('{ticket}')\n")
        git(run.repo, "add", "-A")
        git(run.repo, "commit", "-q", "-m", "[ADD] more probes")
        git(run.repo, "push", "-q", "origin", "HEAD:main")
        procs = [subprocess.Popen([str(run.runner), "prod", f"scripts/{ticket}/probe.py", "dry"], cwd=run.project,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=run.env,
                                  stdin=subprocess.DEVNULL)
                 for ticket in ("T-1", "T-2", "T-3", "T-4")]
        outs = [proc.communicate()[0] for proc in procs]
        expect(all(proc.returncode == 0 for proc in procs) and not any("RECORD_FAILED" in o or "PENDING" in o for o in outs),
               outs)
        shas = [re.search(r"RECORD_COMMIT=(\w+)", o).group(1) for o in outs]
        expect(len(set(shas)) == 4, shas)
        for ticket, sha in zip(("T-1", "T-2", "T-3", "T-4"), shas):
            added = subprocess.run(["git", "--git-dir", str(run.origin), "show", "--name-only", "--format=", sha],
                                   capture_output=True, text=True).stdout.split()
            expect(any(f.startswith(f"{ticket}/runs/") for f in added), (ticket, sha, added))
    scenario(check)


@case("a sync that brings a newer script: a dry run records the sha1 it ran, a commit run is refused")
def _():
    def check(run):
        # a local unpushed commit (another session's script), so the sync rebases
        (run.repo / "T-9").mkdir()
        (run.repo / "T-9" / "other.py").write_text("print('other')\n")
        git(run.repo, "add", "-A")
        git(run.repo, "commit", "-q", "-m", "[ADD] T-9 other")
        git(run.repo, "remote", "set-url", "origin", str(run.tmp / "gone.git"))
        git(run.other, "pull", "-q", "--rebase", "origin", "main")
        (run.other / "T-1" / "probe.py").write_text("print('v2')\n")
        git(run.other, "commit", "-q", "-am", "[IMP] T-1 probe v2")
        git(run.other, "push", "-q", "origin", "HEAD:main")
        git(run.repo, "remote", "set-url", "origin", str(run.origin))
        rc, out = run.run(mode="commit")
        expect(rc == 3 and "dry-run that one" in out and not run.ssh_log.read_text(), (rc, out))
        rc, out = run.run(mode="dry")
        expect(rc == 0 and "NOTE: the sync brought a newer" not in out and "RECORDED" in out, (rc, out))
        sha1 = subprocess.run(["sha1sum"], input="print('v2')\n", capture_output=True, text=True).stdout.split()[0]
        log = run.origin_file(f"T-1/runs/{run.origin_logs()[0]}")
        expect(f"# sha1:     {sha1}" in log, log[:400])
    scenario(check)


@case("a rebase a person has in progress in the clone is left alone; the record waits on disk")
def _():
    def check(run):
        (run.repo / "T-2").mkdir()
        (run.repo / "T-2" / "probe.py").write_text("print('T-2')\n")
        git(run.repo, "add", "-A")
        git(run.repo, "commit", "-q", "-m", "[ADD] T-2 probe")
        git(run.repo, "push", "-q", "origin", "HEAD:main")
        git(run.other, "pull", "-q", "--rebase", "origin", "main")
        (run.other / "T-1" / "probe.py").write_text("print('theirs')\n")
        git(run.other, "commit", "-q", "-am", "[IMP] theirs")
        git(run.other, "push", "-q", "origin", "HEAD:main")
        (run.repo / "T-1" / "probe.py").write_text("print('mine')\n")
        git(run.repo, "commit", "-q", "-am", "[IMP] mine")
        git(run.repo, "fetch", "-q", "origin")
        git(run.repo, "rebase", "origin/main", check=False)  # stops on the conflict, as a person would see it
        rebase_dir = run.repo / ".git" / "rebase-merge"
        expect(rebase_dir.exists(), "no rebase in progress")
        git(run.repo, "checkout", "--theirs", "T-1/probe.py")
        git(run.repo, "add", "T-1/probe.py")  # resolved, not yet continued
        rc, out = run.run(host="t1.lan", script="scripts/T-2/probe.py", mode="dry")
        expect(rc == 0 and "a rebase is in progress" in out and "RECORD_PENDING" in out, (rc, out))
        expect(rebase_dir.exists() and list((run.repo / "T-2" / "runs").glob("*_t1_dry.log")), out)
        expect(git(run.repo, "diff", "--cached", "--name-only") == "T-1/probe.py", "the person's index was touched")
    scenario(check)


@case("a RUNS.md kept by hand: the block goes under its title, a LIVE status kept, the notes untouched")
def _():
    def check(run):
        notes = "## Notes\n\nLegacy record.\n\n\n```\nkeep   these  blank lines\n\n\n```\n"
        (run.repo / "T-1" / "RUNS.md").write_text(
            "# T-1 runs\n\n<!-- runs:begin: old wording -->\n"
            "**Production (`odoo`): LIVE on 2026-10-02 06:37 UTC**, from the merged file.\n"
            "<!-- runs:end -->\n\n" + notes)
        git(run.repo, "add", "T-1/RUNS.md")
        git(run.repo, "commit", "-q", "-m", "[DOC] T-1 legacy record")
        rc, out = run.run(mode="dry")
        expect(rc == 0, (rc, out))
        md = run.origin_file("T-1/RUNS.md")
        status = [line for line in md.splitlines() if line.startswith("**Production")]
        expect(len(status) == 1 and status[0].startswith("**Production (`odoo`): LIVE on 2026-10-02 06:37 UTC**, from the merged file. Last production run: "), status)
        expect(md.endswith("<!-- runs:end -->\n\n" + notes), md)
        # a file with no block at all gets one under its title
        (run.repo / "T-1" / "RUNS.md").write_text("# T-1 runs\n\nSome notes.\n")
        subprocess.run([sys.executable, str(RUNS_MD), str(run.repo / "T-1"), "--prod-db", "odoo",
                        "--prod-hosts", "prod"], check=True)
        md = (run.repo / "T-1" / "RUNS.md").read_text()
        expect(md.startswith("# T-1 runs\n\n<!-- runs:begin") and md.endswith("<!-- runs:end -->\n\nSome notes.\n"), md)
        expect(md.count("| Dana | prod |") == 1, md)
    scenario(check)


@case("rendered without a second prod alias or test boxes, the runner passes bash -n")
def _():
    run = Run(test_ssh_hosts={}, scripts_repo_web="")
    try:
        proc = subprocess.run(["bash", "-n", str(run.runner)], capture_output=True, text=True)
        expect(proc.returncode == 0, proc.stderr)
        expect('echo "RECORD_URL=' not in run.runner.read_text() and "RECORD_COMMIT=" in run.runner.read_text(),
               "a commit link off GitHub")
    finally:
        run.cleanup()


def main():
    failures = 0
    for label, fn in CASES:
        try:
            fn()
            print(f"ok    {label}")
        except AssertionError as exc:
            failures += 1
            print(f"FAIL  {label}\n      {exc}")
    print(f"\n{len(CASES) - failures}/{len(CASES)} passed")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
