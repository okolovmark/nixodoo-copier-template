#!/usr/bin/env python3
"""Corpus for update-repos' Part 3: the scripts repo cloned into scripts/.

Run from the repo root: python3 tests/test_update_repos_scripts.py

Ticket scripts and their run records live in a repo of their own (copier answer scripts_repo),
which update-repos clones into scripts/ on a developer machine. A server checkout (odoo.conf, as
setup-prod and setup-test write it) gets no clone; a scripts/ folder the env repo used to track is
taken over in place, local changes kept; a repo the developer cannot reach leaves the rest of the
run standing. Each case renders update-repos with a stub yq (Parts 1 and 2 see empty yaml) in
front of a bare origin, and reads scripts/.
"""

import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

import jinja2

SRC = pathlib.Path("template/nix/scripts/update-repos.sh.jinja")
ANSWERS = dict(project_name="proj", odoo_version="16.0", scripts_repo="acme/proj-scripts")
# Parts 1 and 2 on empty yaml: no repos.yaml keys, one addons.yaml document without ENV.
FAKE_YQ = """#!/usr/bin/env bash
case "$*" in
  *document_index*) echo 0 ;;
  *has*) echo false ;;
esac
"""


def git(cwd, *args, check=True):
    proc = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if check and proc.returncode:
        raise AssertionError(("git", args, proc.stdout + proc.stderr))
    return proc.stdout.rstrip()


class Run:
    def __init__(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="update-repos-scripts-"))
        self.origin = self.tmp / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        seed = self.tmp / "seed"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(seed)], check=True, capture_output=True)
        for args in (("user.name", "Dana"), ("user.email", "dana@example.com"), ("commit.gpgsign", "false")):
            git(seed, "config", *args)
        (seed / "T-1").mkdir()
        (seed / "T-1" / "a.py").write_text("print('a')\n")
        (seed / "T-1" / "b.py").write_text("print('b')\n")
        (seed / "T-2").mkdir()
        (seed / "T-2" / "c.py").write_text("print('c')\n")
        git(seed, "add", "-A")
        git(seed, "commit", "-q", "-m", "seed")
        git(seed, "push", "-q", "origin", "HEAD:main")
        self.seed = seed
        self.project = self.tmp / "project"
        self.project.mkdir()
        (self.project / ".copier-answers.yml").write_text("project_name: proj\n")
        (self.project / "repos.yaml").write_text("{}\n")
        (self.project / "addons.yaml").write_text("{}\n")
        bindir = self.tmp / "bin"
        bindir.mkdir()
        (bindir / "yq").write_text(FAKE_YQ)
        (bindir / "yq").chmod(0o755)
        env = jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True,
                                 loader=jinja2.FileSystemLoader("."))
        self.script = self.tmp / "update-repos.sh"
        self.script.write_text(env.from_string(SRC.read_text()).render(
            **ANSWERS, scripts_repo_url=str(self.origin)))
        self.env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}", HOME=str(self.tmp / "home"),
                        GIT_TERMINAL_PROMPT="0", GIT_CONFIG_GLOBAL=str(self.tmp / "gitconfig"))
        (self.tmp / "gitconfig").write_text("[user]\n\tname = Lee\n\temail = lee@example.com\n[commit]\n\tgpgsign = false\n")

    def run(self):
        proc = subprocess.run(["bash", str(self.script)], cwd=self.project, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, env=self.env)
        return proc.returncode, proc.stdout + proc.stderr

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


@case("a fresh checkout gets the scripts repo cloned at scripts/, main tracking origin")
def _():
    def check(run):
        rc, out = run.run()
        expect(rc == 0 and "Cloning" in out, (rc, out))
        scripts = run.project / "scripts"
        expect((scripts / "T-1" / "a.py").read_text() == "print('a')\n", out)
        expect(git(scripts, "rev-parse", "--abbrev-ref", "@{u}") == "origin/main", out)
    scenario(check)


@case("an existing clone is pulled, a local unpushed record rebased on top and named")
def _():
    def check(run):
        run.run()
        scripts = run.project / "scripts"
        (scripts / "T-1" / "RUNS.md").write_text("# T-1 runs\n")
        git(scripts, "add", "-A")
        git(scripts, "-c", "user.name=Dana", "-c", "user.email=dana@example.com", "-c", "commit.gpgsign=false",
            "commit", "-q", "-m", "[RUN] offline record")
        (run.seed / "T-3").mkdir()
        (run.seed / "T-3" / "d.py").write_text("print('d')\n")
        git(run.seed, "add", "-A")
        git(run.seed, "commit", "-q", "-m", "colleague's script")
        git(run.seed, "push", "-q", "origin", "HEAD:main")
        rc, out = run.run()
        expect(rc == 0 and "Updating scripts" in out and "1 commit(s) not on origin/main" in out, (rc, out))
        expect((scripts / "T-3" / "d.py").exists() and (scripts / "T-1" / "RUNS.md").exists(), out)
        expect(git(scripts, "log", "-1", "--format=%s") == "[RUN] offline record", out)
    scenario(check)


@case("a scripts/ folder the env repo tracked is taken over in place, local changes kept")
def _():
    def check(run):
        scripts = run.project / "scripts"
        (scripts / "T-1").mkdir(parents=True)
        (scripts / "T-1" / "a.py").write_text("print('a')\n")            # as in the repo
        (scripts / "T-1" / "b.py").write_text("print('b, edited')\n")    # changed here
        (scripts / "T-9").mkdir()
        (scripts / "T-9" / "new.py").write_text("print('new')\n")        # never pushed
        # T-2/c.py is missing here
        rc, out = run.run()
        expect(rc == 0 and "Turning scripts into a clone" in out, (rc, out))
        status = git(scripts, "status", "--porcelain")
        expect(status.splitlines() == [" M T-1/b.py", "?? T-9/"], status)
        expect((scripts / "T-2" / "c.py").read_text() == "print('c')\n", out)
        expect((scripts / "T-1" / "b.py").read_text() == "print('b, edited')\n", out)
        expect(git(scripts, "rev-parse", "--abbrev-ref", "@{u}") == "origin/main", out)
    scenario(check)


@case("a scripts/ this repo still tracks is not adopted: its removal, pulled later, would empty the clone")
def _():
    def check(run):
        subprocess.run(["git", "init", "-q", str(run.project)], check=True)
        scripts = run.project / "scripts"
        (scripts / "T-1").mkdir(parents=True)
        (scripts / "T-1" / "a.py").write_text("print('a')\n")
        git(run.project, "add", "scripts")
        rc, out = run.run()
        expect(rc == 0 and "still tracks scripts/" in out and not (scripts / ".git").exists(), (rc, out))
        git(run.project, "rm", "-q", "-r", "--cached", "scripts")
        rc, out = run.run()
        expect(rc == 0 and "Turning scripts into a clone" in out and (scripts / ".git").exists(), (rc, out))
    scenario(check)


@case("a rebase a person has in progress in scripts/ is left alone")
def _():
    def check(run):
        run.run()
        scripts = run.project / "scripts"
        (scripts / ".git" / "rebase-merge").mkdir()
        rc, out = run.run()
        expect(rc == 0 and "rebase is in progress" in out and (scripts / ".git" / "rebase-merge").exists(), (rc, out))
    scenario(check)


@case("a server checkout (odoo.conf) gets no clone")
def _():
    def check(run):
        (run.project / "odoo.conf").write_text("[options]\n")
        rc, out = run.run()
        expect(rc == 0 and "Skipping the scripts repo" in out and not (run.project / "scripts").exists(), (rc, out))
    scenario(check)


@case("a scripts repo out of reach: a warning, the rest of the run stands, a leftover folder untouched")
def _():
    def check(run):
        shutil.rmtree(run.origin)
        rc, out = run.run()
        expect(rc == 0 and "WARNING: could not clone" in out and "aggregated successfully" in out, (rc, out))
        scripts = run.project / "scripts"
        (scripts / "T-1").mkdir(parents=True)
        (scripts / "T-1" / "a.py").write_text("print('a')\n")
        rc, out = run.run()
        expect(rc == 0 and "WARNING: could not fetch" in out, (rc, out))
        expect(not (scripts / ".git").exists() and (scripts / "T-1" / "a.py").exists(), out)
    scenario(check)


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
