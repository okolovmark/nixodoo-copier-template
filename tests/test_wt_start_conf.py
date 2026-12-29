#!/usr/bin/env python3
"""Corpus for the per-session odoo.conf that worktree-env's wt-start.sh writes.

Run from the repo root: python3 tests/test_wt_start_conf.py

The heredoc used to hardcode server_wide_modules=base,web,queue_job,
longpolling_port and db_user/db_password odoo, whatever the answers said: a
project without queue_job logged "Couldn't load module queue_job" in every
session, and Odoo 17+ got the pre-17 port name. Each case renders the script
with an answer set and reads the [options] block back.

The wt-test.sh cases run the rendered wrapper with psql and odoo stubbed, plus
its module-state query against a live PostgreSQL when one answers (else skip).
The Claude-worktree cases run the rendered wt-start.sh up to its bootstrap step,
the exposure cases all of it with its helper scripts, git and psql stubbed.
The wt-restore.sh cases run it with psql, pg_restore and odoo stubbed on a
worktree with a scripted git history. The wt-stop.sh cases share wt-test.sh's stubs.
The --env-repo cases run wt-start.sh, wt-stop.sh and wt-list.sh on a project that is
a real git repo, git stubbed for the addons repo only.
The --vanilla and --fresh cases run wt-start.sh with its helper scripts logging their calls, and
wt-init.sh with psql, systemctl and odoo stubbed.
The wt-browser.sh cases run it with playwright-cli, Chrome, ffmpeg and ffprobe stubbed, on a
PATH that holds nothing else of this machine.
The browser origin shim cases run its post_load hook on a stand-in odoo.tests.common.
CI runs this file once per push (the wt-scripts job); it needs jinja2, bash, flock and git.
"""

import ast
import itertools
import json
import os
import pathlib
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time

import jinja2

SRC = pathlib.Path(
    "template/.claude/skills"
    "/worktree-env/scripts/wt-start.sh.jinja"
)
TEST_SRC = SRC.with_name("wt-test.sh.jinja")
STOP_SRC = SRC.with_name("wt-stop.sh.jinja")
COMMON_SRC = SRC.with_name("wt-common.sh.jinja")

BASE = dict(
    odoo_version="16.0", odoo_major="16", db_user="odoo", db_password="odoo", session_port_base=2700,
    postgres_port=16432, service_suffix="", dev_service_suffix="", backup_s3_bucket="bucket", queue_job_channels="root:3",
    seed_dump_dir="backup",
)


# the templates import macros from includes/, resolved from the repo root as copier does
LOADER = jinja2.FileSystemLoader(".")


def render(**answers):
    env = jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True, loader=LOADER)
    return env.from_string(SRC.read_text()).render(**{**BASE, **answers})


def sections(text):
    return parse_conf(re.search(r'cat > "\$\w+" <<EOF\n(.*?)\nEOF\n', text, re.S).group(1))


def parse_conf(block):
    found, current = {}, None
    for line in block.splitlines():
        if re.fullmatch(r"\[[a-z_]+\]", line):
            current = found.setdefault(line[1:-1], {})
        elif line:
            key, value = line.split(" = ", 1)
            current[key] = value
    return found


def conf(text):
    return sections(text)["options"]


def render_script(src, **overrides):
    env = jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True, loader=LOADER)
    answers = dict(BASE, project_dir_var="WT_TEST_PROJECT_DIR", project_name="p", custom_repo_name="acme-addons",
                   nix_profile_rel=".nix-profile", dev_nix_profile_rel=".nix-profile", module_prefix="acme")
    return env.from_string(src.read_text()).render(**{**answers, **overrides})


CASES = []


class Skip(Exception):
    pass


def case(fn):
    CASES.append(fn)
    return fn


@case
def queue_job_is_a_server_wide_module():
    assert conf(render())["server_wide_modules"] == "base,web,queue_job"


@case
def port_name_follows_the_major():
    for major, key, other in (("16", "longpolling_port", "gevent_port"),
                              ("17", "gevent_port", "longpolling_port"),
                              ("18", "gevent_port", "longpolling_port"),
                              ("19", "gevent_port", "longpolling_port"),
                              ("20", "gevent_port", "longpolling_port")):
        c = conf(render(odoo_version=f"{major}.0", odoo_major=major))
        assert c.get(key) == "$((PORT + 1000))", (major, c)
        assert other not in c, (major, c)


@case
def db_connection_comes_from_wt_common():
    # host/port/password are wt-common's WT_* (answers by default, .env overrides);
    # the role stays the answer
    c = conf(render(db_user="erp", db_password="s3cret"))
    assert (c["db_user"], c["db_host"], c["db_port"], c["db_password"]) == \
        ("erp", "$WT_DB_HOST", "$WT_DB_PORT", "$WT_DB_PASSWORD"), c


def common_vars(env_lines=None, osrelease="6.8.0-48-generic", **answers):
    """Source the rendered wt-common.sh in bash (PROJ = a temp dir holding .env, the kernel
    release `osrelease`) and return the WT_* values and PSQL it ends up with."""
    import subprocess, tempfile
    text = jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True).from_string(
        COMMON_SRC.read_text()).render(**{**BASE, "project_dir_var": "PROJ_DIR", "project_name": "proj",
                                          "custom_repo_name": "addons", **answers})
    with tempfile.TemporaryDirectory() as d:
        if env_lines is not None:
            pathlib.Path(d, ".env").write_text("\n".join(env_lines) + "\n")
        common = pathlib.Path(d, "wt-common.sh")
        common.write_text(text)
        pathlib.Path(d, "osrelease").write_text(osrelease + "\n")
        names = ("WT_DB_HOST", "WT_DB_PORT", "WT_DB_PASSWORD", "WT_HTTP_INTERFACE", "WT_HOST_SUFFIX", "PSQL", "PGPASSWORD")
        out = subprocess.run(
            ["bash", "-c", 'set -euo pipefail; source "$1"; for v in ' + " ".join(names) + '; do printf "%s=%s\\n" "$v" "${!v}"; done; session_host wt_x',
             "_", str(common)],
            env={"PATH": os.environ["PATH"], "HOME": d, "PROJ_DIR": d, "WT_OSRELEASE": str(pathlib.Path(d, "osrelease"))},
            capture_output=True, text=True, check=True).stdout
    lines = out.splitlines()
    vals = dict(line.split("=", 1) for line in lines[:-1])
    vals["session_host"] = lines[-1]
    return vals


@case
def without_overrides_a_session_is_local():
    for env_lines in (None, ["PGHOST=elsewhere", "ODOO_URL=http://x"]):
        v = common_vars(env_lines, db_password="s3cret", postgres_port=16432)
        assert (v["WT_DB_HOST"], v["WT_DB_PORT"], v["WT_DB_PASSWORD"], v["WT_HTTP_INTERFACE"], v["WT_HOST_SUFFIX"]) == \
            ("localhost", "16432", "s3cret", "::1", "localhost"), (env_lines, v)
        assert v["PSQL"] == "psql -X -h localhost -p 16432 -U odoo" and v["PGPASSWORD"] == "s3cret", v
        assert v["session_host"] == "wt_x.localhost", v


@case
def under_wsl_a_session_listens_on_the_ipv4_loopback():
    # a browser on Windows reaches a server in WSL on 127.0.0.1 only (mirrored networking forwards no ::1)
    v = common_vars(None, osrelease="6.6.87.2-microsoft-standard-WSL2")
    assert (v["WT_HTTP_INTERFACE"], v["session_host"]) == ("127.0.0.1", "wt_x.localhost"), v
    assert common_vars(["WT_HTTP_INTERFACE=::1"], osrelease="5.15.0-Microsoft")["WT_HTTP_INTERFACE"] == "::1"


@case
def a_shared_test_server_overrides_from_dotenv():
    v = common_vars(["PGPASSWORD=ignored", "WT_DB_HOST=10.0.0.5", "WT_DB_PORT=5432", "WT_DB_PASSWORD=p=w d",
                     "WT_HTTP_INTERFACE=0.0.0.0", "WT_HOST_SUFFIX=box1.lan", "WT_EVIL=1", "#WT_DB_HOST=no"])
    assert (v["WT_DB_HOST"], v["WT_DB_PORT"], v["WT_DB_PASSWORD"], v["WT_HTTP_INTERFACE"], v["WT_HOST_SUFFIX"]) == \
        ("10.0.0.5", "5432", "p=w d", "0.0.0.0", "box1.lan"), v
    assert v["PSQL"] == "psql -X -h 10.0.0.5 -p 5432 -U odoo" and v["PGPASSWORD"] == "p=w d", v
    assert v["session_host"] == "wt_x.box1.lan", v


@case
def a_plain_login_gets_the_project_dir_exported():
    # wt-test.sh runs the odoo wrapper, which takes the cwd for the project when the
    # variable is unset: an SSH login on a test server has no dev shell to set it
    text = jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True).from_string(
        COMMON_SRC.read_text()).render(**{**BASE, "project_dir_var": "PROJ_DIR", "project_name": "proj",
                                          "custom_repo_name": "addons"})
    with tempfile.TemporaryDirectory() as d:
        common = pathlib.Path(d, "wt-common.sh")
        common.write_text(text)
        out = subprocess.run(
            ["bash", "-c", 'set -euo pipefail; source "$1"; bash -c \'printf %s "$PROJ_DIR"\'', "_", str(common)],
            env={"PATH": os.environ["PATH"], "HOME": d}, capture_output=True, text=True, check=True).stdout
    assert out == f"{d}/proj", out


def project_dir_from(common_dir, env=None):
    """Source the rendered wt-common.sh from common_dir in a clean bash; return its PROJ."""
    text = jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True).from_string(
        COMMON_SRC.read_text()).render(**{**BASE, "project_dir_var": "PROJ_DIR", "project_name": "proj",
                                          "custom_repo_name": "addons"})
    common = pathlib.Path(common_dir, "wt-common.sh")
    common.write_text(text)
    out = subprocess.run(
        ["bash", "-c", 'set -euo pipefail; source "$1"; printf %s "$PROJ"; '
         'if declare -F _wt_checkout >/dev/null; then echo " leaked"; fi', "_", str(common)],
        env={"PATH": os.environ["PATH"], **(env or {})}, capture_output=True, text=True, check=True).stdout
    return out


def git_checkout(path):
    path.mkdir(parents=True)
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.test", "-C", str(path)]
    subprocess.run([*git, "init", "-q"], check=True)
    scripts = path / ".claude/skills/worktree-env/scripts"
    scripts.mkdir(parents=True)
    (scripts / ".keep").write_text("")
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "init"], check=True)
    return git, scripts


@case
def without_the_variable_the_project_is_the_checkout_the_scripts_are_in():
    # Run from another project's shell the variable is unset, and $HOME/<name> is a
    # guess: projects kept under ~/projects sent wt-start.sh to a directory that did not
    # exist, where it created .worktrees/ and failed on the missing odoo-bin.
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp).resolve()
        _, scripts = git_checkout(root / "projects/proj")
        assert project_dir_from(scripts, {"HOME": str(root)}) == f"{root}/projects/proj"


@case
def a_worktree_of_the_project_still_names_the_main_checkout():
    # .worktrees/_envrepo/<slug> and Claude worktrees carry the scripts too; the envs,
    # the symlink farm and the dump stay with the main checkout
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp).resolve()
        git, _ = git_checkout(root / "projects/proj")
        linked = root / "projects/proj/.worktrees/_envrepo/x"
        subprocess.run([*git, "worktree", "add", "-q", "-b", "x", str(linked)], check=True)
        scripts = linked / ".claude/skills/worktree-env/scripts"
        env = {"HOME": str(root), "GIT_DIR": str(root / "elsewhere")}  # a hook's GIT_DIR is ignored
        assert project_dir_from(scripts, env) == f"{root}/projects/proj"


@case
def the_variable_wins_over_the_checkout():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp).resolve()
        _, scripts = git_checkout(root / "proj")
        assert project_dir_from(scripts, {"HOME": str(root), "PROJ_DIR": "/srv/proj"}) == "/srv/proj"


@case
def every_database_drop_goes_through_drop_db():
    # WITH (FORCE) errors for a non-superuser role as soon as an autovacuum worker
    # sits on the DB (fresh restore on a shared server); only drop_db falls back
    env = jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True)
    for name in ("wt-restore.sh.jinja", "wt-stop.sh.jinja"):
        text = env.from_string(SRC.with_name(name).read_text()).render(**{**BASE, "project_dir_var": "PROJ_DIR"})
        assert "WITH (FORCE)" not in text, name
        assert "drop_db " in text, name
    common = COMMON_SRC.read_text()
    body = common[common.index("drop_db() {"):]
    body = body[:body.index("\n}\n")]
    assert body.index("WITH (FORCE)") < body.index("usename=current_user") < body.rindex("IF EXISTS $1;"), body


@case
def no_report_url_option():
    assert "report_url" not in conf(render())


@case
def report_url_param_pinned_before_the_restart():
    text = render()
    marker = "VALUES ('report.url', 'http://$HOST:$PORT')"
    assert marker in text, "wt-start does not pin report.url"
    pin = text.index(marker)
    assert text.index('bash "$WT_SCRIPT_DIR/wt-restore.sh"') < pin < text.index("systemctl --user restart"), \
        "report.url must be pinned after the restore and before the restart"


@case
def the_host_names_the_database():
    # http://wt_<slug>.localhost:<port>: %d is the first label of the Host, and
    # *.localhost resolves to ::1, the only interface a session listens on (a
    # prod copy with admin/admin stays off the LAN)
    # (locally; a shared test server moves both through WT_HTTP_INTERFACE / WT_HOST_SUFFIX)
    c = conf(render())
    assert (c["dbfilter"], c["http_interface"]) == ("^%d\\$", "$WT_HTTP_INTERFACE"), c
    text = render()
    assert 'HOST="$(session_host "$DB")"' in text
    assert 'echo "URL: http://$HOST:$PORT/web"' in text


@case
def no_attachment_seed_from_a_main_database():
    assert "SEED_FILESTORE" not in render()


@case
def the_queue_job_runner_reaches_the_session():
    # the runner's job URL is http://<host>:<port>/queue_job/runjob: left to http_interface
    # the host is ::1 (an invalid URL host), and only the DB-named host passes ^%d$
    c = sections(render())["queue_job"]
    assert c == {"channels": "root:3", "host": "$HOST", "port": "$PORT"}, c


@case
def queue_job_channels_follow_the_answer():
    # a channel with a capacity of its own (root.ai_help:2) is an answer, not a prod-only edit
    c = sections(render(queue_job_channels="root:3,root.ai_help:2"))["queue_job"]
    assert c["channels"] == "root:3,root.ai_help:2", c


@case
def a_test_run_talks_to_ipv4_loopback_with_the_session_db():
    text = render_script(TEST_SRC)
    assert 'ODOO_BIN="$ODOO_PROFILE/bin/odoo"' in text, text
    run = text[text.index('ODOO=("$ODOO_BIN"'):]
    for flag in ('-c "$CONF"', "--http-interface 127.0.0.1", '--http-port "$PORT"', '--db-filter "^${DB}\\$"'):
        assert flag in run[:run.index(")\n")], (flag, run)
    assert 'exec "${ODOO[@]}" "$@"' in run and '"$@" <&0 >&7 2>&1 7>&- &' in run, run


# what `odoo server --help` prints, captured from Odoo 16 and 19: wt-test.sh reads its options from it
SERVER_HELP = {major: pathlib.Path(f"tests/fixtures/odoo-{major}-server-help.txt").resolve() for major in ("16", "19")}


def stub(argv_file, body):
    return f'#!/usr/bin/env bash\nprintf "%s\\n" "$@" > "{argv_file}"\n{body}'


def read_argv(path):
    return path.read_text().splitlines() if path.exists() else None


def psql_vars(argv):
    return dict(argv[i + 1].split("=", 1) for i, arg in enumerate(argv or []) if arg == "-v")


def wt_test_project(root, odoo_body, missing="", psql_rc=0, psql_body="", python_body="", systemctl_body="",
                    major="16"):
    """Lay out a project at `root` with the rendered wt-test.sh and wt-stop.sh for slug `x`,
    psql, odoo and systemctl stubbed.

    The psql stub runs `psql_body`, answers the module-state query with `missing`
    and exits `psql_rc`; the odoo stub answers `server --help` as Odoo `major` does and
    otherwise runs `odoo_body`, systemctl `systemctl_body`. With `python_body`, a
    python3 on PATH runs it before the real one. Returns the command of a run and
    its environment.
    """
    scripts, bin_dir, odoo_bin = root / "scripts", root / "bin", root / ".nix-profile/bin"
    for d in (scripts, bin_dir, odoo_bin, root / ".worktrees/_env/x"):
        d.mkdir(parents=True)
    (root / ".worktrees/_env/x/odoo.conf").write_text("[options]\n")
    for src in (TEST_SRC, STOP_SRC, COMMON_SRC):
        (scripts / src.name.removesuffix(".jinja")).write_text(render_script(src))
    (scripts / "wt-mail.sh").write_text(f'echo "wt-mail.sh $*" >> {root / "mail.log"}\n')
    (bin_dir / "psql").write_text(stub(root / "psql.argv", f"{psql_body}cat > /dev/null\n"
                                                           f"printf '%s' {shlex.quote(missing)}\nexit {psql_rc}\n"))
    (odoo_bin / "odoo").write_text(stub(root / "odoo.argv", odoo_body).replace(
        "\n", f'\n[ "$*" != "server --help" ] || exec cat {SERVER_HELP[major]}\n', 1))
    (bin_dir / "python3").write_text(f'#!/usr/bin/env bash\n{python_body}exec {shlex.quote(sys.executable)} "$@"\n')
    (bin_dir / "systemctl").write_text(f"#!/usr/bin/env bash\n{systemctl_body}")
    for f in (bin_dir / "psql", odoo_bin / "odoo", bin_dir / "python3", bin_dir / "systemctl"):
        f.chmod(0o755)
    env = {**os.environ, "HOME": str(root), "WT_TEST_PROJECT_DIR": str(root), "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    return ["bash", str(scripts / "wt-test.sh"), "x"], env


def run_wt_test(args, missing="", psql_rc=0, odoo_out="", odoo_rc=0, major="16"):
    """Run the rendered wt-test.sh for slug `x` with psql and odoo stubbed.

    The odoo stub logs `odoo_out` to stderr, as Odoo does, and exits `odoo_rc`; its
    `server --help` is Odoo `major`'s. Returns (exit code, stdout+stderr, psql argv,
    odoo argv), an argv being None when that program did not run.
    """
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = wt_test_project(root, f'printf "%s\\n" {shlex.quote(odoo_out)} >&2\nexit {odoo_rc}\n',
                                   missing, psql_rc, major=major)
        proc = subprocess.run([*cmd, *args], capture_output=True, text=True, env=env)
        return (proc.returncode, proc.stdout + proc.stderr,
                read_argv(root / "psql.argv"), read_argv(root / "odoo.argv"))


RESULT = "INFO wt_x odoo.tests.result: {} failed, 0 error(s) of {} tests when loading database 'wt_x'"


def wait_for(predicate, what, timeout=10):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out waiting for {what}")
        time.sleep(0.02)


def start_bg(cmd, env, out_path):
    """Start `cmd` in its own process group, its output going to `out_path`."""
    with open(out_path, "w") as out:
        return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, env=env,
                                start_new_session=True)


def finish_bg(procs, timeout=30):
    """Wait for `procs`; any still running after `timeout` is killed with its group and fails."""
    hung = []
    for proc in procs:
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            hung.append(proc.args)
    assert not hung, f"hung for {timeout}s: {hung}"


TEE_RUN = ["-u", "acme_mod", "--test-enable"]
EXEC_RUN = ["-u", "acme_mod", "--test-file", "acme_mod/tests/test_x.py"]


@case
def a_second_run_on_the_env_waits_for_the_first():
    # either path holding, the tee one (test count) and the exec one (Odoo inherits fd 9)
    for holder_args, waiter_args in ((TEE_RUN, EXEC_RUN), (EXEC_RUN, TEE_RUN)):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            events, release = root / "events", root / "release"
            cmd, env = wt_test_project(
                root, f'echo "start $$" >> {events}\nwhile [ ! -e {release} ]; do sleep 0.02; done\n'
                      f'echo "end $$" >> {events}\nprintf "%s\\n" {shlex.quote(RESULT.format(0, 1))} >&2\n',
                psql_body=f'echo "psql $$" >> {events}\n',
                python_body=f'case "$*" in *socket*) echo "port $$" >> {events} ;; esac\n')
            outs = [root / "holder.out", root / "waiter.out"]
            runs = [start_bg([*cmd, *holder_args], env, outs[0])]
            try:
                wait_for(lambda: events.exists() and "start" in events.read_text(), "the holder's Odoo")
                runs.append(start_bg([*cmd, *waiter_args], env, outs[1]))
                wait_for(lambda: "waiting" in outs[1].read_text(), "the waiter's waiting line")
            finally:
                release.touch()
                finish_bg(runs)
            texts = [out.read_text() for out in outs]
            log = [line.split() for line in events.read_text().splitlines()]
            assert [run.returncode for run in runs] == [0, 0], texts
            # the waiter's module-state check waits for the holder (it may install a module),
            # and so does its port pick (a port picked before a long wait may be taken by then)
            assert [kind for kind, _pid in log] == ["psql", "port", "start", "end"] * 2, (log, texts)
            assert log[2][1] == log[3][1] and log[6][1] == log[7][1], log
            assert f"(pid {runs[0].pid}: " in texts[1] and "waiting" not in texts[0], texts


@case
def a_run_wrapped_in_the_env_lock_runs_under_it():
    for wrapper in (["flock", "{lock}"], ["flock", "-o", "{lock}"],
                    ["bash", "-c", 'exec 8>>"$0"; flock 8; "$@"', "{lock}"],
                    ["bash", "-c", 'exec 8>>"$0"; flock 8; exec "$@"', "{lock}"]):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            lock = root / ".worktrees/_env/x/test.lock"
            cmd, env = wt_test_project(root, f'printf "%s\\n" {shlex.quote(RESULT.format(0, 1))} >&2\n')
            run = start_bg([*(arg.format(lock=lock) for arg in wrapper), *cmd, *TEE_RUN], env, root / "out")
            finish_bg([run], timeout=20)
            out = (root / "out").read_text()
            assert run.returncode == 0 and "running under its lock" in out and "waiting" not in out, (wrapper, out)
            assert RESULT.format(0, 1) in out, (wrapper, out)


@case
def a_lock_held_by_a_command_beside_the_run_is_waited_for_and_named():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        lock, held, release = root / ".worktrees/_env/x/test.lock", root / "held", root / "release"
        cmd, env = wt_test_project(root, f'printf "%s\\n" {shlex.quote(RESULT.format(0, 1))} >&2\n')
        procs = [start_bg(["flock", str(lock), "sh", "-c", f"touch {held}; while [ ! -e {release} ]; do sleep 0.02; done"],
                          env, root / "holder.out")]
        try:
            wait_for(held.exists, "the hand-run holder")
            procs.append(start_bg([*cmd, *TEE_RUN], env, root / "out"))
            wait_for(lambda: "waiting" in (root / "out").read_text(), "the run's waiting line")
        finally:
            release.touch()
            finish_bg(procs)
        out = (root / "out").read_text()
        assert procs[1].returncode == 0 and f"(pid {procs[0].pid}: flock {lock} sh -c" in out, out


@case
def a_lone_run_holds_the_env_test_lock_without_waiting():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        lock = root / ".worktrees/_env/x/test.lock"
        cmd, env = wt_test_project(root, f'flock -n {lock} true || echo "lock held" >&2\n'
                                         f'printf "%s\\n" {shlex.quote(RESULT.format(0, 2))} >&2\n')
        proc = subprocess.run([*cmd, "--test-enable"], capture_output=True, text=True, env=env)
        out = proc.stdout + proc.stderr
        assert proc.returncode == 0 and "lock held" in out and "waiting" not in out, (proc.returncode, out)


def hold_lock(lock, env, out, held, release, then=""):
    """A command beside the runs holding `lock` until `release` exists, running `then` before it lets go."""
    return start_bg(["flock", str(lock), "sh", "-c",
                     f"touch {held}; while [ ! -e {release} ]; do sleep 0.02; done; {then}"], env, out)


@case
def wt_stop_waits_for_a_test_run_on_the_env_then_tears_down():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        events, release, env_dir = root / "events", root / "release", root / ".worktrees/_env/x"
        cmd, env = wt_test_project(
            root, f'echo "start $$" >> {events}\nwhile [ ! -e {release} ]; do sleep 0.02; done\necho "end $$" >> {events}\n',
            psql_body=f'echo "psql $*" >> {events}\n', systemctl_body=f'echo "systemctl $*" >> {events}\n')
        outs = [root / "test.out", root / "stop.out"]
        procs = [start_bg([*cmd, *EXEC_RUN], env, outs[0])]
        try:
            wait_for(lambda: events.exists() and "start" in events.read_text(), "the test run's Odoo")
            procs.append(start_bg(["bash", str(root / "scripts/wt-stop.sh"), "x"], env, outs[1]))
            wait_for(lambda: "waiting" in outs[1].read_text(), "wt-stop's waiting line")
            text = events.read_text()
            assert "DROP DATABASE" not in text and "systemctl" not in text and env_dir.is_dir(), text
        finally:
            release.touch()
            finish_bg(procs)
        out, log = outs[1].read_text(), events.read_text().splitlines()
        assert procs[1].returncode == 0 and "STATUS: removed" in out and not env_dir.exists(), out
        assert f"(pid {procs[0].pid}: " in out and "then stopping the env" in out, out
        end = next(i for i, line in enumerate(log) if line.startswith("end "))
        assert all(i > end for i, line in enumerate(log)
                   if "pg_database" in line or "DROP DATABASE" in line or "systemctl" in line), log
        assert any(line.startswith("systemctl --user stop odoo-wt@x.service") for line in log), log


@case
def a_worktree_dirtied_while_wt_stop_waits_is_kept():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        events, held, release, worktree = root / "events", root / "held", root / "release", root / ".worktrees/x"
        cmd, env = wt_test_project(root, "", psql_body=f'echo "psql $*" >> {events}\n')
        worktree.mkdir()
        git(worktree, "init", "-qb", "main")
        commit(worktree, "2026-10-01", {"acme_a/__manifest__.py": "{}\n"})
        procs = [hold_lock(root / ".worktrees/_env/x/test.lock", env, root / "holder.out", held, release)]
        try:
            wait_for(held.exists, "the test run")
            procs.append(start_bg(["bash", str(root / "scripts/wt-stop.sh"), "x"], env, root / "out"))
            wait_for(lambda: "waiting" in (root / "out").read_text(), "wt-stop's waiting line")
            (worktree / "acme_a/models.py").write_text("a\n")
        finally:
            release.touch()
            finish_bg(procs)
        out = (root / "out").read_text()
        assert procs[1].returncode == 0 and "DIRTY-kept" in out, out
        assert not events.exists() and (root / ".worktrees/_env/x/odoo.conf").exists(), out


@case
def a_run_still_waiting_when_the_env_is_stopped_exits_without_odoo():
    # the env removed (as wt-stop leaves it), removed and re-created (a wt-start of the slug
    # since), and its conf deleted by hand
    for then in ("rm -rf {env}", "rm -rf {env}; mkdir {env}; echo '[options]' > {env}/odoo.conf; : > {env}/test.lock",
                 "rm {env}/odoo.conf"):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            env_dir, held, release = root / ".worktrees/_env/x", root / "held", root / "release"
            cmd, env = wt_test_project(root, "")
            procs = [hold_lock(env_dir / "test.lock", env, root / "holder.out", held, release,
                               then.format(env=shlex.quote(str(env_dir))))]
            try:
                wait_for(held.exists, "the holder")
                procs.append(start_bg([*cmd, *TEE_RUN], env, root / "out"))
                wait_for(lambda: "waiting" in (root / "out").read_text(), "the run's waiting line")
            finally:
                release.touch()
                finish_bg(procs)
            out = (root / "out").read_text()
            assert procs[1].returncode == 1 and "env x was stopped while this run waited" in out, (then, out)
            assert read_argv(root / "odoo.argv") is None and read_argv(root / "psql.argv") is None, (then, out)


@case
def a_run_that_cannot_take_the_env_lock_says_so_without_odoo():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = wt_test_project(root, "")
        (root / ".worktrees/_env/x/test.lock").mkdir()
        proc = subprocess.run([*cmd, *TEE_RUN], capture_output=True, text=True, env=env, timeout=20)
        out = proc.stdout + proc.stderr
        assert proc.returncode == 1 and "cannot take" in out and "was stopped" not in out, out
        assert read_argv(root / "odoo.argv") is None and read_argv(root / "psql.argv") is None, out


def stop_project(root):
    """wt_test_project with psql and systemctl logging to root/events; returns wt-stop's command,
    its environment and the events file."""
    events = root / "events"
    _cmd, env = wt_test_project(root, "", psql_body=f'echo "psql $*" >> {events}\n',
                                systemctl_body=f'echo "systemctl $*" >> {events}\n')
    return ["bash", str(root / "scripts/wt-stop.sh"), "x"], env, events


@case
def wt_stop_waits_again_for_a_run_on_an_env_recreated_while_it_waited():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        env_dir, out = root / ".worktrees/_env/x", root / "stop.out"
        held, release, recreated = root / "held", root / "release", root / "recreated"
        held_new, release_new = root / "held_new", root / "release_new"
        cmd, env, events = stop_project(root)
        quoted = shlex.quote(str(env_dir))
        # the old env's run lets go only once a run on the re-created env holds the new lock
        procs = [hold_lock(env_dir / "test.lock", env, root / "old.out", held, release,
                           f"rm -rf {quoted}; mkdir {quoted}; touch {recreated}; "
                           f"while [ ! -e {held_new} ]; do sleep 0.02; done")]
        try:
            wait_for(held.exists, "the old env's run")
            procs.append(start_bg(cmd, env, out))
            wait_for(lambda: "waiting" in out.read_text(), "wt-stop's waiting line")
            release.touch()
            wait_for(recreated.exists, "the re-created env")
            procs.append(hold_lock(env_dir / "test.lock", env, root / "new.out", held_new, release_new))
            wait_for(lambda: out.read_text().count("waiting for it to end") == 2, "wt-stop's wait on the new env")
            assert env_dir.is_dir() and not events.exists(), (out.read_text(), env_dir.is_dir())
        finally:
            release.touch()
            held_new.touch()
            release_new.touch()
            finish_bg(procs)
        text = out.read_text()
        assert procs[1].returncode == 0 and "STATUS: removed" in text and not env_dir.exists(), text
        assert f"(pid {procs[2].pid}: flock " in text and "was removed while" not in text, text


@case
def wt_stop_whose_env_is_removed_while_it_waits_says_so_and_finishes():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        env_dir, out, held, release = root / ".worktrees/_env/x", root / "stop.out", root / "held", root / "release"
        cmd, env, events = stop_project(root)
        procs = [hold_lock(env_dir / "test.lock", env, root / "holder.out", held, release,
                           f"rm -rf {shlex.quote(str(env_dir))}")]
        try:
            wait_for(held.exists, "the test run")
            procs.append(start_bg(cmd, env, out))
            wait_for(lambda: "waiting" in out.read_text(), "wt-stop's waiting line")
        finally:
            release.touch()
            finish_bg(procs)
        text = out.read_text()
        assert procs[1].returncode == 0 and "env x was removed while this waited" in text, text
        assert "STATUS: removed (x)" in text and not env_dir.exists() and "systemctl --user stop" in events.read_text()


@case
def wt_stop_that_cannot_lock_the_env_leaves_it_and_its_service():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, events = stop_project(root)
        (root / ".worktrees/_env/x/test.lock").mkdir()
        run = start_bg(cmd, env, root / "out")
        finish_bg([run], timeout=20)
        out = (root / "out").read_text()
        assert run.returncode == 1 and "cannot take" in out and "STATUS: removed" not in out, out
        assert (root / ".worktrees/_env/x/odoo.conf").exists() and not events.exists(), out


@case
def wt_stop_whose_lock_wait_fails_with_the_env_gone_removes_the_rest():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, events = stop_project(root)
        env_dir, flock = root / ".worktrees/_env/x", root / "bin/flock"
        # the lock looks held, and its wait fails once something else removed the env
        flock.write_text(f'#!/usr/bin/env bash\ncase "$*" in\n  "-n 9") exit 1 ;;\n'
                         f'  9) rm -rf {shlex.quote(str(env_dir))}; exit 1 ;;\nesac\n'
                         f'exec {shlex.quote(shutil.which("flock"))} "$@"\n')
        flock.chmod(0o755)
        run = start_bg(cmd, env, root / "out")
        finish_bg([run], timeout=20)
        out = (root / "out").read_text()
        assert run.returncode == 0 and "STATUS: removed (x)" in out and "cannot take" not in out, out
        assert not env_dir.exists() and "systemctl --user stop odoo-wt@x.service" in events.read_text(), out


@case
def a_symlinked_test_lock_is_taken_by_a_run():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = wt_test_project(root, "")
        (root / ".worktrees/_env/x/test.lock").symlink_to(root / "elsewhere.lock")
        run = start_bg([*cmd, *EXEC_RUN], env, root / "out")
        finish_bg([run], timeout=20)
        out = (root / "out").read_text()
        assert run.returncode == 0 and read_argv(root / "odoo.argv") is not None and "stopped" not in out, out


@case
def a_run_wrapped_in_flock_on_a_symlinked_test_lock_runs_under_it():
    # flock(1) locks what the link points to: compared with the link's own inode the run
    # did not see its wrapper holding the lock and waited on it forever
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = wt_test_project(root, f'printf "%s\\n" {shlex.quote(RESULT.format(0, 1))} >&2\n')
        lock = root / ".worktrees/_env/x/test.lock"
        lock.symlink_to(root / "elsewhere.lock")
        run = start_bg(["flock", str(lock), *cmd, *TEE_RUN], env, root / "out")
        finish_bg([run], timeout=20)
        out = (root / "out").read_text()
        assert run.returncode == 0 and "running under its lock" in out and "waiting" not in out, out


@case
def the_holder_of_a_symlinked_test_lock_is_named():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        held, release = root / "held", root / "release"
        cmd, env = wt_test_project(root, f'printf "%s\\n" {shlex.quote(RESULT.format(0, 1))} >&2\n')
        lock = root / ".worktrees/_env/x/test.lock"
        lock.symlink_to(root / "elsewhere.lock")
        procs = [hold_lock(lock, env, root / "holder.out", held, release)]
        try:
            wait_for(held.exists, "the hand-run holder")
            procs.append(start_bg([*cmd, *TEE_RUN], env, root / "out"))
            wait_for(lambda: "waiting" in (root / "out").read_text(), "the run's waiting line")
        finally:
            release.touch()
            finish_bg(procs)
        out = (root / "out").read_text()
        assert procs[1].returncode == 0 and f"(pid {procs[0].pid}: flock {lock} sh -c" in out, out


@case
def a_symlinked_test_lock_is_taken_by_wt_stop():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, _events = stop_project(root)
        env_dir, target = root / ".worktrees/_env/x", root / "elsewhere.lock"
        (env_dir / "test.lock").symlink_to(target)
        run = start_bg(cmd, env, root / "out")
        finish_bg([run], timeout=20)
        out = (root / "out").read_text()
        assert run.returncode == 0 and "STATUS: removed (x)" in out and not env_dir.exists(), out
        assert target.is_file(), "the link removed, not what it points to"


@case
def wt_stop_waits_for_a_restore_building_the_env():
    # it dropped <DB>_restoring and removed the env dir under a restore in flight
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, events = stop_project(root)
        env_dir, held, release, out = root / ".worktrees/_env/x", root / "held", root / "release", root / "out"
        procs = [hold_lock(env_dir / "start.lock", env, root / "holder.out", held, release)]
        try:
            wait_for(held.exists, "the restore")
            procs.append(start_bg(cmd, env, out))
            wait_for(lambda: "waiting" in out.read_text(), "wt-stop's waiting line")
            assert not events.exists() and env_dir.is_dir(), out.read_text()
        finally:
            release.touch()
            finish_bg(procs)
        text = out.read_text()
        assert procs[1].returncode == 0 and "STATUS: removed (x)" in text and not env_dir.exists(), text
        assert f"start.lock (pid {procs[0].pid}: flock " in text and "then stopping the env" in text, text
        assert "DROP DATABASE IF EXISTS wt_x_restoring" in events.read_text(), text


@case
def wt_stop_drops_the_db_a_start_it_waited_for_recorded():
    # the name was read before the wait: the old one was dropped, the new DB left behind
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, events = stop_project(root)
        env_dir, held, release, out = root / ".worktrees/_env/x", root / "held", root / "release", root / "out"
        procs = [hold_lock(env_dir / "start.lock", env, root / "holder.out", held, release,
                           f"echo wt_x_102826 > {shlex.quote(str(env_dir / 'db'))}")]
        try:
            wait_for(held.exists, "the start")
            procs.append(start_bg(cmd, env, out))
            wait_for(lambda: "waiting" in out.read_text(), "wt-stop's waiting line")
        finally:
            release.touch()
            finish_bg(procs)
        log = events.read_text()
        assert procs[1].returncode == 0 and "DROP DATABASE IF EXISTS wt_x_102826_restoring" in log, log
        assert "wt_x_restoring" not in log, log


@case
def wt_stop_moves_the_env_aside_before_deleting_it():
    # deleted in place, its lock files went first and a newcomer took fresh ones mid-teardown
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, _events = stop_project(root)
        env_dir, mid, release, out = root / ".worktrees/_env/x", root / "mid", root / "release", root / "out"
        rm = root / "bin/rm"
        rm.write_text(f'#!/usr/bin/env bash\ncase "$*" in *.stopping-x-*) touch {mid}\n'
                      f'  while [ ! -e {release} ]; do sleep 0.02; done ;; esac\nexec {shutil.which("rm")} "$@"\n')
        rm.chmod(0o755)
        run = start_bg(cmd, env, out)
        try:
            wait_for(mid.exists, "the deletion")
            assert not env_dir.exists() and len(list(env_dir.parent.glob(".stopping-x-*"))) == 1, out.read_text()
        finally:
            release.touch()
            finish_bg([run])
        assert run.returncode == 0 and not list(env_dir.parent.iterdir()), list(env_dir.parent.iterdir())


@case
def wt_stop_without_an_env_dir_removes_the_rest_without_a_lock():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, events = stop_project(root)
        shutil.rmtree(root / ".worktrees/_env/x")
        run = start_bg(cmd, env, root / "out")
        finish_bg([run], timeout=20)
        lines = (root / "out").read_text().splitlines()
        assert run.returncode == 0 and len(lines) == 1 and lines[0].startswith("STATUS: removed (x)"), lines
        assert not (root / ".worktrees/_env/x").exists() and "DROP DATABASE IF EXISTS wt_x_restoring" in events.read_text()


@case
def a_caller_holding_the_env_lock_does_not_deadlock_wt_stop_or_the_restore():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = wt_test_project(root, "")
        lock = root / ".worktrees/_env/x/test.lock"
        run = start_bg(["flock", str(lock), "bash", str(root / "scripts/wt-stop.sh"), "x"], env, root / "out")
        finish_bg([run], timeout=20)
        out = (root / "out").read_text()
        assert run.returncode == 0 and "running under its lock" in out and "STATUS: removed" in out, out
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, _calls = wt_restore_project(root, exists="1", neutralized="")
        run = start_bg(["flock", str(root / ".worktrees/_env/x/test.lock"), *cmd], env, root / "out")
        finish_bg([run], timeout=20)
        out = (root / "out").read_text()
        assert run.returncode == 0 and "running under its lock" in out and "db-ready" in out, out


@case
def a_restore_waits_for_another_holding_the_start_lock_and_runs_silently_under_its_caller():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, calls = wt_restore_project(root)
        held, release, out = root / "held", root / "release", root / "out"
        procs = [hold_lock(root / ".worktrees/_env/x/start.lock", env, root / "holder.out", held, release)]
        try:
            wait_for(held.exists, "the other start")
            procs.append(start_bg(cmd, env, out))
            wait_for(lambda: "waiting" in out.read_text(), "the restore's waiting line")
            assert not calls.exists(), calls.read_text()
        finally:
            release.touch()
            finish_bg(procs)
        text = out.read_text()
        assert procs[1].returncode == 0 and "then restoring wt_x" in text and "db-ready" in text, text
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, _calls = wt_restore_project(root)
        run = start_bg(["flock", str(root / ".worktrees/_env/x/start.lock"), *cmd], env, root / "out")
        finish_bg([run], timeout=20)
        text = (root / "out").read_text()
        assert run.returncode == 0 and "db-ready" in text and "start.lock" not in text, text


@case
def a_restore_of_an_env_that_does_not_exist_says_so():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, calls = wt_restore_project(root)
        shutil.rmtree(root / ".worktrees/_env/x")
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=20)
        out = proc.stdout + proc.stderr
        assert proc.returncode == 1 and "no env x" in out and not calls.exists(), out


def env_repo_stop_project(root):
    """stop_project in a project that is a git repo with an env-repo worktree for slug x."""
    cmd, env, events = stop_project(root)
    git(root, "init", "-qb", "main")
    (root / "README.md").write_text("a\n")
    git(root, "add", "README.md")
    git(root, "commit", "-qm", "init")
    git(root, "worktree", "add", "-qb", "x", str(root / ".worktrees/_envrepo/x"))
    return cmd, env, events


@case
def wt_stop_removes_a_clean_env_repo_worktree_and_keeps_its_branch():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, _events = env_repo_stop_project(root)
        tree = root / ".worktrees/_envrepo/x"
        git(tree, "commit", "-q", "--allow-empty", "-m", "the task's script")
        run = subprocess.run(cmd, capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=60)
        out = run.stdout + run.stderr
        assert run.returncode == 0 and "STATUS: removed (x) — worktree + env-repo worktree" in out, out
        assert not tree.exists() and not (root / ".worktrees/_env/x").exists(), out
        log = subprocess.run(["git", "-C", str(root), "log", "-1", "--format=%s", "x"],
                             capture_output=True, text=True, check=True).stdout.strip()
        assert log == "the task's script", "the branch keeps its commits"


@case
def wt_stop_keeps_everything_while_the_env_repo_worktree_is_dirty():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, events = env_repo_stop_project(root)
        tree = root / ".worktrees/_envrepo/x"
        (tree / "scripts").mkdir()
        (tree / "scripts/fix.py").write_text("pass\n")
        run = subprocess.run(cmd, capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=60)
        out = run.stdout + run.stderr
        assert run.returncode == 0 and f"DIRTY-kept ({tree})" in out, out
        assert (tree / "scripts/fix.py").exists() and (root / ".worktrees/_env/x/odoo.conf").exists(), out
        assert "DROP DATABASE" not in (events.read_text() if events.exists() else ""), out


@case
def wt_list_shows_the_env_repo_worktree_state():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        _cmd, env, _events = env_repo_stop_project(root)
        (root / "bin/systemctl").write_text("#!/usr/bin/env bash\necho inactive\nexit 3\n")  # as systemctl does
        (root / "scripts/wt-list.sh").write_text(render_script(SRC.with_name("wt-list.sh.jinja")))
        rows = {}
        for when in ("clean", "dirty"):
            if when == "dirty":
                (root / ".worktrees/_envrepo/x/draft.py").write_text("wip\n")
            run = subprocess.run(["bash", str(root / "scripts/wt-list.sh")], capture_output=True, text=True,
                                 env=env, stdin=subprocess.DEVNULL, timeout=60)
            assert run.returncode == 0, run.stdout + run.stderr
            rows[when] = [line.split() for line in run.stdout.splitlines()]
        assert rows["clean"][0][-2:] == ["WORKTREE", "ENVREPO"], rows
        assert rows["clean"][1] == ["x", "?", "wt_x", "inactive", "none", "clean"], rows
        assert rows["dirty"][1][-1] == "dirty", rows


@case
def a_vanilla_env_is_listed_as_such_never_restored_and_stopped_without_a_branch():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, events = stop_project(root)
        env_dir = root / ".worktrees/_env/x"
        (env_dir / "vanilla").write_text("")
        for name in ("wt-list.sh", "wt-restore.sh"):
            (root / "scripts" / name).write_text(render_script(SRC.with_name(f"{name}.jinja")))
        run = subprocess.run(["bash", str(root / "scripts/wt-list.sh")], capture_output=True, text=True, env=env,
                             stdin=subprocess.DEVNULL, timeout=60)
        rows = [line.split() for line in run.stdout.splitlines()]
        assert run.returncode == 0 and rows[1][0] == "x" and rows[1][4:] == ["vanilla", "none"], rows
        run = subprocess.run(["bash", str(root / "scripts/wt-restore.sh"), "x"], capture_output=True, text=True,
                             env=env, stdin=subprocess.DEVNULL, timeout=60)
        out = run.stdout + run.stderr
        assert run.returncode == 1 and "env x is vanilla" in out, out
        assert "psql" not in (events.read_text() if events.exists() else ""), "nothing restored"
        run = subprocess.run(cmd, capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=60)
        out = run.stdout + run.stderr
        assert run.returncode == 0 and "STATUS: removed (x) — vanilla env + DB dropped\n" in out, out
        assert not env_dir.exists(), out


@case
def an_update_of_a_module_the_db_lacks_stops_before_odoo():
    rc, out, psql, odoo = run_wt_test(["-u", "acme_new", "--test-enable", "--test-tags", "/acme_new"],
                                      missing="acme_new uninstalled\n")
    assert (rc, psql_vars(psql).get("modules"), odoo) == (2, "acme_new", None), (rc, psql, odoo, out)
    assert "acme_new is uninstalled in wt_x" in out and "-i acme_new" in out, out


@case
def every_update_and_init_spelling_reaches_the_module_check():
    # optparse keeps the last of a repeated option, so Odoo updates d and installs g only
    for major in ("16", "19"):
        for args, expected in ((["-u", "a,b", "--test-tags=/a"], ("a,b", "")),
                               (["--update=c", "-i", "e", "--test-enable"], ("c", "e")),
                               (["-ud", "--init=f", "--test-enable"], ("d", "f")),
                               (["-u", "a,b", "--update=c", "-ud", "-i", "e", "--init=f", "-ig", "--test-tags=/a"],
                                ("d", "g")),
                               (["--upd", "h", "--in", "k", "--test-en"], ("h", "k"))):
            _rc, out, psql, _odoo = run_wt_test(args, odoo_out=RESULT.format(0, 3), major=major)
            found = psql_vars(psql)
            assert (found.get("modules"), found.get("init", "")) == expected, (major, args, psql, out)


@case
def a_value_of_another_option_is_no_update():
    # --test-tags takes the next argument whatever it looks like; Odoo updates nothing here
    for args in (["--test-tags", "-utm"], ["--log-handler", "-u:INFO", "--test-enable"], ["-d", "-ix", "--test-enable"]):
        rc, out, psql, odoo = run_wt_test(args, odoo_out=RESULT.format(0, 2))
        assert (rc, psql, odoo is not None) == (0, None, True), (args, rc, psql, out)
        assert "WARNING" not in out and "has a space" not in out, (args, out)


@case
def odoo_19_test_tags_short_option_counts_its_tests():
    rc, out, _psql, odoo = run_wt_test(["-t", "/acme_mod"], odoo_out=RESULT.format(0, 0), major="19")
    assert rc == 3 and "executed 0 tests" in out and odoo is not None, (rc, out)
    rc, out, _psql, _odoo = run_wt_test(["-t", "/acme_mod"], odoo_out=RESULT.format(0, 0), major="16")
    assert rc == 0 and "do not read as Odoo's options (no such option: -t)" in out, (rc, out)


@case
def odoo_19_without_demo_takes_no_value_before_an_option():
    _rc, out, psql, _odoo = run_wt_test(["--without-demo", "-u", "acme_mod"], major="19")
    assert psql_vars(psql).get("modules") == "acme_mod", (psql, out)
    # Odoo 16 reads the -u as --without-demo's value, so nothing is updated
    _rc, out, psql, _odoo = run_wt_test(["--without-demo", "-u", "acme_mod"], major="16")
    assert psql is None, (psql, out)


@case
def arguments_odoo_refuses_skip_the_checks_and_reach_odoo():
    for args in (["--no-such-option", "--test-enable"], ["--test-enable", "-u"]):
        rc, out, psql, odoo = run_wt_test(args, odoo_out=RESULT.format(0, 0), odoo_rc=2)
        assert (rc, psql, odoo is not None) == (2, None, True), (args, rc, psql, out)
        assert "do not read as Odoo's options" in out and "executed 0 tests" not in out, (args, out)


@case
def without_a_readable_server_help_the_checks_are_skipped_with_a_warning():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = wt_test_project(root, f'printf "%s\\n" {shlex.quote(RESULT.format(0, 0))} >&2\n')
        odoo = root / ".nix-profile/bin/odoo"
        odoo.write_text(odoo.read_text().replace("|| exec cat", "|| exit 1 #"))
        proc = subprocess.run([*cmd, "-u", "acme_mod", "--test-enable"], capture_output=True, text=True, env=env)
        out = proc.stdout + proc.stderr
        assert proc.returncode == 0 and "no --update among the options" in out, out
        assert read_argv(root / "psql.argv") is None and read_argv(root / "odoo.argv") is not None, out


@case
def the_module_check_skips_psqlrc_and_stops_on_a_sql_error():
    _rc, out, psql, _odoo = run_wt_test(["-u", "acme_mod"])
    assert "-X" in (psql or []) and psql_vars(psql).get("ON_ERROR_STOP") == "1", (psql, out)


@case
def unreadable_module_states_stop_before_odoo():
    rc, out, _psql, odoo = run_wt_test(["-u", "acme_mod", "--test-enable"], psql_rc=2)
    assert (rc, odoo) == (1, None), (rc, odoo, out)
    assert "cannot read module states from wt_x" in out, out


@case
def a_module_list_with_a_space_is_refused_with_its_spelling():
    for args in (["-u", "acme_sale, acme_stock"], ["-u", "acme_sale", "-i", "acme_x ,acme_y"]):
        rc, out, psql, odoo = run_wt_test([*args, "--test-enable"])
        assert (rc, psql, odoo) == (2, None, None), (args, rc, psql, odoo, out)
        assert "write " + args[-1].replace(" ", "") in out, out


STATE_FIXTURE = ("(VALUES ('a', 'installed'), ('b', 'to upgrade'), ('c', 'to install'), ('d', 'uninstalled'))"
                 " AS ir_module_module(name, state)")


def missing_modules(modules, init=""):
    """The module-state query of the rendered wt-test.sh, run on the live server
    against STATE_FIXTURE in place of ir_module_module (read-only)."""
    sql = re.search(r"<<'SQL'\n(.*?\n)SQL\n", render_script(TEST_SRC), re.S).group(1)
    assert sql.count("ir_module_module") == 1, sql
    psql = ["psql", "-X", "-h", "localhost", "-p", str(BASE["postgres_port"]), "-U", BASE["db_user"], "-d", "postgres"]
    # read-only whatever the query turns into: it runs on whatever server answers there
    env = {**os.environ, "PGPASSWORD": BASE["db_password"], "PGCONNECT_TIMEOUT": "3",
           "PGOPTIONS": "-c default_transaction_read_only=on"}
    probe = shutil.which("psql") and subprocess.run([*psql, "-c", "SELECT 1"], capture_output=True, text=True, env=env)
    if not probe or probe.returncode:
        raise Skip(f"no PostgreSQL on localhost:{BASE['postgres_port']}")
    proc = subprocess.run([*psql, "-tA", "-F", " ", "-v", "ON_ERROR_STOP=1", "-v", f"modules={modules}",
                           "-v", f"init={init}"], input=sql.replace("ir_module_module", STATE_FIXTURE),
                          capture_output=True, text=True, env=env)
    assert proc.returncode == 0, proc.stderr
    return set(proc.stdout.splitlines())


@case
def the_module_check_passes_what_an_update_run_loads():
    found = missing_modules("a,b,c,d,e,all,")
    assert found == {"d uninstalled", "e absent"}, found
    found = missing_modules("a,d,e", init="d,e")
    assert found == set(), found


@case
def a_test_run_that_ran_no_test_fails():
    for selector in (["--test-tags", "acme_mod.test_file"], ["--test-tags=/acme_mod:NoSuchClass"]):
        rc, out, _psql, odoo = run_wt_test(selector, odoo_out=RESULT.format(0, 0))
        assert rc == 3 and odoo is not None, (selector, rc, odoo, out)
        assert "executed 0 tests" in out, out


@case
def a_test_run_with_tests_keeps_odoos_exit_code_and_output():
    rc, out, _psql, _odoo = run_wt_test(["-u", "acme_mod", "--test-enable"], odoo_out=RESULT.format(0, 12))
    assert rc == 0 and RESULT.format(0, 12) in out, (rc, out)
    rc, out, _psql, _odoo = run_wt_test(["--test-tags", "/acme_mod"], odoo_out=RESULT.format(2, 12), odoo_rc=1)
    assert rc == 1 and "executed 0 tests" not in out, (rc, out)


@case
def the_test_summary_shows_under_any_log_level():
    _rc, out, _psql, odoo = run_wt_test(["--test-enable", "--log-level=warn"], odoo_out=RESULT.format(0, 4))
    assert ("--log-handler", "odoo.tests.result:INFO") in itertools.pairwise(odoo), (odoo, out)


@case
def a_test_file_alone_is_not_counted():
    rc, out, _psql, odoo = run_wt_test(["--test-file", "acme_mod/tests/test_x.py"])
    assert rc == 0 and odoo is not None and "WARNING" not in out and "0 tests" not in out, (rc, odoo, out)


@case
def a_test_run_without_a_summary_keeps_odoos_exit_code_and_warns():
    rc, out, _psql, _odoo = run_wt_test(["--test-enable", "--logfile=/var/tmp/own.log"])
    assert rc == 0 and "no test summary in the output" in out and "executed 0 tests" not in out, (rc, out)


@case
def a_crashed_test_run_keeps_its_exit_code():
    rc, out, _psql, _odoo = run_wt_test(["--test-enable"], odoo_out="CRITICAL wt_x odoo.service.server: boom",
                                        odoo_rc=255)
    assert rc == 255 and "executed 0 tests" not in out and "WARNING" not in out, (rc, out)


@case
def a_signal_to_a_test_run_reaches_odoo():
    # the tee path: a foreground pipeline left Odoo running when the wrapper's pid got the signal
    for sig, code in ((signal.SIGTERM, 143), (signal.SIGHUP, 129)):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            started, got = root / "started", root / "got"
            cmd, env = wt_test_project(root, f"trap 'echo \"$$ TERM\" > {got}; exit 143' TERM\n"
                                             f"echo $$ > {started}\nwhile :; do sleep 0.02; done\n")
            run = start_bg([*cmd, *TEE_RUN], env, root / "out")
            try:
                wait_for(lambda: started.exists() and started.read_text().strip(), "the run's Odoo")
                os.kill(run.pid, sig)
            finally:
                finish_bg([run], timeout=20)
            odoo_pid = started.read_text().strip()
            assert run.returncode == code, (sig, run.returncode, (root / "out").read_text())
            assert got.exists() and got.read_text().split() == [odoo_pid, "TERM"], sig
            assert not pathlib.Path(f"/proc/{odoo_pid}").exists(), "Odoo outlived the wrapper"


ODOO_SIGNALS = """\
import os, signal, sys, time
got = []
def note(sig, _frame):
    got.append(signal.Signals(sig).name)
    open(sys.argv[1], "a").write(signal.Signals(sig).name + "\\n")
signal.signal(signal.SIGINT, note)  # as Odoo's ThreadedServer re-arms it
signal.signal(signal.SIGTERM, note)
open(sys.argv[2], "w").write(str(os.getpid()))
while not got:
    time.sleep(0.02)
time.sleep(0.5)  # a second signal, if one comes, is noted too
sys.exit(130)
"""


@case
def a_terminal_ctrl_c_reaches_odoo_once():
    # the tty sends INT to the whole group; Odoo has it, and a forwarded TERM on top was its
    # second signal, a forced shutdown
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        got, started = root / "got", root / "started"
        (root / "odoo_signals.py").write_text(ODOO_SIGNALS)
        cmd, env = wt_test_project(root, f"exec python3 {root / 'odoo_signals.py'} {got} {started}\n")
        run = start_bg([*cmd, *TEE_RUN], env, root / "out")
        try:
            wait_for(lambda: started.exists() and started.read_text().strip(), "the run's Odoo")
            os.killpg(run.pid, signal.SIGINT)
        finally:
            finish_bg([run], timeout=20)
        assert run.returncode == 130 and got.read_text().split() == ["SIGINT"], (run.returncode, got.read_text())


@case
def a_signalled_run_ends_though_a_browser_holds_its_output():
    # Odoo 16 leaves its test browser up when the run is stopped, the browser holding stdout
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        started, orphan = root / "started", root / "orphan"
        cmd, env = wt_test_project(root, f"trap 'sleep 60 9>&- & echo $! > {orphan}; exit 143' TERM\n"
                                         f"echo $$ > {started}\nwhile :; do sleep 0.02; done\n")
        run = start_bg([*cmd, *TEE_RUN], env, root / "out")
        try:
            wait_for(lambda: started.exists() and started.read_text().strip(), "the run's Odoo")
            os.kill(run.pid, signal.SIGTERM)
            finish_bg([run], timeout=20)
            free = subprocess.run(["flock", "-n", str(root / ".worktrees/_env/x/test.lock"), "true"]).returncode
            assert run.returncode == 143 and free == 0, (run.returncode, free, (root / "out").read_text())
        finally:
            if orphan.exists():
                try:
                    os.kill(int(orphan.read_text()), signal.SIGKILL)
                except ProcessLookupError:
                    pass


@case
def a_signal_before_odoo_starts_stops_the_run_without_it():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = wt_test_project(root, f'printf "%s\\n" {shlex.quote(RESULT.format(0, 1))} >&2\n')
        mkfifo = root / "bin/mkfifo"
        mkfifo.write_text(f'#!/usr/bin/env bash\nkill -TERM $PPID\nexec {shlex.quote(shutil.which("mkfifo"))} "$@"\n')
        mkfifo.chmod(0o755)
        run = start_bg([*cmd, *TEE_RUN], env, root / "out")
        finish_bg([run], timeout=20)
        free = subprocess.run(["flock", "-n", str(root / ".worktrees/_env/x/test.lock"), "true"]).returncode
        assert (run.returncode, read_argv(root / "odoo.argv"), free) == (143, None, 0), (root / "out").read_text()


@case
def a_run_without_tests_is_not_counted():
    rc, out, psql, odoo = run_wt_test(["-u", "all"])
    assert (rc, psql_vars(psql).get("modules"), odoo is not None) == (0, "all", True), (rc, psql, odoo, out)


SHIM_ROOT = SRC.with_name("{% if odoo_version == '16.0' %}test-addons{% endif %}")
SHIM = SHIM_ROOT / "wt_test_browser_origin"


def shim_args(argv):
    """The --addons-path and --load values Odoo got, None for one it did not get."""
    values = dict(itertools.pairwise(argv or []))
    return values.get("--addons-path"), values.get("--load")


@case
def an_odoo_16_test_run_loads_the_browser_origin_shim_beside_the_confs_own():
    for conf_text, addons_path, load in (
            ("[options]\n", "{root}/src/odoo/addons", "base,web"),
            ("[options]\naddons_path = /a,/b\nserver_wide_modules = base,web,queue_job\n", "/a,/b",
             "base,web,queue_job")):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            cmd, env = wt_test_project(root, f'printf "%s\\n" {shlex.quote(RESULT.format(0, 1))} >&2\n')
            (root / ".worktrees/_env/x/odoo.conf").write_text(conf_text)
            proc = subprocess.run([*cmd, "--test-tags", "/acme_mod"], capture_output=True, text=True, env=env)
            argv = read_argv(root / "odoo.argv")
            assert proc.returncode == 0, proc.stdout + proc.stderr
            assert shim_args(argv) == (f"{addons_path.format(root=root)},{root}/scripts/test-addons",
                                       f"{load},wt_test_browser_origin"), argv
            assert argv.index("--load") < argv.index("--test-tags"), argv


@case
def a_run_without_tests_gets_no_browser_origin_shim():
    _rc, out, _psql, odoo = run_wt_test(["-u", "all"])
    assert odoo is not None and shim_args(odoo) == (None, None), (odoo, out)


@case
def a_test_file_run_loads_the_browser_origin_shim_and_stays_uncounted():
    # Odoo 16 starts its HTTP server, and with it the test browser, for a test file too
    for args in (["--test-file", "acme_mod/tests/test_x.py"], ["--test-fi=acme_mod/tests/test_x.py"]):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            cmd, env = wt_test_project(root, "")
            proc = subprocess.run([*cmd, *args], capture_output=True, text=True, env=env)
            argv = read_argv(root / "odoo.argv")
            assert proc.returncode == 0 and "WARNING" not in proc.stderr, (args, proc.stdout + proc.stderr)
            assert shim_args(argv) == (f"{root}/src/odoo/addons,{root}/scripts/test-addons",
                                       "base,web,wt_test_browser_origin"), (args, argv)
            assert "--log-handler" not in argv, (args, argv)


@case
def the_browser_origin_shim_is_generated_for_odoo_16_alone():
    for version in ("16.0", "17.0", "18.0", "19.0", "20.0"):
        text = render_script(TEST_SRC, odoo_version=version, odoo_major=version.removesuffix(".0"))
        is_16 = version == "16.0"
        assert ("wt_test_browser_origin" in text, "test-addons" in text) == (is_16,) * 2, version
        # copier skips a path segment that renders empty
        assert jinja2.Template(SHIM_ROOT.name).render(odoo_version=version) == ("test-addons" if is_16 else ""), version


@case
def the_shim_gives_a_bare_storage_origin_the_runs_scheme_and_port_and_passes_the_rest():
    manifest = ast.literal_eval((SHIM / "__manifest__.py").read_text())
    assert manifest["installable"] is False, manifest
    with tempfile.TemporaryDirectory() as tmp:
        fake = pathlib.Path(tmp, "odoo")
        for package in ("", "tests", "tools"):
            (fake / package).mkdir(exist_ok=True)
            (fake / package / "__init__.py").write_text("")
        (fake / "tests/common.py").write_text(
            "class ChromeBrowser:\n"
            "    def _websocket_request(self, method, *, params=None, timeout=10.0):\n"
            "        return method, params, timeout\n")
        (fake / "tools/__init__.py").write_text("config = {'http_port': 8123}\n")
        driver = f"""
import importlib.util, json, sys
sys.path.insert(0, {tmp!r})
spec = importlib.util.spec_from_file_location("shim", {str(SHIM / "__init__.py")!r})
shim = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shim)
getattr(shim, {manifest["post_load"]!r})()
from odoo.tests.common import ChromeBrowser
cleared = {{"origin": "127.0.0.1", "storageTypes": "local_storage, session_storage"}}
calls = [("Storage.clearDataForOrigin", cleared), ("Storage.clearDataForOrigin", {{"origin": "http://h:1"}}),
         ("Network.clearBrowserCache", None), ("Page.navigate", {{"url": "127.0.0.1"}})]
print(json.dumps([ChromeBrowser()._websocket_request(m, params=p, timeout=3) for m, p in calls] + [cleared]))
"""
        proc = subprocess.run([sys.executable, "-I", "-B", "-c", driver], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert not (SHIM / "__pycache__").exists(), "the shim's run wrote bytecode into the template tree"
    assert json.loads(proc.stdout) == [
        ["Storage.clearDataForOrigin",
         {"origin": "http://127.0.0.1:8123", "storageTypes": "local_storage, session_storage"}, 3],
        ["Storage.clearDataForOrigin", {"origin": "http://h:1"}, 3],
        ["Network.clearBrowserCache", None, 3],
        ["Page.navigate", {"url": "127.0.0.1"}, 3],
        {"origin": "127.0.0.1", "storageTypes": "local_storage, session_storage"},
    ], proc.stdout


LAUNCHER_SRC = pathlib.Path("template/nix/scripts/odoo.sh.jinja")


def launch(dev_flags, skip=None, args=("-c", "odoo.conf")):
    """Run the rendered Odoo launcher with ODOO_PYTHON stubbed; returns the argv Odoo got."""
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        launcher, python = root / "odoo.sh", root / "python"
        launcher.write_text(render_script(LAUNCHER_SRC))
        python.write_text('#!/usr/bin/env bash\nprintf "%s\\n" "$@"\n')
        python.chmod(0o755)
        env = {k: v for k, v in os.environ.items() if k != "ODOO_DEV_SKIP"}
        env |= {"ODOO_PYTHON": str(python), "ODOO_DEV_FLAGS": dev_flags, "WT_TEST_PROJECT_DIR": str(root)}
        if skip is not None:
            env["ODOO_DEV_SKIP"] = skip
        proc = subprocess.run(["bash", str(launcher), *args], capture_output=True, text=True, env=env)
        assert proc.returncode == 0, proc.stderr
        argv = proc.stdout.splitlines()
        assert argv[0] == f"{root}/src/odoo/odoo-bin", argv
        return argv[1:]


@case
def the_launcher_leaves_the_skipped_dev_modes_out_and_keeps_the_rest():
    dev = "--dev=reload,qweb,werkzeug,xml"
    for skip, flags in ((None, [dev]), ("", [dev]), ("xml", ["--dev=reload,qweb,werkzeug"]),
                        ("reload,xml", ["--dev=qweb,werkzeug"]), ("qweb", ["--dev=reload,werkzeug,xml"]),
                        ("xm", [dev]), ("xml,xml", ["--dev=reload,qweb,werkzeug"]),
                        ("reload,qweb,werkzeug,xml", [])):
        assert launch(dev, skip) == ["-c", "odoo.conf", *flags], (skip, launch(dev, skip))
    # the production launcher has no dev flags to skip from
    assert launch("", "xml") == ["-c", "odoo.conf"]
    assert launch(dev, "xml", args=("shell", "-d", "db")) == ["shell", "-d", "db", "--dev=qweb,werkzeug"]


@case
def only_a_server_that_keeps_running_gets_the_file_watcher():
    # each reload watcher holds one of the user's inotify instances (128 on a stock Ubuntu)
    dev = "--dev=reload,qweb,werkzeug,xml"
    for args in (("-c", "odoo.conf"), ("server", "-c", "odoo.conf"), ("--addons-path=/a", "-c", "odoo.conf"),
                 ("--addons-path=/a", "server", "-c", "odoo.conf")):
        assert launch(dev, args=args) == [*args, dev], (args, launch(dev, args=args))
    for args in (("shell", "-c", "odoo.conf", "--no-http"), ("--addons-path=/a", "shell"),
                 ("-c", "odoo.conf", "-u", "mod", "--stop-after-init"), ("neutralize", "-d", "db"),
                 ("shell", "-c", "odoo.conf", "--stop-after-init")):
        assert launch(dev, args=args) == [*args, "--dev=qweb,werkzeug,xml"], (args, launch(dev, args=args))
    # a skip of the caller's own still applies, reload named twice included
    assert launch(dev, "reload,xml", args=("shell",)) == ["shell", "--dev=qweb,werkzeug"]
    # an argument that only looks like the flag is no stop
    assert launch(dev, args=("-c", "odoo.conf", "--stop-after-init=1")) == ["-c", "odoo.conf", "--stop-after-init=1", dev]
    assert launch("", args=("shell",)) == ["shell"]


def dev_skip_of_run(args, major="16", skip=None):
    """The ODOO_DEV_SKIP the odoo stub saw for a wt-test.sh run with `args` (None: unset)."""
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        seen = root / "dev_skip"
        body = (f'printf "%s" "${{ODOO_DEV_SKIP-<unset>}}" > {seen}\n'
                f'printf "%s\\n" {shlex.quote(RESULT.format(0, 1))} >&2\n')
        cmd, env = wt_test_project(root, body, major=major)
        env.pop("ODOO_DEV_SKIP", None)
        if skip is not None:
            env["ODOO_DEV_SKIP"] = skip
        proc = subprocess.run([*cmd, *args], capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        value = seen.read_text()
        return None if value == "<unset>" else value


@case
def a_test_run_skips_the_xml_dev_mode_and_any_other_run_keeps_it():
    for major in ("16", "19"):
        assert dev_skip_of_run(["--test-tags", "/acme_mod"], major) == "xml", major
        assert dev_skip_of_run(["-u", "acme_mod", "--test-enable"], major) == "xml", major
        assert dev_skip_of_run(["--test-file", "acme_mod/tests/test_x.py"], major) == "xml", major
        assert dev_skip_of_run(["-u", "all"], major) is None, major
    assert dev_skip_of_run(["--test-tags", "/acme_mod"], skip="reload") == "reload,xml"


@case
def every_line_of_the_block_is_one_option_or_a_section():
    for answers in ({}, *({"odoo_version": f"{major}.0", "odoo_major": major} for major in ("17", "18", "19", "20"))):
        block = re.search(r'<<EOF\n(.*?)\nEOF\n', render(**answers), re.S).group(1).splitlines()
        assert block[0] == "[options]", block[0]
        assert all(re.fullmatch(r"[a-z_]+ = \S.*|\[[a-z_]+\]|", line) for line in block[1:]), (answers, block)



def run_wt_start_from(where, allow=False):
    """Run the rendered wt-start.sh for slug `x` with the cwd at `where` under the project.

    wt-bootstrap.sh is a stub that exits 7, so a run that got past the Claude-worktree
    check stops there. Returns (exit code, stdout+stderr).
    """
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        scripts, cwd = root / "scripts", root / where
        for d in (scripts, cwd):
            d.mkdir(parents=True, exist_ok=True)
        for src in (SRC, SRC.with_name("wt-common.sh.jinja")):
            (scripts / src.name.removesuffix(".jinja")).write_text(render_script(src))
        (scripts / "wt-bootstrap.sh").write_text("echo BOOTSTRAP; exit 7\n")
        env = {**os.environ, "HOME": tmp, "WT_TEST_PROJECT_DIR": tmp}
        env.pop("WT_ALLOW_CLAUDE_WORKTREE", None)
        if allow:
            env["WT_ALLOW_CLAUDE_WORKTREE"] = "1"
        proc = subprocess.run(["bash", str(scripts / "wt-start.sh"), "x"], cwd=cwd,
                              capture_output=True, text=True, env=env)
        return proc.returncode, proc.stdout + proc.stderr


@case
def a_claude_worktree_session_is_refused_before_anything_is_made():
    # the desktop app's worktree guard refuses Edit/Write in the base checkout, and the
    # env's code worktree would be there: the session would get an env it cannot edit
    rc, out = run_wt_start_from(".claude/worktrees/w/src")
    assert rc == 4 and "BOOTSTRAP" not in out, (rc, out)
    assert "Claude worktree" in out and "/.worktrees/x" in out and "WT_ALLOW_CLAUDE_WORKTREE=1" in out, out


@case
def the_base_checkout_and_its_addons_worktrees_go_through():
    for where in (".", "src/acme-addons", ".worktrees/x", ".claude/skills"):
        rc, out = run_wt_start_from(where)
        assert (rc, out.strip()) == (7, "BOOTSTRAP"), (where, rc, out)


@case
def the_override_lets_a_claude_worktree_through():
    rc, out = run_wt_start_from(".claude/worktrees/w", allow=True)
    assert (rc, out.strip()) == (7, "BOOTSTRAP"), (rc, out)


def run_wt_start(root, interface=None, argv=("x",), extra_env=None, answers=None):
    """Run the rendered wt-start.sh with `argv` (slug `x`) in project `root` (made on the first call,
    its scripts rendered with `answers` over render_script's) with
    WT_HTTP_INTERFACE=`interface` in .env when given; its helper scripts are no-ops, the worktree
    and port exist, psql and systemctl are stubs, and so is git for the addons repo (the project's
    own repo gets the real one). The helper scripts and the addons-repo git log their argv to
    root/stubs.log. Returns (exit code, stdout+stderr, conf path)."""
    scripts, bin_dir, env_dir = root / "scripts", root / "bin", root / ".worktrees/_env/x"
    if not scripts.exists():
        for d in (scripts, bin_dir, env_dir, root / "backup"):
            d.mkdir(parents=True)
        (root / "backup/odoo.dump").write_bytes(b"")
        (env_dir / "port").write_text("1700\n")
        for src in (SRC, COMMON_SRC):
            (scripts / src.name.removesuffix(".jinja")).write_text(render_script(src, **(answers or {})))
        for name in ("wt-bootstrap.sh", "wt-link.sh", "wt-restore.sh", "wt-init.sh"):
            (scripts / name).write_text(f'echo "{name} $*${{WT_VANILLA:+ (WT_VANILLA)}}${{WT_FRESH:+ (WT_FRESH)}}"'
                                        f' >> {root / "stubs.log"}\n')
        # its own log: the stubs.log cases read which of the others ran last
        (scripts / "wt-mail.sh").write_text(f'echo "wt-mail.sh $*" >> {root / "mail.log"}\n')
        stubs = {"git": f'case "$*" in "-C {root}/src/acme-addons "*) echo "git $*" >> {root / "stubs.log"} ;;'
                        f' *) exec {shlex.quote(shutil.which("git"))} "$@" ;; esac\n'
                        f'case "$*" in *"worktree list"*) echo "worktree {root}/.worktrees/x" ;;'
                        f' "-C {root}/src/acme-addons ls-remote "*) exit 2 ;; esac\n',  # no such branch
                 "psql": "", "systemctl": "", "getent": ""}
        (root / "osrelease").write_text("6.8.0-48-generic\n")
        # the machine's own inotify limit stays out of the runs: one a case names wins
        (root / "inotify_limit").write_text("8192\n")
        for name, body in stubs.items():
            (bin_dir / name).write_text(f"#!/usr/bin/env bash\n{body}")
            (bin_dir / name).chmod(0o755)
    (root / ".env").write_text(f"WT_HTTP_INTERFACE={interface}\n" if interface else "")
    proc = subprocess.run(["bash", str(scripts / "wt-start.sh"), *argv], cwd=root, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL,
                          env={**os.environ, "HOME": str(root), "WT_TEST_PROJECT_DIR": str(root),
                               "PATH": f"{bin_dir}:{os.environ['PATH']}", "WT_OSRELEASE": str(root / "osrelease"),
                               "INOTIFY_LIMIT_FILE": str(root / "inotify_limit"), **(extra_env or {})})
    return proc.returncode, proc.stdout + proc.stderr, env_dir / "odoo.conf"


@case
def a_loopback_session_keeps_the_dev_conf():
    for interface in (None, "::1", "127.0.0.1", "localhost", "127.8.9.10"):
        with tempfile.TemporaryDirectory() as tmp:
            rc, out, conf_path = run_wt_start(pathlib.Path(tmp), interface)
            assert rc == 0, (interface, out)
            options = parse_conf(conf_path.read_text())["options"]
            assert options["admin_passwd"] == "odoo" and options.keys() == conf(render()).keys(), (interface, options)
            assert options["http_interface"] == (interface or "::1"), options


@case
def a_session_pool_is_capped_below_odoos_default():
    # every env, its test runs and its shells share one cluster; Odoo's own pool is 64 a process
    for major in ("16", "19"):
        assert conf(render(odoo_version=f"{major}.0", odoo_major=major))["db_maxconn"] == "32", major


@case
def the_session_ports_are_the_hundred_from_session_port_base():
    # two projects on one Odoo version and one machine take a hundred each
    for major in ("16", "20"):
        base = (int(major) + 11) * 100
        text = render_script(COMMON_SRC, odoo_version=f"{major}.0", odoo_major=major, session_port_base=base)
        assert f"PORT_BASE={base}                                      # session http ports live in [{base}, {base + 99}]\n" \
               f"PORT_MAX={base + 99}\n" in text, (major, text)  # the lines every project had, by its default
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        run_wt_start(root)  # lays the project out
        (root / "scripts/wt-common.sh").write_text(render_script(COMMON_SRC, session_port_base=62000))
        (root / "bin/ss").write_text("#!/usr/bin/env bash\necho 'LISTEN 0 128 [::1]:62000 [::]:*'\n")
        (root / "bin/ss").chmod(0o755)
        (root / ".worktrees/_env/x/port").unlink()
        (root / ".worktrees/_env/other").mkdir()
        (root / ".worktrees/_env/other/port").write_text("62001\n")
        rc, out, conf_path = run_wt_start(root)
        assert rc == 0 and "PORT: 62002\n" in out and parse_conf(conf_path.read_text())["options"]["http_port"] == "62002", out
        assert (root / ".worktrees/_env/x/port").read_text() == "62002\n", out


INOTIFY_COMMAND = ("echo 'fs.inotify.max_user_instances = 1024' | sudo tee /etc/sysctl.d/60-inotify-instances.conf"
                   " && sudo sysctl -p /etc/sysctl.d/60-inotify-instances.conf")


def inotify_check_output(limit, say_ok=False):
    """Run the inotify check macro with the limit file holding `limit` (None: no file); (stdout, stderr)."""
    env = jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True, loader=LOADER)
    script = env.from_string('{% from "includes/inotify-check.sh.jinja" import inotify_check with context %}\n'
                             f'{{{{ inotify_check(say_ok={say_ok}) }}}}\n').render()
    with tempfile.TemporaryDirectory() as tmp:
        limit_file = pathlib.Path(tmp, "max_user_instances")
        if limit is not None:
            limit_file.write_text(f"{limit}\n")
        proc = subprocess.run(["bash", "-c", "set -euo pipefail\n" + script], capture_output=True, text=True,
                              env={**os.environ, "INOTIFY_LIMIT_FILE": str(limit_file)})
        assert proc.returncode == 0, proc.stderr
        return proc.stdout, proc.stderr


@case
def a_low_inotify_limit_is_named_with_the_command_that_raises_it():
    for limit in (128, 1023):
        out, err = inotify_check_output(limit)
        assert out == "" and f"fs.inotify.max_user_instances is {limit}." in err and INOTIFY_COMMAND in err, err
    for limit in (1024, 8192, None, "garbage"):
        assert inotify_check_output(limit) == ("", ""), limit
    # setup-dev's step says what it found either way
    assert inotify_check_output(4096, say_ok=True) == ("fs.inotify.max_user_instances is 4096\n", "")
    assert INOTIFY_COMMAND in inotify_check_output(128, say_ok=True)[1]
    assert '{{ inotify_check(say_ok=True) }}' in pathlib.Path("template/nix/scripts/setup-dev.sh.jinja").read_text()


@case
def wt_start_warns_of_a_low_inotify_limit_and_goes_on():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        (root / "limit").write_text("128\n")
        rc, out, _conf = run_wt_start(root, extra_env={"INOTIFY_LIMIT_FILE": str(root / "limit")})
        assert rc == 0 and INOTIFY_COMMAND in out, out
        (root / "limit").write_text("1024\n")
        rc, out, _conf = run_wt_start(root, extra_env={"INOTIFY_LIMIT_FILE": str(root / "limit")})
        assert rc == 0 and "inotify" not in out, out


@case
def a_wsl_session_listens_on_127_0_0_1_and_stays_a_loopback_session():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        run_wt_start(root)  # lays the project out
        (root / "osrelease").write_text("6.6.87.2-microsoft-standard-WSL2\n")
        rc, out, conf_path = run_wt_start(root)
        assert rc == 0, out
        options = parse_conf(conf_path.read_text())["options"]
        assert (options["http_interface"], options["admin_passwd"]) == ("127.0.0.1", "odoo"), options
        assert "list_db" not in options, options


@case
def a_session_host_that_does_not_resolve_is_warned_about():
    # wkhtmltopdf and the queue_job runner call the session back by <DB>.localhost
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        rc, out, _conf = run_wt_start(root)
        assert rc == 0 and "WARNING" not in out, out
        (root / "bin/getent").write_text("#!/usr/bin/env bash\nexit 2\n")
        rc, out, _conf = run_wt_start(root)
        assert rc == 0, out
        assert "WARNING: wt_x.localhost does not resolve on this machine" in out and "libnss-myhostname" in out, out


@case
def a_session_beyond_loopback_gets_a_random_master_password_and_no_database_manager():
    for interface in ("0.0.0.0", "::", "10.0.0.7"):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            passwords = []
            for _run in range(2):
                rc, out, conf_path = run_wt_start(root, interface)
                assert rc == 0, (interface, out)
                found = parse_conf(conf_path.read_text())
                assert found["options"].get("list_db") == "False", (interface, found)
                assert "list_db" not in found.get("queue_job", {}), found
                passwords.append(found["options"]["admin_passwd"])
            assert all(re.fullmatch(r"[A-Za-z0-9]{24,}", password) for password in passwords), passwords
            assert passwords[0] != passwords[1], passwords


@case
def the_session_conf_is_private_even_when_it_existed():
    # it carries db_password, and beyond loopback the master password
    for interface in (None, "0.0.0.0"):
        with tempfile.TemporaryDirectory() as tmp:
            modes = []
            for _run in range(2):
                rc, out, conf_path = run_wt_start(pathlib.Path(tmp), interface)
                assert rc == 0, (interface, out)
                modes.append(conf_path.stat().st_mode & 0o777)
                conf_path.chmod(0o644)  # as a wt-start of before left it
            assert modes == [0o600, 0o600], (interface, [oct(mode) for mode in modes])


@case
def a_failed_conf_write_keeps_the_previous_conf():
    # written in place, a failure before the list_db line left a conf with the database manager on
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        rc, out, conf_path = run_wt_start(root, "0.0.0.0")
        assert rc == 0, out
        before = conf_path.read_text()
        sed = root / "bin/sed"
        sed.write_text(f'#!/usr/bin/env bash\n[ "$1" = -i ] && exit 1\nexec {shlex.quote(shutil.which("sed"))} "$@"\n')
        sed.chmod(0o755)
        rc, out, conf_path = run_wt_start(root, "0.0.0.0")
        assert rc != 0 and conf_path.read_text() == before, (rc, out)
        assert sorted(path.name for path in conf_path.parent.iterdir()) == ["data", "db", "dump", "odoo.conf", "port",
                                                                            "start.lock", "test.lock"], out


def newest(path):
    """Write an empty dump at `path`, its mtime a minute ahead so `ls -t` takes it first."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    later = time.time() + 60
    os.utime(path, (later, later))
    return path


@case
def a_dumps_day_names_the_db_and_a_recorded_name_wins():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        (root / "wt-common.sh").write_text(render_script(COMMON_SRC))

        def call(*args):
            return subprocess.run(["bash", "-c", 'source "$1"; shift; "$@"', "_", str(root / "wt-common.sh"), *args],
                                  capture_output=True, text=True, env={**os.environ, "WT_TEST_PROJECT_DIR": str(root)},
                                  check=True).stdout.strip()

        for dump, name in (("/b/odoo_2026-10-20-18-30-06.dump", "wt_proj_1_x_102026"),
                           ("odoo_2027-01-05-00-00-00.dump", "wt_proj_1_x_010527"),
                           ("/b/prod.dump", "wt_proj_1_x"), ("/b/odoo_2026-10-20.dump", "wt_proj_1_x")):
            assert call("dated_db_name", "proj-1-x", dump) == name, (dump, name)
        assert call("db_name_for", "proj-1-x") == "wt_proj_1_x"
        (root / ".worktrees/_env/proj-1-x").mkdir(parents=True)
        (root / ".worktrees/_env/proj-1-x/db").write_text("wt_proj_1_x_102026\n")
        assert call("db_name_for", "proj-1-x") == "wt_proj_1_x_102026"


@case
def a_new_env_is_named_after_its_dump_and_records_both():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        rc, out, conf_path = run_wt_start(root)
        assert rc == 0 and "DB: wt_x\n" in out, out
        dated = newest(root / "backup/odoo_2026-10-20-18-30-06.dump")
        rc, out, conf_path = run_wt_start(root)
        sections_ = parse_conf(conf_path.read_text())
        assert rc == 0 and "DB: wt_x_102026\n" in out and "URL: http://wt_x_102026.localhost:1700/web" in out, out
        assert sections_["options"]["db_name"] == "wt_x_102026", sections_
        assert sections_["queue_job"]["host"] == "wt_x_102026.localhost", sections_
        env_dir = conf_path.parent
        assert (env_dir / "db").read_text() == "wt_x_102026\n" and (env_dir / "dump").read_text() == f"{dated}\n"


@case
def wt_dump_names_the_dump_a_new_env_restores():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        elsewhere = newest(root / "elsewhere/odoo_2026-10-21-08-52-07.dump")
        rc, out, conf_path = run_wt_start(root, extra_env={"WT_DUMP": str(elsewhere)})
        assert rc == 0 and "DB: wt_x_102126\n" in out, out
        assert (conf_path.parent / "dump").read_text() == f"{elsewhere}\n"
        rc, out, _conf = run_wt_start(root, argv=("y",), extra_env={"WT_DUMP": str(root / "gone.dump")})
        assert rc != 0 and f"WT_DUMP={root / 'gone.dump'}: no such dump" in out, out
        assert not (root / ".worktrees/_env/y").exists(), out


@case
def an_env_whose_db_exists_keeps_its_name():
    # an older env (no db file, wt_x exists) and an env with a recorded name are reused as they are
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        run_wt_start(root)
        env_dir = root / ".worktrees/_env/x"
        (env_dir / "db").unlink()
        (env_dir / "dump").unlink()
        newest(root / "backup/odoo_2026-10-20-18-30-06.dump")
        (root / "bin/psql").write_text('#!/usr/bin/env bash\ncase "$*" in *pg_database*) echo 1 ;; esac\n')
        rc, out, conf_path = run_wt_start(root)
        assert rc == 0 and "DB: wt_x\n" in out and not (env_dir / "dump").exists(), out
        (env_dir / "db").write_text("wt_x_101326\n")
        rc, out, conf_path = run_wt_start(root)
        assert rc == 0 and "DB: wt_x_101326\n" in out, out
        assert parse_conf(conf_path.read_text())["options"]["db_name"] == "wt_x_101326"


@case
def a_relative_wt_dump_is_recorded_absolute_under_its_own_name():
    # wt-restore reads the recorded dump back, maybe from another cwd
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        elsewhere = newest(root / "elsewhere/odoo_2026-10-21-08-52-07.dump")
        rc, out, conf_path = run_wt_start(root, extra_env={"WT_DUMP": "elsewhere/odoo_2026-10-21-08-52-07.dump"})
        recorded = pathlib.Path((conf_path.parent / "dump").read_text().strip())
        assert rc == 0 and recorded.is_absolute() and recorded.resolve() == elsewhere.resolve(), (recorded, out)
        # a link keeps its own name, which carries the day
        link = root / "links/odoo_2026-10-22-01-00-00.dump"
        link.parent.mkdir()
        link.symlink_to(elsewhere)
        rc, out, _conf = run_wt_start(root, argv=("y",), extra_env={"WT_DUMP": "links/odoo_2026-10-22-01-00-00.dump"})
        recorded = pathlib.Path((root / ".worktrees/_env/y/dump").read_text().strip())
        assert rc == 0 and "DB: wt_y_102226\n" in out, out
        assert recorded.is_absolute() and recorded.name == link.name and recorded.resolve() == elsewhere.resolve()


@case
def wt_start_holds_the_start_lock_through_the_restore():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        run_wt_start(root)
        lock = root / ".worktrees/_env/x/start.lock"
        (root / "scripts/wt-restore.sh").write_text(f'flock -n {lock} true && echo "start lock free" || echo "start lock held"\n')
        rc, out, _conf = run_wt_start(root)
        assert rc == 0 and "start lock held" in out and "start.lock" not in out, out


@case
def git_gets_no_env_lock_fd():
    # a `git maintenance --auto` git detaches would hold an env lock after wt-start is gone
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        run_wt_start(root)
        git_stub = root / "bin/git"
        git_stub.write_text(git_stub.read_text().replace(
            "#!/usr/bin/env bash\n",
            '#!/usr/bin/env bash\nfor fd in 8 9; do [ ! -e /proc/$$/fd/$fd ] || echo "git got fd $fd" >&2; done\n', 1))
        rc, out, _conf = run_wt_start(root)
        assert rc == 0 and "git got fd" not in out, out


@case
def wt_starts_service_restart_waits_for_a_test_run():
    # the restart put the service on the DB beside a wt-test -u
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        run_wt_start(root)
        events, held, release, out = root / "events", root / "held", root / "release", root / "out"
        for name in ("psql", "systemctl"):
            (root / "bin" / name).write_text(f'#!/usr/bin/env bash\necho "{name} $*" >> {events}\n')
        env = {**os.environ, "HOME": str(root), "WT_TEST_PROJECT_DIR": str(root),
               "PATH": f"{root / 'bin'}:{os.environ['PATH']}"}
        procs = [hold_lock(root / ".worktrees/_env/x/test.lock", env, root / "holder.out", held, release)]
        try:
            wait_for(held.exists, "the test run")
            with open(out, "w") as sink:
                procs.append(subprocess.Popen(["bash", str(root / "scripts/wt-start.sh"), "x"], cwd=root,
                                              stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.STDOUT,
                                              env=env, start_new_session=True))
            wait_for(lambda: "waiting" in out.read_text(), "wt-start's waiting line")
            text = events.read_text() if events.exists() else ""
            assert "report.url" not in text and "restart" not in text, text
        finally:
            release.touch()
            finish_bg(procs)
        text, log = out.read_text(), events.read_text()
        assert procs[1].returncode == 0 and "then restarting the session service" in text, text
        assert "report.url" in log and "systemctl --user restart odoo-wt@x.service" in log, log


def pinned_repos(root):
    """addons.yaml at `root` with src/ clones: oca-web pinned at its second commit, checked out at
    its first, its key line commented (as the template's own addons.yaml comments it) and right
    after a repo tracking its branch; shared pinned at its head (quoted key, comments after the key
    and the revision); one pinned by a name, one never cloned. Returns oca-web's two commits."""
    heads = {}
    for repo in ("oca-web", "shared", "tracking", "named"):
        path = root / "src" / repo
        path.mkdir(parents=True)
        git(path, "init", "-q")
        commit(path, "2026-10-01", {"a/__manifest__.py": "{}\n"})
        commit(path, "2026-10-02", {"a/models.py": "x\n"})
        heads[repo] = subprocess.run(["git", "-C", str(path), "rev-list", "HEAD"], capture_output=True,
                                     text=True, check=True).stdout.split()
    git(root / "src/oca-web", "checkout", "-q", heads["oca-web"][1])
    (root / "addons.yaml").write_text(
        'ENV:\n  DEFAULT_REPO_PATTERN: "https://github.com/OCA/{}.git"\n  ODOO_VERSION: "16.0"\n\n'
        'tracking:\n  - "a"\n'
        f'oca-web:              # pinned to an exact commit\n  revision: {heads["oca-web"][0]}\n  modules:\n    - "a"\n'
        'named:\n  revision: 16.0\n  modules:\n    - "a"\n'
        'missing:\n  revision: 0123456789abcdef0123456789abcdef01234567\n  modules:\n    - "a"\n'
        '---\n# shared modules\nENV:\n  DEFAULT_REPO_PATTERN: "https://github.com/acme/{}.git"\n'
        f'"shared":  # ours\n  revision: "{heads["shared"][0]}"  # the last release\n  modules:\n    - "a"\n')
    return heads["oca-web"]


@case
def a_repo_off_its_addons_yaml_pin_stops_a_new_env_and_warns_otherwise():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        pin, head = pinned_repos(root)
        rc, out, _conf = run_wt_start(root)
        line = f"  oca-web: checkout {head[:12]}, addons.yaml pins {pin[:12]}"
        assert rc == 3 and line in out and "ERROR: repos off their addons.yaml or repos.yaml pin" in out, (rc, out)
        assert "WT_SKIP_PIN_CHECK=1" in out and f"`nix run .#update-repos` in {root} " in out, out
        assert UNCLONED_LINE in out and out.count("addons.yaml pins") == 2, out  # shared at its pin, the rest left out
        log = (root / "stubs.log").read_text()
        assert "wt-link.sh" not in log and "wt-restore.sh" not in log, log
        assert not (root / ".worktrees/_env/x/db").exists(), "nothing recorded for the env"

        rc, out, _conf = run_wt_start(root, extra_env={"WT_SKIP_PIN_CHECK": "1"})
        assert rc == 0 and "WARNING: repos off their addons.yaml or repos.yaml pin" in out and line in out, (rc, out)
        assert "nix run .#update-repos" in out and "ERROR" not in out, out
        assert "wt-restore.sh x" in (root / "stubs.log").read_text()

        # an env keeping its DB is warned, not stopped
        (root / "bin/psql").write_text('#!/usr/bin/env bash\ncase "$*" in *pg_database*) echo 1 ;; esac\n')
        rc, out, _conf = run_wt_start(root)
        assert rc == 0 and "WARNING" in out and line in out and "nix run .#update-repos" in out, (rc, out)

        git(root / "src/oca-web", "checkout", "-q", pin)
        rc, out, _conf = run_wt_start(root)
        assert rc == 0 and "oca-web" not in out, (rc, out)


UNCLONED_LINE = "  missing: no checkout at src/missing, addons.yaml pins 0123456789ab"


@case
def odoo_off_its_repos_yaml_pin_stops_a_new_env_too():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        pin, _head = pinned_repos(root)
        git(root / "src/oca-web", "checkout", "-q", pin)   # only Odoo off its pin
        core = root / "src/odoo"
        core.mkdir(parents=True)
        git(core, "init", "-q")
        commit(core, "2026-10-01", {"odoo/__init__.py": "\n"})
        commit(core, "2026-10-02", {"odoo/release.py": "x\n"})
        heads = subprocess.run(["git", "-C", str(core), "rev-list", "HEAD"], capture_output=True,
                               text=True, check=True).stdout.split()
        git(core, "checkout", "-q", heads[1])
        (root / "repos.yaml").write_text(
            "./src/odoo:\n  remotes:\n    github: https://github.com/odoo/odoo.git\n"
            f"  target: github 16.0\n  revision: {heads[0]}\n")
        rc, out, _conf = run_wt_start(root)
        line = f"  src/odoo: checkout {heads[1][:12]}, repos.yaml pins {heads[0][:12]}"
        assert rc == 3 and line in out and "ERROR: repos off their addons.yaml or repos.yaml pin" in out, (rc, out)
        git(core, "checkout", "-q", heads[0])
        rc, out, _conf = run_wt_start(root)
        assert rc == 0 and "src/odoo" not in out, (rc, out)


@case
def a_pinned_repo_never_cloned_warns_and_the_env_starts():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        pin, _head = pinned_repos(root)
        git(root / "src/oca-web", "checkout", "-q", pin)
        rc, out, _conf = run_wt_start(root)
        assert rc == 0 and "WARNING: repos off their addons.yaml or repos.yaml pin" in out and UNCLONED_LINE in out, (rc, out)
        assert "nix run .#update-repos" in out and "ERROR" not in out, out
        assert "wt-restore.sh x" in (root / "stubs.log").read_text()

        # a directory that is no git checkout is not one: git there would answer for the project's repo
        git(root, "init", "-q")
        git(root, "commit", "-q", "--allow-empty", "-m", "the project")
        (root / "src/missing").mkdir()
        rc, out, _conf = run_wt_start(root)
        assert rc == 0 and UNCLONED_LINE in out and "missing: checkout" not in out, (rc, out)

        yaml = root / "addons.yaml"
        yaml.write_text(yaml.read_text().replace('missing:\n  revision: 0123456789abcdef0123456789abcdef01234567\n'
                                                 '  modules:\n    - "a"\n', ""))
        rc, out, _conf = run_wt_start(root)
        assert rc == 0 and "addons.yaml" not in out, (rc, out)


@case
def wt_list_names_the_repos_off_their_pin_on_stderr_while_an_env_links_them():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        _cmd, env, _events = stop_project(root)
        (root / "scripts/wt-list.sh").write_text(render_script(SRC.with_name("wt-list.sh.jinja")))
        pin, head = pinned_repos(root)

        def wt_list():
            run = subprocess.run(["bash", str(root / "scripts/wt-list.sh")], capture_output=True, text=True,
                                 env=env, stdin=subprocess.DEVNULL, timeout=60)
            assert run.returncode == 0 and run.stdout.splitlines()[1].split()[0] == "x", run.stdout + run.stderr
            assert len(run.stdout.splitlines()) == 2, run.stdout  # the table alone
            return run.stderr

        err = wt_list()
        assert err.startswith("WARNING: repos off their addons.yaml or repos.yaml pin, which the envs above link:\n"), err
        assert f"  oca-web: checkout {head[:12]}, addons.yaml pins {pin[:12]}\n" in err and UNCLONED_LINE in err, err
        assert f"`nix run .#update-repos` in {root} " in err, err
        (root / ".worktrees/_env/x/vanilla").write_text("")
        assert wt_list() == "", "a vanilla env links none of them"


@case
def a_vanilla_env_skips_the_pin_check():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        pinned_repos(root)
        rc, out, _conf = run_wt_start(root, argv=("x", "--vanilla"))
        assert rc == 0 and "addons.yaml" not in out, (rc, out)


def env_repo_project(tmp):
    """A project cloned from a bare origin whose default branch is main (README.md "a").
    Returns (project root, origin, a second clone to push from)."""
    origin, seed, root = tmp / "origin.git", tmp / "seed", tmp / "proj"
    git(tmp, "init", "-q", "--bare", "-b", "main", str(origin))
    git(tmp, "clone", "-q", str(origin), str(seed))
    git(seed, "checkout", "-qb", "main")
    commit(seed, "2026-10-01", {"README.md": "a\n"})
    git(seed, "push", "-q", "origin", "main")
    git(tmp, "clone", "-q", str(origin), str(root))
    return root, origin, seed


def head_of(tree):
    return subprocess.run(["git", "-C", str(tree), "rev-parse", "--abbrev-ref", "HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip()


@case
def env_repo_flag_checks_out_the_project_repo_on_the_slug_off_origin():
    with tempfile.TemporaryDirectory() as tmp:
        root, _origin, seed = env_repo_project(pathlib.Path(tmp))
        commit(seed, "2026-10-02", {"README.md": "b\n"})   # origin moved on since the clone
        git(seed, "push", "-q", "origin", "main")
        commit(root, "2026-10-03", {"local.txt": "x\n"})   # a local main commit is not the base
        rc, out, _conf = run_wt_start(root, argv=("x", "--env-repo"))
        tree = root / ".worktrees/_envrepo/x"
        assert rc == 0 and f"ENVREPO: {tree}" in out.splitlines(), out
        assert head_of(tree) == "x" and (tree / "README.md").read_text() == "b\n", out
        assert not (tree / "local.txt").exists(), "branched off local main, not origin's"


@case
def an_env_repo_worktree_is_kept_and_reported_by_every_later_run():
    with tempfile.TemporaryDirectory() as tmp:
        root, _origin, _seed = env_repo_project(pathlib.Path(tmp))
        tree = root / ".worktrees/_envrepo/x"
        rc, out, _conf = run_wt_start(root, argv=("--env-repo", "x"))
        assert rc == 0 and tree.is_dir(), out
        (tree / "draft.py").write_text("wip\n")
        for argv in (("x", "--env-repo"), ("x",)):
            rc, out, _conf = run_wt_start(root, argv=argv)
            assert rc == 0 and f"ENVREPO: {tree}" in out.splitlines(), (argv, out)
            assert (tree / "draft.py").read_text() == "wip\n", argv


@case
def a_worktree_at_the_top_of_a_long_list_is_found_there():
    """git lists the worktrees by path; past a pipe's buffer it is still writing when the env's own
    line, near the top, has matched."""
    with tempfile.TemporaryDirectory() as tmp:
        root, _origin, _seed = env_repo_project(pathlib.Path(tmp))
        tree = root / ".worktrees/_envrepo/x"
        rc, out, _conf = run_wt_start(root, argv=("x", "--env-repo"))
        assert rc == 0 and tree.is_dir(), out
        ask = lambda *args: subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout
        head = ask("rev-parse", "HEAD")
        for n in range(2000):
            admin = root / f".git/worktrees/other{n}"
            admin.mkdir()
            (admin / "gitdir").write_text(f"/zz/{'long-' * 20}{n}/.git\n")
            (admin / "commondir").write_text("../..\n")
            (admin / "HEAD").write_text(head)
        listed = ask("worktree", "list", "--porcelain")
        assert len(listed) > 200_000 and listed.index(f"worktree {tree}\n") < 1000, listed[:500]
        rc, out, _conf = run_wt_start(root, argv=("x", "--env-repo"))
        assert rc == 0 and f"ENVREPO: {tree}" in out.splitlines(), out


@case
def an_env_repo_branch_that_exists_is_checked_out_with_its_commits():
    with tempfile.TemporaryDirectory() as tmp:
        root, _origin, _seed = env_repo_project(pathlib.Path(tmp))
        git(root, "checkout", "-qb", "x")
        commit(root, "2026-10-02", {"scripts/PROJ-1/fix.py": "pass\n"})
        git(root, "checkout", "-q", "main")
        rc, out, _conf = run_wt_start(root, argv=("x", "--env-repo"))
        tree = root / ".worktrees/_envrepo/x"
        assert rc == 0 and head_of(tree) == "x" and (tree / "scripts/PROJ-1/fix.py").exists(), out


@case
def an_env_repo_branch_only_on_origin_is_checked_out_with_its_commits():
    with tempfile.TemporaryDirectory() as tmp:
        root, _origin, seed = env_repo_project(pathlib.Path(tmp))
        push_branch(seed, "main", "x", {"CONTEXT.md": "term\n"})
        rc, out, _conf = run_wt_start(root, argv=("x", "--env-repo"))
        tree = root / ".worktrees/_envrepo/x"
        assert rc == 0 and head_of(tree) == "x" and (tree / "CONTEXT.md").exists(), out


def push_branch(seed, base, name, files, when="2026-10-04"):
    """Commit `files` on branch `name` (made off `base` when new) in clone `seed` and push it."""
    known = subprocess.run(["git", "-C", str(seed), "show-ref", "-q", "--verify", f"refs/heads/{name}"]).returncode == 0
    git(seed, "checkout", "-q", *([name] if known else ["-b", name, base]))
    commit(seed, when, files)
    git(seed, "push", "-q", "origin", name)


def addons_project(tmp):
    """A laid-out project whose addons repo is a real clone of an origin on 16.0 (acme_a), git no
    longer stubbed for it. Returns (project root, addons clone, a second clone to push from)."""
    root, origin, seed, addons = tmp / "proj", tmp / "addons.git", tmp / "seed", tmp / "proj/src/acme-addons"
    root.mkdir()
    rc, out, _conf = run_wt_start(root)
    assert rc == 0, out
    (root / "bin/git").unlink()
    git(tmp, "init", "-q", "--bare", "-b", "16.0", str(origin))
    git(tmp, "clone", "-q", str(origin), str(seed))
    git(seed, "checkout", "-qb", "16.0")
    commit(seed, "2026-10-01", {"acme_a/__manifest__.py": "{}\n"})
    git(seed, "push", "-q", "origin", "16.0")
    git(tmp, "clone", "-q", str(origin), str(addons))
    return root, addons, seed


@case
def an_addons_branch_only_on_origin_is_checked_out_with_its_commits():
    # a PR's branch started on a machine that never had it (a shared test server) came up as a
    # new branch of that name off 16.0, without a word: its testers saw none of the change
    with tempfile.TemporaryDirectory() as tmp:
        root, _addons, seed = addons_project(pathlib.Path(tmp))
        push_branch(seed, "16.0", "x", {"acme_a/models.py": "pr\n"})
        rc, out, _conf = run_wt_start(root)
        tree = root / ".worktrees/x"
        assert rc == 0 and head_of(tree) == "x" and (tree / "acme_a/models.py").exists(), out
        assert "Branch x of acme-addons: taken from origin" in out.splitlines() and "WARNING" not in out, out


@case
def a_slug_with_no_branch_starts_off_mainline_even_after_origin_dropped_one_of_that_name():
    with tempfile.TemporaryDirectory() as tmp:
        root, addons, seed = addons_project(pathlib.Path(tmp))
        push_branch(seed, "16.0", "x", {"acme_a/models.py": "old\n"})
        push_branch(seed, "16.0", "feature/x", {"acme_a/models.py": "another branch\n"})
        git(addons, "fetch", "-q", "origin")          # its remote-tracking ref outlives the branch
        git(seed, "push", "-q", "origin", ":x")
        rc, out, _conf = run_wt_start(root)
        tree = root / ".worktrees/x"
        assert rc == 0 and head_of(tree) == "x" and not (tree / "acme_a/models.py").exists(), out
        assert "taken from origin" not in out and "WARNING" not in out, out


@case
def a_local_branch_behind_its_origin_is_kept_and_named():
    with tempfile.TemporaryDirectory() as tmp:
        root, addons, seed = addons_project(pathlib.Path(tmp))
        push_branch(seed, "16.0", "x", {"acme_a/models.py": "one\n"})
        git(addons, "fetch", "-q", "origin")
        git(addons, "branch", "-q", "x", "origin/x")
        push_branch(seed, "16.0", "x", {"acme_a/models.py": "two\n"}, when="2026-10-05")
        tree = root / ".worktrees/x"
        for run in ("the local branch checked out", "the worktree there already"):
            rc, out, _conf = run_wt_start(root)
            assert rc == 0 and (tree / "acme_a/models.py").read_text() == "one\n", (run, out)
            assert "WARNING: branch x of acme-addons is 1 commit(s) behind origin" in out, (run, out)
        git(tree, "merge", "-q", "--ff-only", "origin/x")
        commit(tree, "2026-10-06", {"acme_a/models.py": "local work, not pushed\n"})
        rc, out, _conf = run_wt_start(root)
        assert rc == 0 and "WARNING" not in out, out
        # a worktree switched to a follow-up branch is not on x, so x's origin says nothing of it
        git(tree, "checkout", "-qb", "follow-up", "origin/16.0")
        rc, out, _conf = run_wt_start(root)
        assert rc == 0 and "WARNING" not in out and head_of(tree) == "follow-up", out


@case
def an_origin_that_does_not_answer_for_the_branch_stops_the_start():
    # taken for "no such branch", it would be the new branch off mainline again
    with tempfile.TemporaryDirectory() as tmp:
        root, _addons, seed = addons_project(pathlib.Path(tmp))
        push_branch(seed, "16.0", "x", {"acme_a/models.py": "pr\n"})
        (root / "bin/git").write_text('#!/usr/bin/env bash\ncase "$*" in *ls-remote*) exit 128 ;; esac\n'
                                      f'exec {shlex.quote(shutil.which("git"))} "$@"\n')
        (root / "bin/git").chmod(0o755)
        rc, out, _conf = run_wt_start(root)
        assert rc == 1 and "ERROR: cannot ask origin of acme-addons for branch x" in out, (rc, out)
        assert not (root / ".worktrees/x").exists(), out


@case
def without_the_flag_there_is_no_env_repo_worktree():
    with tempfile.TemporaryDirectory() as tmp:
        root, _origin, _seed = env_repo_project(pathlib.Path(tmp))
        rc, out, _conf = run_wt_start(root)
        assert rc == 0 and "ENVREPO" not in out and not (root / ".worktrees/_envrepo").exists(), out


@case
def the_flag_on_a_project_that_is_no_git_clone_stops_before_anything_is_made():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        rc, out, conf_path = run_wt_start(root, argv=("x", "--env-repo"))
        assert rc == 1 and "--env-repo needs" in out and not conf_path.exists(), (rc, out)


@case
def an_unknown_option_or_a_second_slug_is_refused_before_anything_is_made():
    for argv in (("x", "--envrepo"), ("x", "y"), ()):
        with tempfile.TemporaryDirectory() as tmp:
            rc, out, conf_path = run_wt_start(pathlib.Path(tmp), argv=argv)
            assert rc == 2 and "usage: wt-start.sh <slug> [--env-repo]" in out, (argv, rc, out)
            assert not conf_path.exists(), argv


def stubs_log(root):
    path = root / "stubs.log"
    return path.read_text().splitlines() if path.exists() else []


@case
def a_vanilla_env_inits_its_db_without_worktree_farm_dump_or_queue_job():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        rc, out, conf_path = run_wt_start(root, argv=("x", "--vanilla=purchase,account", "--country=ph"))
        log = stubs_log(root)
        assert rc == 0 and "wt-init.sh x --modules=purchase,account --country=PH" in log, (out, log)
        assert any(line.startswith("wt-bootstrap.sh") and "(WT_VANILLA)" in line for line in log), log
        assert not any(line.startswith(("wt-restore.sh", "wt-link.sh", "git ")) for line in log), log
        assert "VANILLA: " in out and "WORKTREE:" not in out and "BRANCH:" not in out, out
        assert "DB: wt_x\n" in out and "URL: http://wt_x.localhost:1700/web" in out, out
        found = parse_conf(conf_path.read_text())
        assert found["options"]["server_wide_modules"] == "base,web" and "queue_job" not in found, found
        env_dir = conf_path.parent
        assert (env_dir / "vanilla").exists() and not (env_dir / "dump").exists(), sorted(env_dir.iterdir())
        assert (env_dir / "db").read_text() == "wt_x\n"


@case
def a_vanilla_env_stays_vanilla_without_a_dump_and_installs_what_a_later_run_names():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        rc, out, _conf = run_wt_start(root, argv=("x", "--vanilla"))
        assert rc == 0 and stubs_log(root)[-1] == "wt-init.sh x", (out, stubs_log(root))
        for dump in (root / "backup").glob("*.dump"):
            dump.unlink()
        rc, out, _conf = run_wt_start(root)
        assert rc == 0 and "VANILLA: " in out and stubs_log(root)[-1] == "wt-init.sh x", (out, stubs_log(root))
        rc, out, _conf = run_wt_start(root, argv=("x", "--vanilla=stock"))
        assert rc == 0 and stubs_log(root)[-1] == "wt-init.sh x --modules=stock", (out, stubs_log(root))
        assert not any(line.startswith("wt-restore.sh") for line in stubs_log(root)), stubs_log(root)


@case
def vanilla_is_refused_on_a_restored_env_with_wt_dump_and_with_bad_options():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        rc, out, _conf = run_wt_start(root)
        assert rc == 0, out
        rc, out, _conf = run_wt_start(root, argv=("x", "--vanilla"))
        assert rc == 2 and "holds a restore of the prod dump" in out, out
        assert not (root / ".worktrees/_env/x/vanilla").exists(), out
        dump = newest(root / "elsewhere/odoo_2026-10-21-08-52-07.dump")
        for argv, extra, said in ((("y", "--vanilla"), {"WT_DUMP": str(dump)}, "a vanilla env restores none"),
                                  (("y", "--country=PH"), {}, "--country goes with --vanilla"),
                                  (("y", "--vanilla=purchase, account"), {}, "no spaces"),
                                  (("y", "--vanilla=Purchase"), {}, "no spaces"),
                                  (("y", "--vanilla", "--country=PHL"), {}, "two-letter ISO code")):
            rc, out, _conf = run_wt_start(root, argv=argv, extra_env=extra)
            assert rc == 2 and said in out, (argv, rc, out)
            assert not (root / ".worktrees/_env/y").exists(), argv


@case
def a_fresh_env_checks_out_the_worktree_and_inits_its_db_with_queue_job_and_no_dump():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        run_wt_start(root, argv=("--help",))  # lays the project out, refused
        for dump in (root / "backup").glob("*.dump"):
            dump.unlink()
        rc, out, conf_path = run_wt_start(root, argv=("x", "--fresh=acme_a,acme_b", "--country=ph"))
        log = stubs_log(root)
        assert rc == 0 and log[-1] == "wt-init.sh x --modules=acme_a,acme_b --country=PH", (out, log)
        assert any(line.startswith("wt-bootstrap.sh") and line.endswith(" (WT_FRESH)") for line in log), log
        assert any(line.startswith("wt-link.sh") for line in log), log
        assert any(line.startswith(f"git -C {root}/src/acme-addons fetch") for line in log), log
        assert not any(line.startswith("wt-restore.sh") or "(WT_VANILLA)" in line for line in log), log
        assert f"WORKTREE: {root}/.worktrees/x\n" in out and "BRANCH: x\n" in out and "FRESH: " in out, out
        assert "VANILLA" not in out and "DB: wt_x\n" in out and "URL: http://wt_x.localhost:1700/web" in out, out
        found = parse_conf(conf_path.read_text())
        assert found["options"]["server_wide_modules"] == "base,web,queue_job" and "queue_job" in found, found
        env_dir = conf_path.parent
        assert (env_dir / "fresh").exists() and not (env_dir / "vanilla").exists(), sorted(env_dir.iterdir())
        assert not (env_dir / "dump").exists() and (env_dir / "db").read_text() == "wt_x\n"


@case
def a_fresh_env_stays_fresh_and_installs_what_a_later_run_names():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        rc, out, _conf = run_wt_start(root, argv=("x", "--fresh"))
        assert rc == 0 and stubs_log(root)[-1] == "wt-init.sh x", (out, stubs_log(root))
        rc, out, _conf = run_wt_start(root)
        assert rc == 0 and "FRESH: " in out and stubs_log(root)[-1] == "wt-init.sh x", (out, stubs_log(root))
        rc, out, _conf = run_wt_start(root, argv=("x", "--fresh=acme_c"))
        assert rc == 0 and stubs_log(root)[-1] == "wt-init.sh x --modules=acme_c", (out, stubs_log(root))
        assert not any(line.startswith("wt-restore.sh") for line in stubs_log(root)), stubs_log(root)


@case
def fresh_is_refused_beside_vanilla_on_a_restored_or_vanilla_env_and_with_wt_dump():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        rc, out, _conf = run_wt_start(root)
        assert rc == 0, out
        rc, out, _conf = run_wt_start(root, argv=("x", "--fresh"))
        assert rc == 2 and "env x holds a restore of a dump: a fresh env needs a slug of its own" in out, out
        assert not (root / ".worktrees/_env/x/fresh").exists(), out
        (root / ".worktrees/_env/v").mkdir()
        (root / ".worktrees/_env/v/vanilla").write_text("")
        rc, out, _conf = run_wt_start(root, argv=("v", "--fresh"))
        assert rc == 2 and "env v is vanilla" in out and not (root / ".worktrees/_env/v/fresh").exists(), out
        (root / ".worktrees/_env/f").mkdir()
        (root / ".worktrees/_env/f/fresh").write_text("")
        (root / ".worktrees/_env/f/db").write_text("wt_f\n")
        rc, out, _conf = run_wt_start(root, argv=("f", "--vanilla"))
        assert rc == 2 and "env f holds a fresh DB" in out and not (root / ".worktrees/_env/f/vanilla").exists(), out
        dump = newest(root / "elsewhere/odoo_2026-10-21-08-52-07.dump")
        for argv, extra, said in ((("y", "--fresh"), {"WT_DUMP": str(dump)}, "a fresh env restores none"),
                                  (("y", "--fresh", "--vanilla"), {}, "--vanilla or --fresh, not both"),
                                  (("y", "--fresh=Acme_a"), {}, "--fresh=Acme_a: module names separated by commas"),
                                  (("y", "--country=PH"), {}, "--country goes with --vanilla or --fresh"),
                                  (("y", "--fresh", "--country=PHL"), {}, "two-letter ISO code")):
            rc, out, _conf = run_wt_start(root, argv=argv, extra_env=extra)
            assert rc == 2 and said in out, (argv, rc, out)
            assert not (root / ".worktrees/_env/y").exists(), argv


@case
def a_fresh_env_on_repos_off_their_pin_is_warned_and_made():
    # no dump for the code to be older than: its modules install on the code as it is
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        pinned_repos(root)
        rc, out, _conf = run_wt_start(root, argv=("x", "--fresh=acme_a"))
        assert rc == 0 and "WARNING: repos off their addons.yaml or repos.yaml pin" in out, (rc, out)
        assert "ERROR" not in out and stubs_log(root)[-1] == "wt-init.sh x --modules=acme_a", (out, stubs_log(root))


@case
def a_seed_dump_dir_of_its_own_is_what_a_new_env_restores_and_backup_stays_out():
    # a project whose production runs an older Odoo: backup/ holds its dump, the migration's source
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        answers = {"seed_dump_dir": "backup/rehearsal"}
        rc, out, _conf = run_wt_start(root, answers=answers)
        assert rc == 1 and f"no seed dump in {root}/backup/rehearsal" in out and "--fresh=<modules>" in out, out
        assert "download-backup" not in out and not (root / ".worktrees/_env/x/dump").exists(), out
        newest(root / "backup/odoo_2026-12-20-18-30-06.dump")  # production's, the newest of all
        rehearsal = root / "backup/rehearsal/odoo_2026-12-01-09-00-00.dump"
        rehearsal.parent.mkdir(parents=True)
        rehearsal.write_bytes(b"")
        rc, out, _conf = run_wt_start(root, answers=answers)
        assert rc == 0 and "wt-restore.sh x" in stubs_log(root), (out, stubs_log(root))
        env_dir = root / ".worktrees/_env/x"
        assert (env_dir / "dump").read_text() == f"{rehearsal}\n" and "DB: wt_x_120126\n" in out, out
    # the default renders the line it always had
    assert 'BACKUP_DIR="$PROJ/backup"                           # prod seed dump lives here\n' in render_script(COMMON_SRC)
    assert 'BACKUP_DIR="$PROJ/backup/rehearsal"\n' in render_script(COMMON_SRC, seed_dump_dir="backup/rehearsal")


RESTORE_SRC = SRC.with_name("wt-restore.sh.jinja")
DUMP = "odoo_2026-10-13-18-30-06.dump"
INSTALLED = ("base", *(f"acme_{name}" for name in "abcdefghi"))
CHANGED = "acme_b,acme_c,acme_d,acme_f,acme_g,acme_h,acme_i"
EVERY_CUSTOM = "acme_a,acme_b,acme_c,acme_d,acme_f,acme_g,acme_h,acme_i"
FILESTORE = ".worktrees/_env/x/data/filestore"
FARM = ".worktrees/_env/x/data/addons/16.0"


def git(repo, *args, when=None):
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t",
           "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    if when:
        stamp = when if "T" in when else f"{when}T12:00:00+0000"
        env |= {"GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp}
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env)


def commit(repo, when, files=(), removed=(), moved=()):
    for path, text in dict(files).items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)
    for path in removed:
        git(repo, "rm", "-rq", path)
    for source, target in moved:
        git(repo, "mv", source, target)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", f"change of {when}", when=when)


def acme_history(repo, dirty=True, session=False, origin=True):
    """acme_a..i on 10-01; acme_a changes on 10-10 and at 09:00 on 10-12, acme_f at 11:00
    on 10-12 (after the dump day's first instant anywhere, 10:00 UTC), acme_g at 05:00 on
    the dump's day 10-13; on 10-14 acme_b, README and a new acme_new change, acme_e goes, a
    file moves from acme_h to acme_b and acme_i gains a non-ASCII path; a branch on acme_c
    written on 10-12 is merged on 10-15; acme_d is changed and not committed (all UTC).
    origin/16.0 is main; a `session` branch on top has a commit of 10-11 on acme_a."""
    git(repo, "init", "-qb", "main")
    commit(repo, "2026-10-01", {f"acme_{name}/__manifest__.py": "{}\n" for name in "abcdefghi"}
           | {"README.md": "r\n", "acme_h/data.py": "h\n"})
    commit(repo, "2026-10-10", {"acme_a/models.py": "a\n"})
    git(repo, "checkout", "-qb", "feature")
    commit(repo, "2026-10-12", {"acme_c/models.py": "c\n"})
    git(repo, "checkout", "-q", "main")
    commit(repo, "2026-10-12T09:00:00+0000", {"acme_a/models.py": "a2\n"})
    commit(repo, "2026-10-12T11:00:00+0000", {"acme_f/models.py": "f\n"})
    commit(repo, "2026-10-13T05:00:00+0000", {"acme_g/models.py": "g\n"})
    commit(repo, "2026-10-14", {"acme_b/models.py": "b\n", "README.md": "r2\n", "acme_new/__manifest__.py": "{}\n",
                                "acme_i/static/ü.txt": "i\n"},
           removed=["acme_e"], moved=[("acme_h/data.py", "acme_b/data.py")])
    git(repo, "merge", "-q", "--no-ff", "-m", "merge feature", "feature", when="2026-10-15")
    if origin:
        git(repo, "update-ref", "refs/remotes/origin/16.0", "main")
    if session:
        git(repo, "checkout", "-qb", "session")
        commit(repo, "2026-10-11", {"acme_a/session.py": "s\n"})
    if dirty:
        (repo / "acme_d/__manifest__.py").write_text("{'version': 2}\n")


# Stands in for `odoo shell` reading a script on stdin: the script runs against an odoo whose
# neutralize module logs the modules asked for, and an env whose cursor logs what it runs.
SHELL_STUB = '''\
import sys, types
calls = open(sys.argv[1], "a")
def get_neutralization_queries(modules):
    modules = list(modules)
    calls.write("neutralization-queries %s\\n" % ",".join(modules))
    for module in modules:
        yield "-- %s/data/neutralize.sql" % module
class Cursor:
    def execute(self, query):
        calls.write("execute %s\\n" % query)
    def commit(self):
        calls.write("commit\\n")
odoo, modules, neutralize = (types.ModuleType(name) for name in ("odoo", "odoo.modules", "odoo.modules.neutralize"))
neutralize.get_neutralization_queries = get_neutralization_queries
odoo.modules, modules.neutralize = modules, neutralize
sys.modules.update({"odoo": odoo, "odoo.modules": modules, "odoo.modules.neutralize": neutralize})
exec(sys.stdin.read(), {"__name__": "__main__", "odoo": odoo, "env": types.SimpleNamespace(cr=Cursor())})
calls.close()
sys.exit(int(sys.argv[2]))
'''


def wt_restore_project(root, dump=DUMP, installed=INSTALLED, installed_after=None, update_rc=0, shell_rc=0,
                       exists="", neutralized="True", tz="UTC", filestore=(), update_log_dir=False, versions=None,
                       neutralize_rc=0, neutralize_files=(), failing_before_update=(), odoo_files=(), module_list_fails=False,
                       update_log_text=None, neutralize_log_text=None, openerp_files=(), **history):
    """Lay out a project at `root` with the rendered wt-restore.sh for slug `x` on an acme_history worktree.

    psql, pg_restore and the profile's odoo are stubs logging their argv, in call
    order, to one file; an odoo on PATH logs as PATH-odoo and fails. psql finds
    wt_x when `exists` is "1", its database.is_neutralized holding `neutralized`
    (Odoo 20's 'True' by default, '' for none, None: the query fails), and
    answers the installed-module query with `installed`, after a `-u` with
    `installed_after` when given; odoo on a `-u` files an attachment in the
    staging DB's filestore and exits `update_rc`, and `odoo shell` runs its stdin
    under SHELL_STUB and exits `shell_rc`. `filestore` lists files there
    beforehand; `update_log_dir` makes update.log a directory. `versions` maps a module
    to (its latest_version in the dump, its manifest version in the session farm or None
    for a module the farm does not hold); psql answers the version query with them.
    `odoo neutralize` exits `neutralize_rc`; `neutralize_files` lists the farm modules with a
    manifest and a data/neutralize.sql (a name ending in ':nofile', a manifest only), `odoo_files`
    maps a module to the Odoo folder (odoo/addons or addons) holding its manifest and file, psql
    running one of `failing_before_update` fails until a `-u` ran, and with `module_list_fails` the
    module-by-module pass cannot read the installed modules.
    Returns the command of a run, its environment and the calls file.
    """
    scripts, bin_dir, odoo_bin, calls = root / "scripts", root / "bin", root / ".nix-profile/bin", root / "calls"
    for d in (scripts, bin_dir, odoo_bin, root / "backup", root / ".worktrees/_env/x", root / ".worktrees/x"):
        d.mkdir(parents=True)
    (root / ".worktrees/_env/x/odoo.conf").write_text("[options]\n")
    if update_log_dir:
        (root / ".worktrees/_env/x/update.log").mkdir()
    if update_log_text is not None:
        (root / ".worktrees/_env/x/update.log").write_text(update_log_text)
    if neutralize_log_text is not None:
        (root / ".worktrees/_env/x/neutralize.log").write_text(neutralize_log_text)
    for module in openerp_files:
        (root / FARM / module / "data").mkdir(parents=True, exist_ok=True)
        (root / FARM / module / "__openerp__.py").write_text("{}\n")
        (root / FARM / module / "data/neutralize.sql").write_text(f"-- {module}\n")
    (root / "backup" / dump).write_bytes(b"")
    for path in filestore:
        (root / FILESTORE / path).parent.mkdir(parents=True, exist_ok=True)
        (root / FILESTORE / path).write_text("old\n")
    acme_history(root / ".worktrees/x", **history)
    for src in (RESTORE_SRC, COMMON_SRC):
        (scripts / src.name.removesuffix(".jinja")).write_text(render_script(src))
    (root / "shell.py").write_text(SHELL_STUB)
    version_rows = []
    for module, (in_dump, on_disk) in (versions or {}).items():
        version_rows.append(f"{module}|{in_dump}")
        if on_disk is not None:
            (root / FARM / module).mkdir(parents=True)
            (root / FARM / module / "__manifest__.py").write_text(f"{{'name': 'M', 'version': {on_disk!r}}}\n")
    for module in neutralize_files:
        name, _, flag = module.partition(":")
        (root / FARM / name / "data").mkdir(parents=True, exist_ok=True)
        (root / FARM / name / "__manifest__.py").write_text("{}\n")
        if flag != "nofile":
            (root / FARM / name / "data/neutralize.sql").write_text(f"-- {name}\n")
    for module, folder in dict(odoo_files).items():
        (root / "src/odoo" / folder / module / "data").mkdir(parents=True, exist_ok=True)
        (root / "src/odoo" / folder / module / "__manifest__.py").write_text("{}\n")
        (root / "src/odoo" / folder / module / "data/neutralize.sql").write_text(f"-- {module}\n")
    attachment, updated = root / FILESTORE / "wt_x_restoring/ab/ab12", root / "updated"
    failing = "".join(f'  *"{module}/data/neutralize.sql"*) [ -e {updated} ] || {{ echo "ERROR:  relation of {module} does not exist" >&2; exit 1; }} ;;\n'
                      for module in failing_before_update)
    after = shlex.join(installed if installed_after is None else installed_after)
    flag_answer = ('echo "ERROR:  relation \\"ir_config_parameter\\" does not exist" >&2; exit 1'
                   if neutralized is None else f"echo {shlex.quote(neutralized)}")
    stubs = {
        bin_dir / "psql": f'case "$*" in\n  *pg_database*) printf "%s" {shlex.quote(exists)} ;;\n'
                          f'{failing}'
                          + ('  *"\'to remove\'"*) exit 1 ;;\n' if module_list_fails else '') +
                          f'  *is_neutralized*) {flag_answer} ;;\n'
                          '  *"FROM res_users"*) echo 1 ;;\n'
                          '  *"FROM ir_attachment"*) echo 7 ;;\n'
                          f'  *latest_version*) printf "%s\\n" {shlex.join(version_rows)} | sed "/^$/d" ;;\n'
                          f'  *ir_module_module*) if [ -e {updated} ]; then printf "%s\\n" {after}; '
                          f'else printf "%s\\n" {shlex.join(installed)}; fi ;;\nesac\n',
        bin_dir / "pg_restore": "",
        bin_dir / "odoo": "exit 1\n",
        odoo_bin / "odoo": f'case " $* " in\n'
                           f'  *" neutralize "*) exit {neutralize_rc} ;;\n'
                           f'  *" -u "*) mkdir -p {attachment.parent}; echo new > {attachment}; touch {updated}\n'
                           f'    exit {update_rc} ;;\n'
                           f'  *" shell "*) exec {shlex.quote(sys.executable)} {root / "shell.py"} {calls} {shell_rc} ;;\n'
                           'esac\n',
    }
    for path, body in stubs.items():
        name = "PATH-odoo" if path == bin_dir / "odoo" else path.name
        path.write_text(f'#!/usr/bin/env bash\necho "{name} $*" >> "{calls}"\n{body}')
        path.chmod(0o755)
    env = {**os.environ, "HOME": str(root), "WT_TEST_PROJECT_DIR": str(root), "TZ": tz,
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    return ["bash", str(scripts / "wt-restore.sh"), "x"], env, calls


def run_wt_restore(dump=DUMP, extra_env=None, logs=None, **options):
    """Run wt_restore_project's wt-restore.sh, `extra_env` added to its environment; returns the exit
    code, stdout+stderr, the calls and the filestore's files; `logs`, a dict, gets the text of the
    env's neutralize.log and update.log."""
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, calls = wt_restore_project(root, dump, **options)
        env.pop("WT_SKIP_PIN_CHECK", None)
        proc = subprocess.run(cmd, capture_output=True, text=True, env={**env, **(extra_env or {})},
                              stdin=subprocess.DEVNULL)
        files = sorted(str(p.relative_to(root / FILESTORE)) for p in (root / FILESTORE).rglob("*") if p.is_file())
        if logs is not None:
            for name in ("neutralize.log", "update.log"):
                log = root / ".worktrees/_env/x" / name
                logs[name] = log.read_text() if log.is_file() else None
        return (proc.returncode, proc.stdout + proc.stderr, calls.read_text().splitlines() if calls.exists() else [],
                files)


def call_index(calls, program, *words):
    found = [i for i, line in enumerate(calls)
             if line.split()[0] == program and all(word in line.split() for word in words)]
    return found[0] if found else None


def updated_modules(calls):
    i = call_index(calls, "odoo", "-u")
    return None if i is None else calls[i].split()[calls[i].split().index("-u") + 1]


@case
def the_restore_updates_the_installed_modules_changed_since_the_dump():
    # acme_a changed before the dump, acme_new is not installed, acme_e is gone; acme_c
    # was written before the dump and merged after it, acme_d is changed in the worktree
    rc, out, calls, _files = run_wt_restore()
    assert (rc, updated_modules(calls)) == (0, CHANGED), (rc, calls, out)
    assert "-d wt_x_restoring" in calls[call_index(calls, "odoo", "-u")], calls
    assert f"since the dump (2026-10-13): {CHANGED}" in out and "WARNING" not in out, out
    assert "ERROR" not in out, out  # the EXIT trap is off once the DB has its name


@case
def the_dump_day_starts_at_its_earliest_instant_in_any_zone():
    for tz in ("UTC", "Etc/GMT+12", "Pacific/Kiritimati"):
        rc, out, calls, _files = run_wt_restore(tz=tz)
        modules = (updated_modules(calls) or "").split(",")
        assert rc == 0 and "acme_f" in modules and "acme_g" in modules and "acme_a" not in modules, (tz, calls, out)


@case
def a_moved_file_and_a_non_ascii_path_name_their_module():
    rc, out, calls, _files = run_wt_restore()
    modules = (updated_modules(calls) or "").split(",")
    assert rc == 0 and "acme_h" in modules and "acme_i" in modules, (calls, out)


@case
def a_session_branch_commit_older_than_the_dump_is_updated():
    rc, out, calls, _files = run_wt_restore(session=True)
    assert (rc, updated_modules(calls)) == (0, "acme_a," + CHANGED), (rc, calls, out)


AHEAD_VERSIONS = {
    "pinned_ahead": ("16.0.2.6.1", "16.0.2.15.0"),  # a pin bump: 15 > 6 as numbers, not as text
    "short_ahead": ("16.0.1.0.0", "1.1.0"),         # a manifest without the series
    "same": ("16.0.1.0.0", "1.0.0"),
    "trailing_zeros": ("16.0.1.0.0", "16.0.1.0"),    # equal for Odoo's parse_version: neither side
    "not_in_farm": ("16.0.1.0", None),               # Odoo's own module, in AHEAD_ODOO_FILES
}
AHEAD_ODOO_FILES = {"not_in_farm": "addons"}


@case
def a_module_newer_on_disk_than_in_the_dump_is_updated_with_the_changed_ones():
    rc, out, calls, _files = run_wt_restore(versions=AHEAD_VERSIONS, odoo_files=AHEAD_ODOO_FILES)
    assert (rc, updated_modules(calls)) == (0, CHANGED + ",pinned_ahead,short_ahead"), (rc, calls, out)
    assert f"since the dump (2026-10-13): {CHANGED}; newer on disk than in the dump: pinned_ahead,short_ahead" \
        in out, out
    assert "no code on the addons path" not in out, out


@case
def a_module_newer_on_disk_is_updated_when_no_file_changed_since_the_dump():
    rc, out, calls, _files = run_wt_restore("odoo_2026-10-20-01-00-00.dump", versions=AHEAD_VERSIONS, dirty=False,
                                            odoo_files=AHEAD_ODOO_FILES)
    assert (rc, updated_modules(calls)) == (0, "pinned_ahead,short_ahead"), (rc, calls, out)
    assert "(2026-10-20): none; newer on disk than in the dump: pinned_ahead,short_ahead" in out, out


@case
def modules_level_with_the_dump_add_nothing_to_the_update():
    level = {name: versions for name, versions in AHEAD_VERSIONS.items() if not name.endswith("_ahead")}
    rc, out, calls, _files = run_wt_restore(versions=level, odoo_files=AHEAD_ODOO_FILES)
    assert (rc, updated_modules(calls)) == (0, CHANGED), (rc, calls, out)
    assert "newer on disk" not in out, out


@case
def a_module_installed_with_no_code_on_the_addons_path_is_named_in_a_warning():
    # production uninstalled it after the dump was taken, and addons.yaml no longer pins it: its
    # views still extend the loaded ones, so a form naming one of its fields fails to render
    versions = {"dropped_b": ("16.0.1.0.1", None), "dropped_a": ("16.0.1.11.0", None),
                "odoo_core": ("16.0.1.3", None), "odoo_app": ("16.0.1.2", None), "legacy": ("16.0.1.0", None)}
    rc, out, _calls, _files = run_wt_restore(versions=versions, openerp_files=("legacy",),
                                             odoo_files={"odoo_core": "odoo/addons", "odoo_app": "addons"})
    assert rc == 0 and "STATUS: db-ready (wt_x)" in out, (rc, out)
    warnings = [line for line in out.splitlines() if "no code on the addons path" in line]
    assert warnings == [f"WARNING: installed in {DUMP} with no code on the addons path: dropped_a, dropped_b"], out
    assert "nix run .#download-backup" in out, out


@case
def binary_field_values_without_their_files_are_dropped_right_after_the_restore():
    # the dump carries no filestore: such a value fails every /web/image read with a 500
    rc, out, calls, _files = run_wt_restore()
    drop = call_index(calls, "psql", "ir_attachment")
    assert rc == 0 and drop is not None, (rc, calls, out)
    assert call_index(calls, "pg_restore") < drop < call_index(calls, "odoo", "neutralize"), calls
    query = calls[drop]
    assert "-d wt_x_restoring" in query and "res_field IS NOT NULL AND store_fname IS NOT NULL" in query, query
    assert "STATUS: 7 binary field values kept in files the dump does not carry dropped" in out, out


@case
def the_fresh_staging_database_is_restored_without_clean():
    # --clean on a database created empty the line before only adds a "does not exist" error per
    # object of the dump to pg_restore.log (some 13,000 on a production dump), which bury the real ones
    rc, out, calls, _files = run_wt_restore()
    create = next(i for i, line in enumerate(calls) if "CREATE DATABASE wt_x_restoring" in line)
    restore = call_index(calls, "pg_restore")
    assert rc == 0 and create < restore and "--clean" not in calls[restore].split(), (rc, calls, out)


@case
def a_module_older_on_disk_than_in_the_dump_stops_the_restore_before_neutralize():
    # a shared checkout behind its addons.yaml pin: Odoo would load code older than its data
    versions = {**AHEAD_VERSIONS, "older_on_disk": ("16.0.3.0.0", "16.0.2.0.0"),
                "short_older": ("16.0.2.6.1", "2.2.0")}
    rc, out, calls, files = run_wt_restore(versions=versions)
    assert rc == 1 and call_index(calls, "odoo", "neutralize") is None, (rc, calls, out)
    assert updated_modules(calls) is None and call_index(calls, "psql", "RENAME") is None, calls
    assert "DROP DATABASE IF EXISTS wt_x_restoring" in calls[-1], calls
    assert f"modules older on disk than in {DUMP}" in out, out
    assert "  older_on_disk: 16.0.3.0.0 in the dump, 16.0.2.0.0 on disk (" in out, out
    assert "  short_older: 16.0.2.6.1 in the dump, 16.0.2.2.0 on disk (" in out, out
    assert "pinned_ahead" not in out and "nix run .#update-repos" in out and files == [], out
    assert "ERROR: modules older on disk" in out and "WT_SKIP_PIN_CHECK=1" in out, out


@case
def a_dump_of_another_odoo_version_stops_the_restore_before_neutralize():
    # a project ported to a new version keeps production's dump of the old one for its migration alone
    for extra in ({}, {"WT_SKIP_PIN_CHECK": "1"}):
        rc, out, calls, files = run_wt_restore(versions={"base": ("15.0.1.3", None)}, odoo_files={"base": "odoo/addons"},
                                               extra_env=extra)
        assert rc == 1 and call_index(calls, "odoo", "neutralize") is None, (extra, rc, calls, out)
        assert updated_modules(calls) is None and call_index(calls, "psql", "RENAME") is None, calls
        assert "DROP DATABASE IF EXISTS wt_x_restoring" in calls[-1] and files == [], calls
        assert f"ERROR: {DUMP} is a database of another Odoo version (base 15.0.1.3): sessions restore a dump of" \
               " Odoo 16.0, or start fresh (wt-start.sh <slug> --fresh=<modules>)" in out, out
    rc, out, calls, _files = run_wt_restore(versions={"base": ("16.0.1.3", None)}, odoo_files={"base": "odoo/addons"})
    assert rc == 0 and "another Odoo version" not in out and "WARNING" not in out, (rc, out)


@case
def a_fresh_env_is_never_restored():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, calls = wt_restore_project(root)
        (root / ".worktrees/_env/x/fresh").write_text("")
        run = subprocess.run(cmd, capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=60)
        out = run.stdout + run.stderr
        assert run.returncode == 1 and "env x is fresh (wt-start --fresh)" in out, out
        assert not calls.exists(), calls.read_text()


@case
def wt_skip_pin_check_restores_on_older_code_with_a_warning():
    versions = {**AHEAD_VERSIONS, "older_on_disk": ("16.0.3.0.0", "16.0.2.0.0")}
    rc, out, calls, _files = run_wt_restore(versions=versions, extra_env={"WT_SKIP_PIN_CHECK": "1"})
    assert rc == 0 and call_index(calls, "odoo", "neutralize") is not None, (rc, calls, out)
    assert "WARNING: modules older on disk" in out and "  older_on_disk: 16.0.3.0.0 in the dump" in out, out
    assert updated_modules(calls) == CHANGED + ",pinned_ahead,short_ahead", calls


@case
def with_no_mainline_commit_before_the_dump_every_custom_module_is_updated():
    rc, out, calls, _files = run_wt_restore("odoo_2026-09-01-00-00-00.dump")
    assert (rc, updated_modules(calls)) == (0, EVERY_CUSTOM), (rc, calls, out)


@case
def a_dump_named_otherwise_updates_every_installed_custom_module_and_warns():
    rc, out, calls, _files = run_wt_restore("prod.dump")
    assert (rc, updated_modules(calls)) == (0, EVERY_CUSTOM), (rc, calls, out)
    assert "WARNING: prod.dump is not named" in out, out


@case
def a_git_error_fails_the_restore_before_pg_restore():
    rc, out, calls, _files = run_wt_restore(origin=False)
    assert rc == 1 and "cannot list the custom modules" in out, (rc, out)
    assert call_index(calls, "pg_restore") is None and not any("CREATE DATABASE" in line for line in calls), calls


@case
def the_restore_runs_odoo_from_the_project_profile():
    rc, out, calls, _files = run_wt_restore()
    assert rc == 0 and call_index(calls, "PATH-odoo") is None, (rc, calls, out)
    assert None not in (call_index(calls, "odoo", "neutralize"), call_index(calls, "odoo", "-u")), calls


@case
def the_update_runs_after_neutralize_and_before_the_rename():
    _rc, _out, calls, _files = run_wt_restore()
    order = [call_index(calls, "odoo", "neutralize"), call_index(calls, "odoo", "-u"),
             call_index(calls, "psql", "RENAME")]
    assert None not in order and order == sorted(order), (order, calls)


@case
def the_updates_attachments_follow_the_db_to_its_name():
    for before, after in (((), ["wt_x/ab/ab12"]), (["wt_x/cd/cd34"], ["wt_x/ab/ab12", "wt_x/cd/cd34"])):
        rc, out, _calls, files = run_wt_restore(filestore=before)
        assert (rc, files) == (0, after), (before, rc, files, out)


@case
def nothing_changed_since_the_dump_skips_the_update():
    for dump, installed in (("odoo_2026-10-20-01-00-00.dump", INSTALLED), (DUMP, ("base", "acme_a"))):
        rc, out, calls, _files = run_wt_restore(dump, installed=installed, dirty=dump == DUMP)
        assert (rc, updated_modules(calls)) == (0, None), (dump, rc, calls, out)
        assert call_index(calls, "psql", "RENAME") is not None and "no update" in out, (dump, calls, out)


@case
def the_projects_own_dev_fixups_run_after_the_templates_when_it_has_them():
    for has_own in (True, False):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            cmd, env, calls_file = wt_restore_project(root)
            if has_own:
                (root / "nix/scripts").mkdir(parents=True)
                (root / "nix/scripts/dev-fixup-project.sql").write_text("SELECT 1;\n")
            proc = subprocess.run(cmd, capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL)
            calls = calls_file.read_text().splitlines()
            assert proc.returncode == 0, (has_own, proc.stdout + proc.stderr)
            fixups = [i for i, line in enumerate(calls) if line.startswith("psql") and " -f " in line]
            files = [calls[i].split(" -f ")[1] for i in fixups]
            assert files == [f"{root}/nix/scripts/dev-fixup.sql",
                             *([f"{root}/nix/scripts/dev-fixup-project.sql"] if has_own else [])], (has_own, calls)
            assert all("-d wt_x_restoring" in calls[i] for i in fixups), calls
            assert fixups[-1] < call_index(calls, "psql", "RENAME"), calls


@case
def a_failed_update_drops_the_copy_and_fails_the_restore():
    rc, out, calls, files = run_wt_restore(update_rc=1)
    update = call_index(calls, "odoo", "-u")
    assert rc == 1 and update is not None and call_index(calls, "psql", "RENAME") is None, (rc, calls, out)
    assert any("DROP DATABASE IF EXISTS wt_x_restoring" in line for line in calls[update:]), calls
    assert files == [], files
    assert "ERROR" in out and CHANGED in out, out


@case
def a_step_failing_after_neutralize_drops_the_copy():
    # update.log as a directory: `: >` fails, and set -e exits outside any `|| abort`
    rc, out, calls, _files = run_wt_restore(update_log_dir=True)
    neutralize = call_index(calls, "odoo", "neutralize")
    assert rc != 0 and neutralize is not None and call_index(calls, "psql", "RENAME") is None, (rc, calls, out)
    assert any("DROP DATABASE IF EXISTS wt_x_restoring" in line for line in calls[neutralize:]), calls
    assert "stopped" in out and "dropped" in out, out


@case
def a_reused_db_is_not_updated():
    rc, out, calls, _files = run_wt_restore(exists="1")
    assert rc == 0 and "db-reused" in out and call_index(calls, "odoo") is None, (rc, calls, out)


@case
def a_db_neutralized_by_odoo_16_or_20_is_reused_on_a_rerun():
    for value in ("true", "True"):
        rc, out, calls, _files = run_wt_restore(exists="1", neutralized=value)
        assert rc == 0 and "db-reused (wt_x)" in out, (value, rc, out)
        assert call_index(calls, "pg_restore") is None and not any("DROP DATABASE" in line for line in calls), (
            value, calls)
    # anything else, a failed query of the flag included, is an unfinished restore, made again
    for value in ("", "False", None):
        rc, out, calls, _files = run_wt_restore(exists="1", neutralized=value)
        assert rc == 0 and "db-incomplete (wt_x)" in out and call_index(calls, "pg_restore") is not None, (
            value, rc, out)


@case
def a_module_the_update_installs_gets_its_neutralization_before_the_rename():
    # `odoo neutralize` ran before the update, so a dependency the update installed missed it
    rc, out, calls, _files = run_wt_restore(installed_after=(*INSTALLED, "acme_dep"))
    shell = call_index(calls, "odoo", "shell")
    assert rc == 0 and shell is not None, (rc, calls, out)
    assert "-d wt_x_restoring" in calls[shell] and {"--no-http", "--stop-after-init"} <= set(calls[shell].split()), calls
    asked = [line for line in calls if line.startswith("neutralization-queries ")]
    assert asked == ["neutralization-queries acme_dep"], calls
    order = [call_index(calls, "odoo", "-u"), shell, call_index(calls, "neutralization-queries"),
             call_index(calls, "execute", "acme_dep/data/neutralize.sql"), call_index(calls, "commit"),
             call_index(calls, "psql", "-f"), call_index(calls, "psql", "RENAME")]
    assert None not in order and order == sorted(order), (order, calls)


@case
def nothing_new_installed_runs_no_neutralization_shell():
    for options in ({}, {"dump": "odoo_2026-10-20-01-00-00.dump"}):
        rc, out, calls, _files = run_wt_restore(**options)
        assert rc == 0 and call_index(calls, "odoo", "shell") is None, (options, calls, out)


@case
def a_failed_neutralization_of_new_modules_drops_the_copy():
    rc, out, calls, files = run_wt_restore(installed_after=(*INSTALLED, "acme_dep"), shell_rc=1)
    shell = call_index(calls, "odoo", "shell")
    assert rc == 1 and shell is not None and call_index(calls, "psql", "RENAME") is None, (rc, calls, out)
    assert any("DROP DATABASE IF EXISTS wt_x_restoring" in line for line in calls[shell:]), calls
    assert files == [] and "neutralizing acme_dep failed" in out, (files, out)


@case
def a_neutralization_that_needs_the_update_runs_module_by_module_and_again_after_it():
    # acme_b's neutralize.sql names a table its update creates: odoo neutralize fails as a whole
    rc, out, calls, _files = run_wt_restore(neutralize_rc=1, neutralize_files=("acme_a", "acme_b"),
                                            failing_before_update=("acme_b",))
    assert rc == 0, (rc, calls, out)
    each = [line for line in calls if line.startswith("psql") and "/data/neutralize.sql" in line]
    # each file in a transaction of its own; acme_b's again statement by statement, what fits it held
    assert [line.split("/")[-3] for line in each] == ["acme_a", "acme_b", "acme_b"], calls
    assert all("ON_ERROR_STOP=1" in line and "--single-transaction" in line for line in each[:2]), each
    assert "ON_ERROR_STOP=0" in each[2] and "--single-transaction" not in each[2], each
    assert "neutralization of acme_b failed on the dump's schema" in out and "neutralize.log" in out, out
    asked = [line for line in calls if line.startswith("neutralization-queries ")]
    assert asked == ["neutralization-queries acme_b"], calls
    order = [call_index(calls, "odoo", "neutralize"), calls.index(each[-1]), call_index(calls, "odoo", "-u"),
             call_index(calls, "neutralization-queries"), call_index(calls, "psql", "RENAME")]
    assert None not in order and order == sorted(order), (order, calls)


@case
def a_neutralization_that_fails_after_the_update_too_drops_the_copy():
    rc, out, calls, files = run_wt_restore(neutralize_rc=1, neutralize_files=("acme_b",), failing_before_update=("acme_b",),
                                           shell_rc=1)
    assert rc == 1 and call_index(calls, "psql", "RENAME") is None and files == [], (rc, calls, out)
    assert "neutralizing acme_b failed on the updated copy too" in out, out


@case
def a_module_s_neutralize_sql_comes_from_the_folder_odoo_loads_it_from():
    # base from Odoo's package; acme_a has a manifest in the farm and no file, so a copy of it in
    # Odoo's addons folder is not its file; acme_c only in Odoo's addons folder
    rc, out, calls, _files = run_wt_restore(neutralize_rc=1, neutralize_files=("acme_a:nofile",),
                                            odoo_files={"base": "odoo/addons", "acme_a": "addons", "acme_c": "addons"})
    run = [line.split()[-1] for line in calls if line.startswith("psql") and "/data/neutralize.sql" in line]
    assert rc == 0 and [path.split("/src/odoo/")[-1] for path in run] == [
        "odoo/addons/base/data/neutralize.sql", "addons/acme_c/data/neutralize.sql"], (rc, run, out)


@case
def the_neutralize_log_keeps_the_errors_and_a_module_gone_after_the_update_runs_none():
    logs = {}
    # acme_b fails on the dump's schema and the update removes it: nothing runs for it after
    rc, out, calls, _files = run_wt_restore(neutralize_rc=1, neutralize_files=("acme_a", "acme_b"), failing_before_update=("acme_b",),
                                            installed_after=tuple(m for m in INSTALLED if m != "acme_b"), logs=logs)
    assert rc == 0 and call_index(calls, "neutralization-queries") is None, (rc, calls, out)
    assert "relation of acme_b does not exist" in logs["neutralize.log"], logs


@case
def with_no_update_the_retry_fails_on_the_same_schema_and_names_a_fresh_update_log():
    logs = {}
    rc, out, calls, _files = run_wt_restore(dump="odoo_2026-10-20-01-00-00.dump", dirty=False, neutralize_rc=1, neutralize_files=("acme_b",),
                                            failing_before_update=("acme_b",), shell_rc=1, update_log_text="an older restore\n",
                                            logs=logs)
    assert rc == 1 and call_index(calls, "odoo", "-u") is None, (rc, calls, out)
    assert "acme_b failed on the updated copy too" in out and "an older restore" not in (logs["update.log"] or ""), (out, logs)


@case
def odoo_s_package_wins_over_the_farm_and_a_flag_that_is_not_true_stops_the_restore():
    rc, out, calls, _files = run_wt_restore(neutralize_rc=1, neutralize_files=("base",), odoo_files={"base": "odoo/addons"})
    run = [line.split()[-1] for line in calls if line.startswith("psql") and "/data/neutralize.sql" in line]
    assert rc == 0 and len(run) == 1 and "src/odoo/odoo/addons/base" in run[0], (rc, run, out)
    rc, out, _calls, _files = run_wt_restore(neutralize_rc=1, neutralized="false")
    assert rc == 1 and "database.is_neutralized is not set" in out, (rc, out)


@case
def each_restore_starts_a_fresh_neutralize_log_and_an_openerp_manifest_counts():
    for rc_neutralize in (0, 1):
        logs = {}
        rc, out, calls, _files = run_wt_restore(neutralize_rc=rc_neutralize, neutralize_log_text="an older restore\n",
                                                openerp_files=("acme_e",), odoo_files={"acme_e": "addons"}, logs=logs)
        assert rc == 0 and "an older restore" not in (logs["neutralize.log"] or ""), (rc_neutralize, logs, out)
    run = [line.split()[-1] for line in calls if line.startswith("psql") and "/data/neutralize.sql" in line]
    assert [path.split("/16.0/")[-1] for path in run if "acme_e" in path] == ["acme_e/data/neutralize.sql"], run


@case
def a_module_list_the_pass_cannot_read_stops_the_restore():
    rc, out, calls, files = run_wt_restore(neutralize_rc=1, module_list_fails=True)
    assert rc == 1 and call_index(calls, "odoo", "-u") is None and files == [], (rc, calls, out)
    assert "cannot read the installed modules" in out, out


@case
def a_failed_odoo_neutralize_that_neutralizes_nothing_stops_the_restore():
    # base's file sets database.is_neutralized: no flag after the pass means nothing was neutralized
    rc, out, calls, files = run_wt_restore(neutralize_rc=1, neutralized="")
    assert rc == 1 and call_index(calls, "odoo", "-u") is None and files == [], (rc, calls, out)
    assert "database.is_neutralized is not set" in out, out


@case
def the_restore_waits_for_a_test_run_before_replacing_the_db():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, calls = wt_restore_project(root, exists="1", neutralized="")
        held, release = root / "held", root / "release"
        procs = [hold_lock(root / ".worktrees/_env/x/test.lock", env, root / "holder.out", held, release)]
        try:
            wait_for(held.exists, "the test run")
            procs.append(start_bg(cmd, env, root / "out"))
            wait_for(lambda: "waiting" in (root / "out").read_text(), "the restore's waiting line")
            text = calls.read_text()
            assert "IF EXISTS wt_x " not in text and "RENAME" not in text and "dev-fixup" in text, text
            assert (root / FILESTORE / "wt_x_restoring/ab/ab12").exists(), "the filestore moved before the wait"
        finally:
            release.touch()
            finish_bg(procs)
        out = (root / "out").read_text()
        assert procs[1].returncode == 0 and "db-ready" in out, out
        assert f"(pid {procs[0].pid}: flock " in out and "then replacing wt_x" in out, out
        assert call_index(calls.read_text().splitlines(), "psql", "RENAME") is not None


@case
def a_restore_whose_env_is_stopped_during_its_wait_drops_the_copy_and_says_why():
    # the env dir removed as wt-stop leaves it, and only its lock file (the staging filestore stays to be dropped)
    for then in ("rm -rf {env}", "rm {env}/test.lock"):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            env_dir = root / ".worktrees/_env/x"
            cmd, env, calls = wt_restore_project(root, exists="1", neutralized="")
            held, release = root / "held", root / "release"
            procs = [hold_lock(env_dir / "test.lock", env, root / "holder.out", held, release,
                               then.format(env=shlex.quote(str(env_dir))))]
            try:
                wait_for(held.exists, "the test run")
                procs.append(start_bg(cmd, env, root / "out"))
                wait_for(lambda: "waiting" in (root / "out").read_text(), "the restore's waiting line")
            finally:
                release.touch()
                finish_bg(procs)
            out, log = (root / "out").read_text(), calls.read_text().splitlines()
            assert procs[1].returncode == 1 and "env x was stopped while the restore waited" in out, (then, out)
            fixup = call_index(log, "psql", "-f")
            assert fixup is not None and any("IF EXISTS wt_x_restoring" in line for line in log[fixup:]), (then, log)
            assert not any("IF EXISTS wt_x " in line or "RENAME" in line for line in log), (then, log)
            assert not (root / FILESTORE / "wt_x_restoring").exists(), then


@case
def a_restore_that_cannot_take_the_env_lock_drops_the_copy_and_says_why():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, calls = wt_restore_project(root, exists="1", neutralized="")
        (root / ".worktrees/_env/x/test.lock").mkdir()
        run = start_bg(cmd, env, root / "out")
        finish_bg([run], timeout=20)
        out, log = (root / "out").read_text(), calls.read_text().splitlines()
        assert run.returncode == 1 and "cannot take" in out and "to replace wt_x" in out, out
        assert "was stopped" not in out, out
        fixup = call_index(log, "psql", "-f")
        assert fixup is not None and any("IF EXISTS wt_x_restoring" in line for line in log[fixup:]), log
        assert not any("IF EXISTS wt_x " in line or "RENAME" in line for line in log), log
        assert not (root / FILESTORE / "wt_x_restoring").exists(), out


@case
def a_reused_db_takes_no_test_lock():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, _calls = wt_restore_project(root, exists="1")
        held, release = root / "held", root / "release"
        procs = [hold_lock(root / ".worktrees/_env/x/test.lock", env, root / "holder.out", held, release)]
        try:
            wait_for(held.exists, "the test run")
            run = start_bg(cmd, env, root / "out")
            finish_bg([run], timeout=10)
        finally:
            release.touch()
            finish_bg(procs)
        out = (root / "out").read_text()
        assert run.returncode == 0 and "db-reused" in out and "waiting" not in out, out


@case
def the_restore_takes_the_dump_and_db_wt_start_recorded():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, calls = wt_restore_project(root)
        recorded = root / "elsewhere/odoo_2026-10-12-18-30-06.dump"
        recorded.parent.mkdir()
        recorded.write_bytes(b"")
        (root / ".worktrees/_env/x/dump").write_text(f"{recorded}\n")
        (root / ".worktrees/_env/x/db").write_text("wt_x_101226\n")
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL)
        out, lines = proc.stdout + proc.stderr, calls.read_text().splitlines()
        assert proc.returncode == 0 and "db-ready (wt_x_101226)" in out, out
        restores = [line.split() for line in lines if line.startswith("pg_restore ")]
        assert restores and restores[0][-1] == str(recorded), restores
        assert call_index(lines, "psql", "wt_x_101226_restoring", "RENAME", "wt_x_101226;") is not None, lines


@case
def wt_stop_drops_the_db_the_env_recorded():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, events = stop_project(root)
        (root / ".worktrees/_env/x/db").write_text("wt_x_102026\n")
        run = start_bg(cmd, env, root / "out")
        finish_bg([run], timeout=20)
        text = events.read_text()
        assert run.returncode == 0 and "DROP DATABASE IF EXISTS wt_x_102026_restoring" in text, text
        assert "wt_x_restoring" not in text, text


INIT_SRC = SRC.with_name("wt-init.sh.jinja")


def wt_init_project(root, exists=False, installed=("base", "purchase", "account"), country_id="7",
                    account="0", journals="0", base_rc=0, install_rc=0, active=False, vanilla=True,
                    fresh=False, manifests=None, track=False, major="16"):
    """Lay out a project at `root` with the rendered wt-init.sh for a vanilla env `x` (DB wt_x).

    psql, systemctl and the profile's odoo are stubs logging their argv, in call order, to one
    file. psql finds wt_x when `exists`, or once an `odoo -i base` made it (a drop removes it); it
    answers the country query with `country_id`, the installed-module list with `installed`, the
    accounting check with `account` and the journal count with `journals`. odoo on `-i base` makes
    the DB, files an attachment in its filestore and exits `base_rc`; on another `-i` it exits
    `install_rc`. systemctl is-active says active when `active`. Without `vanilla` the env has no
    marker; with `fresh` its marker is a fresh env's. `manifests` maps a module to (its folder: farm,
    odoo/addons or addons; its manifest dict). With `track` the installed modules are a file that
    starts with `installed` and that each successful odoo -i adds its modules to. The scripts are
    those of Odoo `major`. Returns the command of a run without options, its environment and the calls file."""
    scripts, bin_dir, odoo_bin, calls = root / "scripts", root / "bin", root / ".nix-profile/bin", root / "calls"
    env_dir = root / ".worktrees/_env/x"
    for d in (scripts, bin_dir, odoo_bin, env_dir):
        d.mkdir(parents=True)
    (env_dir / "odoo.conf").write_text("[options]\n")
    (env_dir / "db").write_text("wt_x\n")
    if fresh:
        (env_dir / "fresh").write_text("")
    elif vanilla:
        (env_dir / "vanilla").write_text("")
    for src in (INIT_SRC, COMMON_SRC):
        (scripts / src.name.removesuffix(".jinja")).write_text(
            render_script(src, odoo_version=f"{major}.0", odoo_major=major))
    folders = {"farm": env_dir / f"data/addons/{major}.0", "odoo/addons": root / "src/odoo/odoo/addons",
               "addons": root / "src/odoo/addons"}
    for module, (folder, manifest) in (manifests or {}).items():
        (folders[folder] / module).mkdir(parents=True)
        (folders[folder] / module / "__manifest__.py").write_text(repr(manifest) + "\n")
    made, attachment = root / "made", root / FILESTORE / "wt_x/ab/ab12"
    installed_file = root / "installed"
    installed_file.write_text("".join(f"{name}\n" for name in installed))
    if exists:
        made.touch()
    stubs = {
        bin_dir / "psql": 'case "$*" in\n'
                          f'  *"DROP DATABASE"*) rm -f {made} ;;\n'
                          f'  *pg_database*) [ ! -e {made} ] || echo 1 ;;\n'
                          f'  *res_country*) printf "%s" {shlex.quote(country_id)} ;;\n'
                          f'  *"name = \'account\'"*) echo {account} ;;\n'
                          f'  *account_journal*) echo {journals} ;;\n'
                          + (f'  *ir_module_module*) cat {installed_file} ;;\n' if track else
                             f'  *ir_module_module*) printf "%s\\n" {shlex.join(installed)} ;;\n') +
                          'esac\n',
        bin_dir / "systemctl": f'case "$*" in *is-active*) exit {0 if active else 3} ;; esac\n',
        odoo_bin / "odoo": 'case " $* " in\n'
                           f'  *" -i base "*) touch {made}; mkdir -p {attachment.parent}; echo new > {attachment}\n'
                           f'    exit {base_rc} ;;\n'
                           '  *" -i "*) ' + (f'[ {install_rc} != 0 ] || {{ while [ "$1" != -i ]; do shift; done; '
                                             f'tr , "\\n" <<< "$2" >> {installed_file}; }}; ' if track else '') +
                           f'exit {install_rc} ;;\n'
                           'esac\n',
    }
    for path, body in stubs.items():
        path.write_text(f'#!/usr/bin/env bash\necho "{path.name} $*" >> "{calls}"\n{body}')
        path.chmod(0o755)
    env = {**os.environ, "HOME": str(root), "WT_TEST_PROJECT_DIR": str(root), "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    return ["bash", str(scripts / "wt-init.sh"), "x"], env, calls


def run_wt_init(args=(), **project):
    """Run wt_init_project's wt-init.sh with `args`; returns the exit code, stdout+stderr, the calls
    and the files left in the filestore."""
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, calls = wt_init_project(root, **project)
        proc = subprocess.run([*cmd, *args], capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL,
                              timeout=60)
        files = sorted(str(p.relative_to(root / FILESTORE)) for p in (root / FILESTORE).rglob("*") if p.is_file())
        return (proc.returncode, proc.stdout + proc.stderr, calls.read_text().splitlines() if calls.exists() else [],
                files)


@case
def a_new_vanilla_db_gets_base_then_the_country_then_the_modules_then_neutralize():
    rc, out, calls, files = run_wt_init(("--modules=purchase,account", "--country=ph"))
    assert rc == 0 and "STATUS: db-ready (wt_x, vanilla)" in out and "WARNING" not in out, out
    order = [call_index(calls, "systemctl", "stop", "odoo-wt@x.service"),
             call_index(calls, "odoo", "-i", "base", "--without-demo=all", "--stop-after-init"),
             call_index(calls, "psql", "res_country", "'PH'"),
             call_index(calls, "psql", "UPDATE", "res_partner"),
             call_index(calls, "odoo", "-i", "purchase,account", "--without-demo=all"),
             call_index(calls, "odoo", "neutralize")]
    assert None not in order and order == sorted(order), (order, calls)
    assert "SET country_id = 7 " in calls[order[3]] and files == ["wt_x/ab/ab12"], (calls, files)


@case
def odoo_19_and_20_take_the_bare_without_demo_flag():
    env = jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True)
    for major, flag in (("16", "--without-demo=all"), ("17", "--without-demo=all"), ("18", "--without-demo=all"),
                        ("19", "--without-demo"), ("20", "--without-demo")):
        text = env.from_string(INIT_SRC.read_text()).render(**{
            **BASE, "odoo_version": f"{major}.0", "odoo_major": major, "project_dir_var": "P", "project_name": "p",
            "custom_repo_name": "acme-addons", "nix_profile_rel": ".nix-profile", "dev_nix_profile_rel": ".nix-profile"})
        assert re.findall(r"^NO_DEMO=.*$", text, re.M) == [f"NO_DEMO=({flag})"], (major, text)


@case
def a_module_that_does_not_install_drops_the_new_db_and_its_filestore():
    rc, out, calls, files = run_wt_init(("--modules=purchase,acount",), installed=("base", "purchase"))
    assert rc == 1 and "not installed: acount" in out and "wt_x and its filestore dropped" in out, out
    assert any("DROP DATABASE IF EXISTS wt_x" in line for line in calls) and files == [], (calls, files)
    assert call_index(calls, "odoo", "neutralize") is None, calls


@case
def an_unknown_country_stops_before_any_module_installs():
    rc, out, calls, files = run_wt_init(("--modules=account", "--country=zz"), country_id="")
    assert rc == 1 and "no country has the code ZZ" in out and files == [], (out, files)
    assert call_index(calls, "odoo", "-i", "account") is None and call_index(calls, "psql", "UPDATE") is None, calls
    assert any("DROP DATABASE IF EXISTS wt_x" in line for line in calls), calls


@case
def a_failed_base_init_drops_what_it_made():
    rc, out, calls, files = run_wt_init(("--modules=account",), base_rc=1)
    assert rc == 1 and "creating wt_x failed" in out and files == [], (out, files)
    assert call_index(calls, "odoo", "-i", "account") is None, calls


@case
def on_an_existing_db_only_the_modules_install_and_a_failure_keeps_it_served():
    rc, out, calls, _files = run_wt_init(("--modules=stock",), exists=True, installed=("base", "stock"))
    assert rc == 0 and call_index(calls, "odoo", "-i", "stock") is not None, (out, calls)
    assert call_index(calls, "odoo", "-i", "base") is None and call_index(calls, "odoo", "neutralize") is None, calls
    rc, out, calls, _files = run_wt_init(("--modules=stock", "--country=PH"), exists=True, installed=("base",),
                                         active=True)
    assert rc == 1 and "not installed: stock" in out and "--country applies when wt_x is made" in out, out
    assert not any("DROP DATABASE" in line for line in calls), calls
    stop, start = call_index(calls, "systemctl", "stop"), call_index(calls, "systemctl", "start", "odoo-wt@x.service")
    assert None not in (stop, start) and stop < start and "started again" in out, (calls, out)
    rc, out, calls, _files = run_wt_init(("--modules=stock",), exists=True, installed=("base",))
    assert rc == 1 and call_index(calls, "systemctl", "start") is None, calls


@case
def accounting_without_a_chart_is_warned_about():
    rc, out, _calls, _files = run_wt_init(("--modules=account",), account="1", journals="0")
    assert rc == 0 and "WARNING: wt_x has accounting and no chart of accounts" in out and "--country=<code>" in out, out
    rc, out, _calls, _files = run_wt_init(("--modules=account", "--country=PH"), account="1", journals="7")
    assert rc == 0 and "WARNING" not in out, out


@case
def the_init_refuses_an_env_that_is_not_vanilla_and_bad_options():
    rc, out, calls, _files = run_wt_init(("--modules=account",), vanilla=False)
    assert rc == 1 and "is no vanilla env" in out and calls == [], (out, calls)
    for args, said in ((("--modules=a b",), "no spaces"), (("--country=PHL",), "two-letter ISO code"),
                       (("--force",), "unknown option")):
        rc, out, calls, _files = run_wt_init(args)
        assert rc == 2 and said in out and calls == [], (args, out, calls)


FRESH_MANIFESTS = {"acme_a": ("farm", {"depends": ["sale_management", "acme_b"]}),
                   "acme_b": ("farm", {"depends": ["stock", "base"]})}


@case
def a_new_fresh_db_gets_demo_data_then_the_dependencies_then_the_modules_then_neutralize():
    # the dependencies first, as the addons repo's CI makes its test database: auto_install modules
    # come with the modules named, not with their dependencies (no --skip-auto-install in Odoo 16)
    for major, demo, skip in (("16", None, False), ("17", None, True), ("18", None, True),
                              ("19", "--with-demo", True), ("20", "--with-demo", True)):
        rc, out, calls, files = run_wt_init(("--modules=acme_a,acme_b", "--country=ph"), fresh=True,
                                            manifests=FRESH_MANIFESTS, track=True, installed=("base",),
                                            major=major)
        assert rc == 0 and "STATUS: db-ready (wt_x, fresh)" in out and "WARNING" not in out, (major, out)
        order = [call_index(calls, "systemctl", "stop", "odoo-wt@x.service"),
                 call_index(calls, "odoo", "-i", "base", "--stop-after-init"),
                 call_index(calls, "psql", "res_country", "'PH'"),
                 call_index(calls, "odoo", "-i", "sale_management,stock"),
                 call_index(calls, "odoo", "-i", "acme_a,acme_b"),
                 call_index(calls, "odoo", "neutralize")]
        assert None not in order and order == sorted(order), (major, order, calls)
        installs = [calls[i].split() for i in order[1:2] + order[3:5]]
        assert all(("--with-demo" in words) == bool(demo) and not any(w.startswith("--without-demo") for w in words)
                   for words in installs), (major, installs)
        assert ("--skip-auto-install" in installs[1]) == skip and "--skip-auto-install" not in installs[2], \
            (major, installs)
        assert files == ["wt_x/ab/ab12"], files


@case
def a_fresh_module_off_the_addons_path_or_not_installable_stops_before_anything_is_made():
    manifests = {**FRESH_MANIFESTS, "acme_old": ("farm", {"installable": False}),
                 "l10n_ph": ("addons", {"depends": ["account"]})}
    for modules, said in (("acme_a,acme_zz,acme_b", "addons path (the addons worktree, the repos addons.yaml links,"
                                                    " Odoo's addons): acme_zz - check the names"),
                          ("acme_old", "not installable (their manifest says so): acme_old")):
        rc, out, calls, files = run_wt_init((f"--modules={modules}",), fresh=True, manifests=manifests)
        assert rc == 1 and said in out and calls == [] and files == [], (modules, out, calls)
    # a module of Odoo's own addons is on the path too
    rc, out, calls, _files = run_wt_init(("--modules=l10n_ph",), fresh=True, manifests=manifests, track=True,
                                         installed=("base",))
    assert rc == 0 and call_index(calls, "odoo", "-i", "account") is not None, (out, calls)
    assert call_index(calls, "odoo", "-i", "l10n_ph") is not None, calls


@case
def on_an_existing_fresh_db_only_what_is_not_installed_installs():
    # up to 18.0 an -i of an installed module installs it again
    rc, out, calls, _files = run_wt_init(("--modules=acme_a,acme_b",), fresh=True, manifests=FRESH_MANIFESTS,
                                         track=True, exists=True, installed=("base", "stock", "acme_b"))
    dependencies, modules = call_index(calls, "odoo", "-i", "sale_management"), call_index(calls, "odoo", "-i", "acme_a")
    assert rc == 0 and len([line for line in calls if line.startswith("odoo ")]) == 2, (out, calls)
    assert None not in (dependencies, modules) and dependencies < modules, calls
    assert call_index(calls, "odoo", "-i", "base") is None and call_index(calls, "odoo", "neutralize") is None, calls
    rc, out, calls, _files = run_wt_init(("--modules=acme_b",), fresh=True, manifests=FRESH_MANIFESTS, track=True,
                                         exists=True, installed=("base", "stock", "acme_b"))
    assert rc == 0 and "acme_b installed in wt_x already" in out, out
    assert not any(line.startswith("odoo ") for line in calls), calls
    rc, out, calls, _files = run_wt_init(("--modules=acme_a",), fresh=True, manifests=FRESH_MANIFESTS, track=True,
                                         exists=True, installed=("base",), install_rc=1, active=True)
    assert rc == 1 and "the dependencies of acme_a, failed" in out and "started again" in out, out
    assert not any("DROP DATABASE" in line for line in calls), calls


@case
def odoo_19_and_20_ask_for_demo_data_and_older_versions_load_it_unasked():
    env = jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True)
    for major, flag in (("16", "()"), ("17", "()"), ("18", "()"), ("19", "(--with-demo)"), ("20", "(--with-demo)")):
        text = env.from_string(INIT_SRC.read_text()).render(**{
            **BASE, "odoo_version": f"{major}.0", "odoo_major": major, "project_dir_var": "P", "project_name": "p",
            "custom_repo_name": "acme-addons", "nix_profile_rel": ".nix-profile", "dev_nix_profile_rel": ".nix-profile"})
        assert [line.split()[0] for line in re.findall(r"^WITH_DEMO=.*$", text, re.M)] == [f"WITH_DEMO={flag}"], \
            (major, text)


BOOTSTRAP_SRC = SRC.with_name("wt-bootstrap.sh.jinja")


def bootstrap_project(root, with_pre_commit=True, with_config=True):
    """Lay out a project at `root`: the rendered wt-bootstrap.sh and wt-common.sh, the addons repo
    src/acme-addons as a real git repo carrying an entire-style commit-msg hook, systemctl stubbed,
    and (with_pre_commit) a pre-commit stub that logs its calls and writes a hook as pre-commit does.
    PATH holds only the stubs, git and the system dirs, so a pre-commit on the caller's PATH stays out.
    Returns the command, its environment, the addons repo and the events log."""
    scripts, bin_dir, repo = root / "scripts", root / "bin", root / "src/acme-addons"
    for d in (scripts, bin_dir, repo):
        d.mkdir(parents=True)
    for src in (BOOTSTRAP_SRC, COMMON_SRC):
        (scripts / src.name.removesuffix(".jinja")).write_text(render_script(src))
    main_crons = root / ".claude/skills/worktree-env/scripts/wt-crons.sh"
    main_crons.parent.mkdir(parents=True)
    main_crons.write_text("")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / ".git/hooks/commit-msg").write_text("#!/bin/sh\n# entire\n")
    if with_config:
        (repo / ".pre-commit-config.yaml").write_text("repos: []\n")
    events = root / "events"
    (bin_dir / "systemctl").write_text("#!/usr/bin/env bash\n")
    (bin_dir / "git").symlink_to(shutil.which("git"))
    if with_pre_commit:
        (bin_dir / "pre-commit").write_text(
            f'#!/usr/bin/env bash\necho "pre-commit $* (in $PWD)" >> {events}\n'
            'hook="$(git rev-parse --path-format=absolute --git-path hooks)/pre-commit"\n'
            'printf "#!/usr/bin/env bash\\n# File generated by pre-commit: https://pre-commit.com\\n" > "$hook"\n')
    for f in bin_dir.iterdir():
        if not f.is_symlink():
            f.chmod(0o755)
    env = {"HOME": str(root), "WT_TEST_PROJECT_DIR": str(root), "PATH": f"{bin_dir}:/usr/bin:/bin"}
    return ["bash", str(scripts / "wt-bootstrap.sh")], env, repo, events


@case
def bootstrap_installs_the_pre_commit_hook_once_beside_entire_s():
    with tempfile.TemporaryDirectory() as tmp:
        cmd, env, repo, events = bootstrap_project(pathlib.Path(tmp))
        for _ in range(2):
            proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
            assert proc.returncode == 0, proc.stdout + proc.stderr
        assert events.read_text().splitlines() == [f"pre-commit install --hook-type pre-commit (in {repo})"], \
            events.read_text()
        assert "File generated by pre-commit" in (repo / ".git/hooks/pre-commit").read_text()
        assert (repo / ".git/hooks/commit-msg").read_text() == "#!/bin/sh\n# entire\n"


@case
def a_worktree_of_the_addons_repo_runs_the_same_hook():
    with tempfile.TemporaryDirectory() as tmp:
        cmd, env, repo, _ = bootstrap_project(pathlib.Path(tmp))
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
                        "--allow-empty", "--no-verify", "-m", "init"], check=True)
        worktree = pathlib.Path(tmp, ".worktrees/proj-1")
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", "proj-1", str(worktree)], check=True)
        assert subprocess.run(cmd, capture_output=True, text=True, env=env).returncode == 0
        hook = subprocess.run(["git", "-C", str(worktree), "rev-parse", "--path-format=absolute", "--git-path",
                               "hooks/pre-commit"], capture_output=True, text=True, check=True).stdout.strip()
        assert pathlib.Path(hook) == repo / ".git/hooks/pre-commit" and pathlib.Path(hook).exists(), hook


@case
def bootstrap_hooks_the_scripts_repo_with_the_projects_config_and_not_the_project():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, repo, events = bootstrap_project(root)
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        (root / ".pre-commit-config.yaml").write_text("repos: []\n")
        # no scripts repo yet (root/scripts is a plain folder inside the project's repo): left alone
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert events.read_text().splitlines() == [f"pre-commit install --hook-type pre-commit (in {repo})"], \
            events.read_text()
        # update-repos' clone of the scripts repo at root/scripts: hooked once, with ../ config
        subprocess.run(["git", "init", "-q", str(root / "scripts")], check=True)
        for _ in range(2):
            proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
            assert proc.returncode == 0, proc.stdout + proc.stderr
        assert events.read_text().splitlines() == [
            f"pre-commit install --hook-type pre-commit (in {repo})",
            f"pre-commit install --hook-type pre-commit --config ../.pre-commit-config.yaml (in {root / 'scripts'})",
        ], events.read_text()
        assert "File generated by pre-commit" in (root / "scripts/.git/hooks/pre-commit").read_text()
        assert not (root / ".git/hooks/pre-commit").exists()


@case
def without_pre_commit_on_path_or_a_config_the_repo_is_left_alone():
    for kwargs in (dict(with_pre_commit=False), dict(with_config=False)):
        with tempfile.TemporaryDirectory() as tmp:
            cmd, env, repo, events = bootstrap_project(pathlib.Path(tmp), **kwargs)
            proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
            assert proc.returncode == 0, proc.stdout + proc.stderr
            assert not (repo / ".git/hooks/pre-commit").exists() and not events.exists(), kwargs


@case
def the_session_unit_reads_the_projects_odoo_env_if_there():
    # a secret a module reads from its environment (an API key) reaches a session as it reaches
    # odoo.service; the leading '-' starts the unit without the file
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, _repo, _events = bootstrap_project(root)
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        unit = (root / ".config/systemd/user/odoo-wt@.service").read_text().splitlines()
        assert f"EnvironmentFile=-{root}/.odoo.env" in unit, unit


BROWSER_SRC = SRC.with_name("wt-browser.sh.jinja")
DEMO_HELPERS = SRC.with_name("demo-helpers.js")
DEMO_SCENARIO = SRC.with_name("demo-scenario.js")
DEMO_DATA_REF = SRC.with_name("demo-scenario.json")
DEMO_TOOL = SRC.with_name("wt-demo.py")
DEMO_BLUR = SRC.with_name("demo-blur-fields.txt")
BROWSER_URL = "http://wt_x_110526.localhost:2701"

# playwright-cli: logs each call (argv, cwd, the two variables the script exports), answers
# `--json list` from sessions.json, opens a session into it, closes one out of it, and on run-code writes the WebM
# the composed scenario names.
PW_STUB = r'''
import json, os, pathlib, re, sys
root = pathlib.Path(os.environ["WT_STUB_ROOT"])
argv = sys.argv[1:]
with open(root / "pw.calls", "a") as fh:
    fh.write(json.dumps({"argv": argv, "cwd": os.getcwd(), "browsers": os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
                         "no_update": os.environ.get("NO_UPDATE_NOTIFIER")}) + "\n")
sessions = root / "sessions.json"
opened = json.loads(sessions.read_text()) if sessions.exists() else []
session = next((a[3:] for a in argv if a.startswith("-s=")), "default")
command = next((a for a in argv if not a.startswith("-")), "")
if command == "list":
    print(json.dumps({"browsers": [{"name": name, "status": "open"} for name in opened]}))
elif command == "close":
    sessions.write_text(json.dumps([name for name in opened if name != session]))
elif command == "open":
    rc = int(os.environ.get("STUB_OPEN_RC", "0"))
    if rc == 0 or os.environ.get("STUB_OPEN_STARTS"):
        sessions.write_text(json.dumps(opened + [session]))
    sys.exit(rc)
elif command == "run-code":
    text = pathlib.Path(next(a.split("=", 1)[1] for a in argv if a.startswith("--filename="))).read_text()
    (root / "run.js").write_text(text)
    rc = int(os.environ.get("STUB_RUN_RC", "0"))
    if (rc == 0 or os.environ.get("STUB_VIDEO_ON_FAIL")) and not os.environ.get("STUB_NO_VIDEO"):
        for pane in json.loads(re.search(r"\)\(page, (\{.*\})\);", text).group(1))["panes"]:
            pathlib.Path(pane["video"]).write_bytes(b"webm")
    if rc:
        print("Error: DEMO CHECK FAILED: step 1", file=sys.stderr)
    else:
        print(os.environ.get("STUB_STATE", '{"program": null, "results": []}'))
    sys.exit(rc)
elif command == "state-save":
    pathlib.Path(argv[-1]).write_text(json.dumps({"cookies": [{"name": "session_id", "value": session}], "origins": []}))
'''
# ffmpeg: logs its argv and writes its last argument, the output, which starts with the frame
# size it made (1920x1080 when its filters say so) and "sound" when it maps a sound track;
# ffprobe reads those back, or prints a duration.
FFMPEG_STUB = r'''
import json, os, pathlib, sys
root = pathlib.Path(os.environ["WT_STUB_ROOT"])
with open(root / "ffmpeg.calls", "a") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\n")
graph = " ".join(sys.argv)
size = b"1920x1080" if any(w in graph for w in ("hstack", "xstack", "1920:1080")) else b"1280x720"
sound = b"sound" if ("[a]" in sys.argv or "[o]" in sys.argv) else b""
pathlib.Path(sys.argv[-1]).write_bytes((size.ljust(16, b"x") + sound).ljust(524288, b"x"))
'''
FFPROBE_STUB = r'''
import pathlib, sys
if "stream=width,height" in sys.argv:
    print(pathlib.Path(sys.argv[-1]).read_bytes()[:16].decode().rstrip("x"))
elif "stream=index" in sys.argv:
    print("1" if pathlib.Path(sys.argv[-1]).read_bytes()[16:21] == b"sound" else "")
else:
    print("{duration}")
'''
# odoo shell, making the cast: logs its argv, the cast it was given and the program on its stdin,
# then answers each member's login as the program does, or the error STUB_CAST_ERROR names.
ODOO_STUB = r'''
import json, os, pathlib, sys
root = pathlib.Path(os.environ["WT_STUB_ROOT"])
program = sys.stdin.read()
cast = json.loads(os.environ["WT_DEMO_CAST"])
with open(root / "odoo.calls", "a") as fh:
    fh.write(json.dumps({"argv": sys.argv[1:], "cast": cast, "program": program}) + "\n")
print("2026-12-11 INFO odoo: a log line")
if os.environ.get("STUB_CAST_ERROR"):
    print("WT_DEMO_CAST_ERROR " + json.dumps(os.environ["STUB_CAST_ERROR"]))
    sys.exit(1)
print("WT_DEMO_CAST " + json.dumps([{"role": m["role"], "login": m["login"], "password": "pw-" + m["login"],
                                     "uid": 100 + i} for i, m in enumerate(cast)]))
'''


def browser_project(root, cli=True, chrome=True, recorder=True, converter=True, duration="22.7", env_lines=None,
                    nix=None, dev_rel=".nix-profile", place=".nix-profile"):
    """Lay out a project at `root` with the rendered wt-browser.sh and an env `x` (DB wt_x_110526,
    port 2701). playwright-cli, Chrome, Playwright's ffmpeg, ffmpeg and ffprobe are stubs in the
    places the script looks, each left out on demand; `nix` is what a stub `nix profile list`
    prints for the default profile, and without it there is no nix. `dev_rel` is the project's
    dev profile under HOME (dev_nix_profile_rel), `place` the profile the stubs sit in:
    the default one (~/.nix-profile, where the session-browser package goes) or a dev profile
    built before v0.128.0. PATH is a folder of links to the few
    programs the script runs, so nothing installed on this machine stands in for a stub.
    Returns the command of a run and its environment."""
    scripts, tools, profile = root / "scripts", root / "tools", root / place
    env_dir = root / ".worktrees/_env/x"
    for d in (scripts, tools, profile / "bin", profile / "libexec/wt-browser", env_dir):
        d.mkdir(parents=True)
    (env_dir / "odoo.conf").write_text("[options]\n")
    (env_dir / "port").write_text("2701\n")
    (env_dir / "db").write_text("wt_x_110526\n")
    if env_lines:
        (root / ".env").write_text("\n".join(env_lines) + "\n")
    for src in (BROWSER_SRC, STOP_SRC, COMMON_SRC):
        (scripts / src.name.removesuffix(".jinja")).write_text(render_script(src, dev_nix_profile_rel=dev_rel))
    for src in (DEMO_HELPERS, DEMO_SCENARIO, DEMO_DATA_REF, DEMO_TOOL, DEMO_BLUR):
        shutil.copy(src, scripts / src.name)
    for name in ("bash", "env", "cat", "mkdir", "rm", "mv", "find", "head", "stat", "awk", "grep", "dirname",
                 "sed", "tail", "wc", "tr"):
        (tools / name).symlink_to(shutil.which(name))
    stubs = {tools / "python3": f'#!/usr/bin/env bash\nexec {shlex.quote(sys.executable)} "$@"\n'}
    python = f"#!{sys.executable}"
    if cli:
        stubs[profile / "bin/playwright-cli"] = python + PW_STUB
    if chrome:
        stubs[root / "chrome"] = "#!/usr/bin/env bash\n"
    if recorder:
        (profile / "share/ms-playwright/ffmpeg-1013").mkdir(parents=True)
        stubs[profile / "share/ms-playwright/ffmpeg-1013/ffmpeg-linux"] = "#!/usr/bin/env bash\n"
    stubs[root / dev_rel / "bin/odoo"] = python + ODOO_STUB
    if converter:
        stubs[profile / "libexec/wt-browser/ffmpeg"] = python + FFMPEG_STUB
        stubs[profile / "libexec/wt-browser/ffprobe"] = python + FFPROBE_STUB.replace("{duration}", duration)
    if nix is not None:
        stubs[tools / "nix"] = (f'#!/usr/bin/env bash\n[ "$*" = "profile list --json" ] || exit 1\n'
                                f"echo {shlex.quote(nix)}\n")
    for path, text in stubs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(0o755)
    # every take is voiced; these tests record without it unless a test takes the variable out
    env = {"HOME": str(root), "WT_TEST_PROJECT_DIR": str(root), "PATH": str(tools), "WT_STUB_ROOT": str(root),
           "WT_CHROME": str(root / "chrome"), "WT_DEMO_NO_VOICE": "1"}
    return ["bash", str(scripts / "wt-browser.sh")], env


def pw_calls(root):
    path = root / "pw.calls"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def run_browser(args, extra_env=None, cwd=None, **project):
    """Run the rendered wt-browser.sh once in a fresh project. Returns (exit code, stdout,
    stderr, playwright-cli calls without the `list` it asks itself, the project root's files
    read back by the caller through `keep`)."""
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = browser_project(root, **project)
        proc = subprocess.run([*cmd, *args], capture_output=True, text=True, env={**env, **(extra_env or {})},
                              cwd=cwd or tmp)
        calls = [call for call in pw_calls(root) if "list" not in call["argv"]]
        return proc.returncode, proc.stdout, proc.stderr, calls


@case
def a_browser_command_runs_in_the_envs_session_and_browser_dir():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = browser_project(root)
        proc = subprocess.run([*cmd, "x", "--raw", "eval", "document.title"], capture_output=True, text=True, env=env)
        assert proc.returncode == 0, proc.stderr
        (call,) = pw_calls(root)
        browser_dir = root / ".worktrees/_env/x/browser"
        assert call["argv"] == ["-s=x", "--raw", "eval", "document.title"], call
        assert pathlib.Path(call["cwd"]) == browser_dir.resolve(), call
        # the dev profile's registry, where Playwright's own ffmpeg is, and no update check
        assert call["browsers"] == str(root / ".nix-profile/share/ms-playwright") and call["no_update"] == "1", call
        config = json.loads((browser_dir / ".playwright/cli.config.json").read_text())
        assert config["browser"]["launchOptions"] == {"channel": "chrome", "headless": True}, config
        # the env, its labelled hosts, and Google Fonts, which the website editor's stylesheet imports
        assert config["network"]["allowedOrigins"] == [
            BROWSER_URL, "http://wt_x_110526.*.localhost:2701", "http://127.0.0.1:8025",
            "https://fonts.googleapis.com", "https://fonts.gstatic.com",
        ], config


@case
def a_registry_the_environment_names_is_kept_and_without_the_profiles_it_is_playwrights_default():
    code, _out, err, calls = run_browser(["x", "snapshot"], extra_env={"PLAYWRIGHT_BROWSERS_PATH": "/elsewhere"})
    assert code == 0 and calls[0]["browsers"] == "/elsewhere", (code, err, calls)
    code, _out, err, calls = run_browser(["x", "snapshot"], recorder=False)
    assert code == 0 and calls[0]["browsers"].endswith("/.cache/ms-playwright"), (code, err, calls)


@case
def open_starts_headless_chrome_at_the_env_with_its_config():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = browser_project(root)
        proc = subprocess.run([*cmd, "x", "open"], capture_output=True, text=True, env=env)
        assert proc.returncode == 0, proc.stderr
        call = pw_calls(root)[-1]
        config = root / ".worktrees/_env/x/browser/.playwright/cli.config.json"
        assert call["argv"] == ["-s=x", "open", "--browser=chrome", f"--config={config}", f"{BROWSER_URL}/web"], call


@case
def a_label_names_a_second_session_and_mobile_passes_through():
    code, _out, err, calls = run_browser(["x", "--as", "phone", "open", "--mobile"])
    assert code == 0, err
    argv = calls[-1]["argv"]
    assert argv[:2] == ["-s=x-phone", "open"] and argv[-2:] == ["--mobile", f"{BROWSER_URL}/web"], argv


@case
def open_keeps_a_session_that_is_open_and_only_goes_to_a_url_given():
    # playwright-cli's own open restarts the browser, and the login goes with its in-memory profile
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = browser_project(root)
        assert subprocess.run([*cmd, "x", "open"], capture_output=True, env=env).returncode == 0
        again = subprocess.run([*cmd, "x", "open"], capture_output=True, text=True, env=env)
        assert again.returncode == 0 and "session x is open already" in again.stdout, again.stdout + again.stderr
        there = subprocess.run([*cmd, "x", "open", "--mobile", "/web?debug=1"], capture_output=True, text=True, env=env)
        assert there.returncode == 0, there.stderr
        argvs = [call["argv"] for call in pw_calls(root) if "list" not in call["argv"]]
        assert [argv[1] for argv in argvs] == ["open", "goto"], argvs
        assert argvs[1] == ["-s=x", "goto", f"{BROWSER_URL}/web?debug=1"], argvs
        # another label is another session: it is opened
        other = subprocess.run([*cmd, "x", "--as", "buyer", "open"], capture_output=True, text=True, env=env)
        assert other.returncode == 0 and pw_calls(root)[-1]["argv"][:2] == ["-s=x-buyer", "open"], other.stderr


@case
def a_path_is_a_url_on_the_env():
    for command in ("goto", "tab-new", "open"):
        code, _out, err, calls = run_browser(["x", command, "/web#action=12"])
        assert code == 0 and calls[-1]["argv"][-1] == f"{BROWSER_URL}/web#action=12", (command, err, calls)


@case
def the_envs_own_urls_pass_as_given():
    for url in (BROWSER_URL, f"{BROWSER_URL}/web#id=5&model=sale.order", f"{BROWSER_URL}?debug=1",
                "http://wt_x_110526.buyer.localhost:2701/web", "http://wt_x_110526.user-2.localhost:2701"):
        code, _out, err, calls = run_browser(["x", "goto", url])
        assert code == 0 and calls[-1]["argv"] == ["-s=x", "goto", url], (url, err, calls)


OUTSIDE = (
    ["goto", "https://example.com"],
    ["goto", "http://example.com/"],
    ["goto", "example.com"],                                           # no scheme: the CLI would add one
    ["open", "http://wt_x_110526.localhost:2702/web"],                 # another env's port
    ["goto", "http://wt_y_110526.localhost:2701/web"],                 # another DB
    ["goto", "https://wt_x_110526.localhost:2701/web"],                # not the env's scheme
    ["goto", "http://wt_x_110526.localhost:2701@example.com/"],        # userinfo
    ["goto", "http://wt_x_110526.localhost:2701\\@example.com/"],      # a backslash is a slash to a browser
    ["goto", "http://wt_x_110526.localhost:2701.example.com/"],
    ["goto", "http://wt_x_110526.a.b.localhost:2701/"],                # one label, not two
    ["goto", "http://wt_x_110526.a@b.localhost:2701/"],
    ["goto", "http://localhost:2701/web"],                             # the DB selector's host
    ["goto", "file:///etc/passwd"],
    ["tab-new", "https://example.com"],
    ["tab-new", "--isolated-context=b", "http://example.com"],
    ["route", "https://api.example.com/**", "--body=x"],               # a URL of any command
    ["screenshot", "--filename=http://example.com/x.png"],             # and an option's value
    ["--raw", "goto", "HTTP://EXAMPLE.COM"],
)


@case
def a_url_outside_the_env_is_refused_before_playwright_cli_runs():
    for args in OUTSIDE:
        code, out, err, calls = run_browser(["x", *args])
        assert code == 2 and "outside this session env" in err and not calls, (args, code, out, err, calls)
        assert "built-in browser" in err, err


@case
def a_shared_test_servers_host_suffix_is_the_envs_host():
    lines = ["WT_HOST_SUFFIX=box1.lan"]
    code, _out, err, calls = run_browser(["x", "open"], env_lines=lines)
    assert code == 0 and calls[-1]["argv"][-1] == "http://wt_x_110526.box1.lan:2701/web", (err, calls)
    code, _out, err, calls = run_browser(["x", "goto", "http://wt_x_110526.buyer.box1.lan:2701/web"], env_lines=lines)
    assert code == 0, err
    code, _out, err, calls = run_browser(["x", "goto", f"{BROWSER_URL}/web"], env_lines=lines)
    assert code == 2 and not calls, (code, err, calls)


@case
def commands_and_options_that_leave_the_envs_browser_are_refused():
    for args, word in ((["attach", "--cdp=chrome"], "attach"), (["install-browser"], "downloaded"),
                       (["kill-all"], "every env"), (["-s=other", "snapshot"], "--as <label>"),
                       (["--session", "other", "snapshot"], "--as <label>"), (["snapshot", "-s", "other"], "--as <label>"),
                       (["-sother", "snapshot"], "--as <label>"),
                       (["open", "--headed"], "headless"), (["open", "--browser=firefox"], "headless"),
                       (["open", "--config=mine.json"], "headless")):
        code, _out, err, calls = run_browser(["x", *args])
        assert code == 2 and word in err and not calls, (args, code, err, calls)


@case
def a_missing_slug_command_or_label_is_a_usage_error():
    for args in ([], ["x"], ["--as", "phone", "open"], ["x", "--as"], ["x", "--as", "phone"], ["x", "--raw"],
                 ["x", "--as", "Phone", "open"], ["x", "--as", "a.b", "open"], ["x", "--as", "-a", "open"]):
        code, out, err, calls = run_browser(args)
        assert code == 2 and "usage: wt-browser.sh" in err and not calls, (args, code, out, err)


@case
def an_env_that_is_not_up_is_named_with_its_start():
    code, _out, err, calls = run_browser(["nope", "open"])
    assert code == 1 and "wt-start.sh nope" in err and not calls, (code, err)


@case
def without_playwright_cli_or_chrome_the_script_exits_5_and_names_the_fallback():
    for project, word in ((dict(cli=False), "playwright-cli is not installed"), (dict(chrome=False), "Google Chrome is not installed")):
        for args in (["x", "open"], ["x", "snapshot"], ["x", "record", "s.js", "PROJ-1"]):
            code, _out, err, calls = run_browser(args, **project)
            assert code == 5 and word in err and not calls, (project, args, code, err)
            assert "UI validation goes to the built-in browser, a demo is skipped" in err, err


@case
def a_missing_tool_names_the_upgrade_of_an_installed_session_browser_and_the_add_without_one():
    add = "nix profile add github:okolovmark/nixodoo-copier-template#session-browser"
    for nix, command in ((None, add),
                         ('{"elements":{"dev-server":{}}}', add),
                         ('{"elements":{"session-browser":{}}}', "nix profile upgrade --refresh session-browser")):
        code, _out, err, _calls = run_browser(["x", "open"], cli=False, nix=nix)
        assert code == 5 and f"comes with the session browser ({command})" in err, (nix, code, err)


@case
def a_project_with_its_own_profile_drives_the_session_browser_of_the_default_one():
    # the dev profile is the project's own; the browser sits in ~/.nix-profile
    code, _out, err, calls = run_browser(["x", "snapshot"], dev_rel=".local/state/nix/profiles/p")
    assert code == 0 and len(calls) == 1, (code, err, calls)
    assert calls[0]["browsers"].endswith("/.nix-profile/share/ms-playwright"), calls


@case
def a_dev_profile_built_before_the_package_still_serves_until_upgraded():
    rel = ".local/state/nix/profiles/p"
    code, _out, err, calls = run_browser(["x", "snapshot"], dev_rel=rel, place=rel)
    assert code == 0 and len(calls) == 1, (code, err, calls)
    assert calls[0]["browsers"].endswith(f"/{rel}/share/ms-playwright"), calls


@case
def a_browser_that_did_not_start_exits_5_and_a_page_that_did_not_load_keeps_the_clis_code():
    code, _out, err, calls = run_browser(["x", "open"], extra_env={"STUB_OPEN_RC": "1"})
    assert code == 5 and "the browser did not start" in err and len(calls) == 1, (code, err, calls)
    # the browser is up, the env's Odoo did not answer: the tool is fine
    code, _out, err, _calls = run_browser(["x", "open"], extra_env={"STUB_OPEN_RC": "1", "STUB_OPEN_STARTS": "1"})
    assert code == 1 and "cannot run here" not in err, (code, err)


@case
def a_command_keeps_playwright_clis_exit_code():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = browser_project(root)
        (root / ".nix-profile/bin/playwright-cli").write_text("#!/usr/bin/env bash\nexit 7\n")
        assert subprocess.run([*cmd, "x", "click", "e15"], capture_output=True, env=env).returncode == 7


DEMO_DATA = {
    "title": "Orders at a glance", "why": "A buyer sees where each order stands",
    "cast": [{"role": "Buyer", "name": "Dana Reyes", "groups": ["purchase.group_purchase_user"]}],
    "steps": [{"title": "Open the orders", "expected": "The list shows", "role": "Buyer", "cases": [1]}],
    "cases": [{"id": 1, "name": "The list opens", "state": "passed", "kind": "manual", "reference": ""},
              {"id": 2, "name": "Totals per currency", "state": "passed", "kind": "automated", "reference": "/m:T.test_x"}],
}


def record(root, env, cmd, *args, scenario="async (page, demo) => {\n  await demo.start();\n};\n", data=DEMO_DATA, **run):
    (root / "s.js").write_text(scenario)
    if data is not None:
        (root / "s.json").write_text(json.dumps(data))
    return subprocess.run([*cmd, *args], capture_output=True, text=True, env=env, cwd=root, **run)


def program_of(data):
    """The program record keeps for a part, as wt-demo.py lays it out of the demo's data."""
    import runpy
    return runpy.run_path(str(DEMO_TOOL))["prepare"](data, [], "x")["program"]


def given_env(root):
    return json.loads(re.search(r"\)\(page, (\{.*\})\);", (root / "run.js").read_text()).group(1))


def ffmpeg_calls(root):
    path = root / "ffmpeg.calls"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def odoo_calls(root):
    path = root / "odoo.calls"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


@case
def record_runs_the_scenario_with_the_demo_helpers_and_converts_it_to_the_demo_format():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = browser_project(root)
        browser_dir = root / ".worktrees/_env/x/browser"
        # a scenario path relative to the caller's cwd; its data beside it
        proc = record(root, env, cmd, "x", "record", "s.js", "PROJ-1")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        # the host session opened for it, then the composed scenario run in it
        argvs = [c["argv"] for c in pw_calls(root) if "list" not in c["argv"]]
        assert argvs[0][:3] == ["-s=x", "open", "--browser=chrome"] and argvs[0][-1] == BROWSER_URL + "/web/login", argvs
        assert argvs[-2] == ["-s=x", "--raw", "run-code", "--filename=PROJ-1_demo.run.js"], argvs
        # and closed with the take, which opened it: a headless Chrome left open holds inotify instances
        assert argvs[-1] == ["-s=x", "close"] and json.loads((root / "sessions.json").read_text()) == [], argvs
        # the cast made in the session DB by odoo shell, as the superuser, from wt-demo.py's program
        (call,) = odoo_calls(root)
        assert call["argv"][:5] == ["shell", "-c", str(root / ".worktrees/_env/x/odoo.conf"), "-d", "wt_x_110526"], call
        assert "--no-http" in call["argv"] and "WT_DEMO_CAST " in call["program"], call
        assert call["cast"] == [{"role": "Buyer", "name": "Dana Reyes", "groups": ["purchase.group_purchase_user"],
                                 "login": "dana.reyes@x.demo.invalid", "screen": True}], call["cast"]
        ran = (root / "run.js").read_text()
        given = given_env(root)
        # one function of the page: the helpers awaited with the take's env, then the scenario
        # with the first cast member's page, the recording stopped whatever it did
        assert given["key"] == "PROJ-1" and given["url"] == BROWSER_URL and given["db"] == "wt_x_110526", given
        assert given["frame"] == {"width": 1280, "height": 720}, given["frame"]
        assert given["panes"] == [{"kind": "user", "x": 0, "y": 0, "width": 1280, "height": 720, "scale": 1,
                                   "role": "Buyer", "login": "dana.reyes@x.demo.invalid",
                                   "video": str(browser_dir / "PROJ-1_demo.webm")}], given["panes"]
        assert given["cast"][0]["password"] == "pw-dana.reyes@x.demo.invalid" and given["cast"][0]["uid"] == 100, given["cast"]
        assert given["program"]["participants"] == [{"role": "Buyer", "name": "Dana Reyes"}], given["program"]
        # the automated case no step covers is on the summary card
        assert given["notCovered"] == [{"what": "Totals per currency", "why": "Covered by an automated test",
                                        "reference": "/m:T.test_x"}], given["notCovered"]
        assert "email" in given["blur"] and "identification_id" in given["blur"], given["blur"]
        assert given["allowedOrigins"] == [BROWSER_URL, "http://wt_x_110526.*.localhost:2701", "http://127.0.0.1:8025",
                                           "https://fonts.googleapis.com", "https://fonts.gstatic.com"], given
        assert given["mail"] is None and given["voice"] is None and given["state"] is None, given
        assert ran.startswith("async page => {\nconst demo = await (\n") and DEMO_HELPERS.read_text().rstrip() in ran, ran[:200]
        body = ran[ran.index("try {"):]
        # the scenario's trailing semicolon is dropped: it is an argument here
        assert ("await (\nasync (page, demo) => {\n  await demo.start();\n}\n)"
                "(demo.panes.find(p => p.kind === 'user').page, demo);") in body, body
        assert body.rstrip().endswith("} finally {\nawait demo.stop();\n}\nreturn demo.state();\n}"), body
        convert, sheet = ffmpeg_calls(root)
        assert convert[convert.index("-i") + 1] == "PROJ-1_demo.webm" and convert[-1] == "PROJ-1_demo.part.mp4", convert
        for words in (["-c:v", "libx264"], ["-movflags", "+faststart"], ["-an"]):
            assert " ".join(words) in " ".join(convert), (words, convert)
        graph = convert[convert.index("-filter_complex") + 1]
        assert "scale=1280:720" in graph and "pad=1280:720" in graph and "fps=25" in graph \
            and graph.endswith("format=yuv420p[v]") and "select=" not in graph, graph
        assert sheet[-1] == "PROJ-1_demo.png" and "tile=3x3" in sheet[sheet.index("-vf") + 1], sheet
        mp4 = browser_dir / "PROJ-1_demo.mp4"
        assert mp4.stat().st_size == 524288 and not (browser_dir / "PROJ-1_demo.part.mp4").exists()
        assert proc.stdout.splitlines() == [f"VIDEO: {mp4}", "FRAME: 1280x720", "DURATION: 23 s", "SIZE: 0.50 MB",
                                            f"SHEET: {browser_dir / 'PROJ-1_demo.png'}"], proc.stdout
        assert "WARNING" not in proc.stderr, proc.stderr
        # a take that worked keeps what it checked and drops the file it ran, which held the passwords
        assert json.loads((browser_dir / "PROJ-1_demo.state.json").read_text()) == {"program": None, "results": []}
        assert not (browser_dir / "PROJ-1_demo.run.js").exists()
        # a session that is open is kept: the take opens none and leaves it open
        assert subprocess.run([*cmd, "x", "open"], capture_output=True, env=env).returncode == 0
        record(root, env, cmd, "x", "record", "s.js", "PROJ-1")
        assert len([c for c in pw_calls(root) if "open" in c["argv"]]) == 2, pw_calls(root)
        assert json.loads((root / "sessions.json").read_text()) == ["x"], pw_calls(root)


@case
def a_take_that_fails_closes_the_session_it_opened():
    for stub in ({"STUB_RUN_RC": "1"}, {"STUB_NO_VIDEO": "1"}):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            cmd, env = browser_project(root)
            proc = record(root, {**env, **stub}, cmd, "x", "record", "s.js", "PROJ-1")
            assert proc.returncode == 1, (stub, proc.stdout + proc.stderr)
            assert json.loads((root / "sessions.json").read_text()) == [], (stub, pw_calls(root))


@case
def a_label_closes_its_own_sessions_and_the_ones_under_it():
    # the judge works as judge and judge-<role>: one call ends them all, the developer's stay open
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = browser_project(root)
        opened = ["x", "x-judge", "x-judge-buyer", "x-judgement", "x-phone", "x-judge-2"]
        (root / "sessions.json").write_text(json.dumps(opened))
        proc = subprocess.run([*cmd, "x", "--as", "judge", "close"], capture_output=True, text=True, env=env)
        assert proc.returncode == 0, proc.stderr
        closed = [c["argv"] for c in pw_calls(root) if "close" in c["argv"]]
        assert closed == [["-s=x-judge", "close"], ["-s=x-judge-buyer", "close"], ["-s=x-judge-2", "close"]], closed
        assert json.loads((root / "sessions.json").read_text()) == ["x", "x-judgement", "x-phone"]
        # none open: said, and no error
        again = subprocess.run([*cmd, "x", "--as", "judge", "close"], capture_output=True, text=True, env=env)
        assert again.returncode == 0 and "no session x-judge or x-judge-* is open" in again.stdout, again.stdout
        # without a label close is the CLI's own, for this session alone
        alone = subprocess.run([*cmd, "x", "close"], capture_output=True, text=True, env=env)
        assert alone.returncode == 0 and pw_calls(root)[-1]["argv"] == ["-s=x", "close"], pw_calls(root)
        assert json.loads((root / "sessions.json").read_text()) == ["x-judgement", "x-phone"]


@case
def a_demo_past_5_minutes_is_kept_with_a_note_not_a_retake():
    # five minutes is a guideline: a longer take is fine when the time goes to the steps
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = browser_project(root, duration="307.3")
        proc = record(root, env, cmd, "x", "record", "s.js", "PROJ-1")
        assert proc.returncode == 0 and "DURATION: 307 s" in proc.stdout, proc.stdout + proc.stderr
        assert "NOTE: 307 s is past the 5-minute guideline" in proc.stderr, proc.stderr
        assert "WARNING" not in proc.stderr and "record again" not in proc.stderr, proc.stderr
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = browser_project(root, duration="240.4")
        assert "NOTE" not in record(root, env, cmd, "x", "record", "s.js", "PROJ-1").stderr


@case
def a_scenario_that_records_nothing_exits_1_and_keeps_the_video_there():
    for stub in ({"STUB_RUN_RC": "1"}, {"STUB_NO_VIDEO": "1"}):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            cmd, env = browser_project(root)
            assert record(root, env, cmd, "x", "record", "s.js", "PROJ-1").returncode == 0
            proc = record(root, {**env, **stub}, cmd, "x", "record", "s.js", "PROJ-1")
            browser_dir = root / ".worktrees/_env/x/browser"
            assert proc.returncode == 1 and "did not record" in proc.stderr, (stub, proc.stdout + proc.stderr)
            assert "demo.start()" in proc.stderr and "PROJ-1_demo.run.js" in proc.stderr, proc.stderr
            # no conversion of a WebM an earlier take left, and that take's mp4 stands
            assert len(ffmpeg_calls(root)) == 2 and (browser_dir / "PROJ-1_demo.mp4").exists(), ffmpeg_calls(root)
            assert not (browser_dir / "PROJ-1_demo.webm").exists() or stub == {"STUB_RUN_RC": "1"}
            assert (browser_dir / "PROJ-1_demo.run.js").exists() and not (browser_dir / "PROJ-1_demo.failed.mp4").exists()


@case
def a_take_that_stops_on_a_failed_check_is_kept_as_the_failed_video_and_goes_nowhere():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = browser_project(root)
        browser_dir = root / ".worktrees/_env/x/browser"
        assert record(root, env, cmd, "x", "record", "s.js", "PROJ-1").returncode == 0
        proc = record(root, {**env, "STUB_RUN_RC": "1", "STUB_VIDEO_ON_FAIL": "1"}, cmd, "x", "record", "s.js", "PROJ-1")
        out = proc.stdout + proc.stderr
        assert proc.returncode == 1 and "DEMO CHECK FAILED" in proc.stderr, out
        failed = browser_dir / "PROJ-1_demo.failed.mp4"
        assert f"FAILED_VIDEO: {failed}" in proc.stdout and failed.exists(), out
        assert ffmpeg_calls(root)[-1][-1] == "PROJ-1_demo.failed.mp4", ffmpeg_calls(root)
        # the take before it stands, the scenario as it ran stays for its line numbers, no VIDEO line
        assert (browser_dir / "PROJ-1_demo.mp4").exists() and (browser_dir / "PROJ-1_demo.run.js").exists()
        assert "VIDEO: " not in proc.stdout.replace("FAILED_VIDEO: ", ""), proc.stdout
        # the next take starts clean
        assert record(root, env, cmd, "x", "record", "s.js", "PROJ-1").returncode == 0
        assert not failed.exists()


def cast_of(*members, mailbox=False, extra=None):
    """Demo data with these (role, screen) members, each step played by the first."""
    data = json.loads(json.dumps(DEMO_DATA))
    data["cast"] = [{"role": role, "name": f"Person {role}", "screen": screen} for role, screen in members]
    data["steps"][0]["role"] = members[0][0]
    data["mailbox"] = mailbox
    data.update(extra or {})
    return data


@case
def the_cast_on_screen_sets_the_frame_and_the_panes():
    # the layout rule table (row by row): who is on screen -> frame, panes left to right and top to bottom
    rows = [
        (cast_of(("A", True)), False, "1280x720", ["user"]),
        (cast_of(("A", True)), True, "1920x1080", ["user", "mailbox"]),
        (cast_of(("A", True), ("B", True)), False, "1920x1080", ["user", "user"]),
        (cast_of(("A", True), ("B", True)), True, "1920x1080", ["user", "user", "mailbox", "steps"]),
        (cast_of(("A", True), ("B", True), ("C", True)), False, "1920x1080", ["user", "user", "user", "steps"]),
        (cast_of(("A", True), ("B", True), ("C", True)), True, "1920x1080", ["user", "user", "user", "mailbox"]),
        # an off-screen member: no pane, still in the program's Who
        (cast_of(("A", True), ("Z", False)), False, "1280x720", ["user"]),
    ]
    for data, mailbox, frame, kinds in rows:
        data["mailbox"] = mailbox
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            cmd, env = browser_project(root)
            (root / ".worktrees/_env/x/mail_tag").write_text("wt_x_110526")
            mailpit = FakeMailpit()
            try:
                proc = record(root, {**env, "WT_MAILPIT_URL": mailpit.url}, cmd, "x", "record", "s.js", "PROJ-1", data=data)
            finally:
                mailpit.close()
            assert proc.returncode == 0, (kinds, proc.stdout + proc.stderr)
            given = given_env(root)
            assert [p["kind"] for p in given["panes"]] == kinds, (kinds, given["panes"])
            assert f"FRAME: {frame}" in proc.stdout, (kinds, proc.stdout)
            assert len(given["program"]["participants"]) == len(data["cast"]), given["program"]
            convert = ffmpeg_calls(root)[0]
            inputs = [convert[i + 1] for i, a in enumerate(convert) if a == "-i"]
            assert inputs == ["PROJ-1_demo.webm"] + [f"PROJ-1_demo.p{i}.webm" for i in range(1, len(kinds))], convert
            graph = convert[convert.index("-filter_complex") + 1]
            if len(kinds) == 2:
                assert "hstack=inputs=2" in graph and "pad=960:1080" in graph, graph
            if len(kinds) == 4:
                assert "xstack=inputs=4:layout=0_0|960_0|0_540|960_540" in graph and graph.count("scale=960:540") == 4, graph
                assert all((p["width"], p["height"], p["scale"]) == (1280, 720, 0.75) for p in given["panes"]), given["panes"]
    # more than three users, or more than four panes: refused before anything runs
    for data in (cast_of(("A", True), ("B", True), ("C", True), ("D", True)),
                 cast_of(("A", True), ("B", True), ("C", True), ("D", True), mailbox=True),
                 cast_of(("Z", False))):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            cmd, env = browser_project(root)
            proc = record(root, env, cmd, "x", "record", "s.js", "PROJ-1", data=data)
            assert proc.returncode == 2 and ("--append parts" in proc.stderr or "on screen" in proc.stderr), proc.stderr
            assert not pw_calls(root) and not odoo_calls(root), (pw_calls(root), odoo_calls(root))


@case
def demo_data_that_breaks_a_rule_stops_before_the_take():
    no_cases = dict(DEMO_DATA)
    no_cases.pop("cases")
    two_roles = cast_of(("A", True), ("B", True))
    two_roles["cast"][1]["role"] = "A"
    stranger = json.loads(json.dumps(DEMO_DATA))
    stranger["steps"][0]["role"] = "Stranger"
    uncovering = json.loads(json.dumps(DEMO_DATA))
    uncovering["steps"][0]["cases"] = []
    unknown = json.loads(json.dumps(DEMO_DATA))
    unknown["steps"][0]["cases"] = [99]
    automated_bare = json.loads(json.dumps(DEMO_DATA))
    automated_bare["cases"][1]["reference"] = ""
    demo_case = json.loads(json.dumps(DEMO_DATA))
    demo_case["cases"][1]["kind"] = "demo"
    for data, word in ((None, "no demo data at"), (no_cases, '"cases"'), (two_roles, "two cast members play A"),
                       (stranger, "not in the cast"), (uncovering, "names no case it covers"),
                       (unknown, "case 99, which is not among"), (automated_bare, "no test reference"),
                       (demo_case, "a Demo case no step covers")):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            cmd, env = browser_project(root)
            proc = record(root, env, cmd, "x", "record", "s.js", "PROJ-1", data=data)
            assert proc.returncode == 2 and word in proc.stderr, (word, proc.stderr)
            assert not pw_calls(root) and not odoo_calls(root), word


@case
def a_cast_that_cannot_be_made_stops_the_take_with_odoos_reason():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = browser_project(root)
        proc = record(root, {**env, "STUB_CAST_ERROR": "Buyer (Dana Reyes): External ID not found: purchase.x"},
                      cmd, "x", "record", "s.js", "PROJ-1")
        assert proc.returncode == 1 and "the cast could not be made in wt_x_110526" in proc.stderr, proc.stderr
        assert "External ID not found: purchase.x" in proc.stderr and "PROJ-1_demo.cast.log" in proc.stderr, proc.stderr
        assert not [c for c in pw_calls(root) if "run-code" in c["argv"]], pw_calls(root)


@case
def with_is_gone_for_the_cast():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = browser_project(root)
        for args in (["--with", "buyer"], ["--with=buyer"]):
            proc = record(root, env, cmd, "x", "record", "s.js", "PROJ-1", *args)
            assert proc.returncode == 2 and "--with is gone" in proc.stderr and '"cast"' in proc.stderr, proc.stderr
            assert not pw_calls(root), pw_calls(root)


VOICE_NIX_STUB = r'''#!/usr/bin/env bash
# nix: `profile list --json` answers nothing; `build <flake> --out-link <link>` logs the flake and
# makes the voice package at the link: a sherpa-onnx that writes a one-second WAV.
[ "$1" = build ] || exit 1
echo "$2" >> "$WT_STUB_ROOT/nix.builds"
link="$4"
mkdir -p "$link.store/bin" "$link.store/share/kokoro"
cat > "$link.store/bin/sherpa-onnx-offline-tts" <<EOF
#!$PYTHON
import sys, wave
out = next(a.split("=", 1)[1] for a in sys.argv if a.startswith("--output-filename="))
with open("$WT_STUB_ROOT/tts.calls", "a") as fh:
    fh.write(" ".join(sys.argv[1:]) + "\n")
with wave.open(out, "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(b"\0\0" * 24000)
EOF
chmod +x "$link.store/bin/sherpa-onnx-offline-tts"
ln -sfn "$link.store" "$link"
'''


@case
def voice_builds_the_voice_package_once_and_lays_the_clips_under_the_cut_take():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = browser_project(root)
        nix = root / "tools/nix"
        nix.write_text(VOICE_NIX_STUB)
        nix.chmod(0o755)
        for name in ("ln", "chmod"):
            (root / "tools" / name).symlink_to(shutil.which(name))
        (root / ".copier-answers.yml").write_text("_commit: v0.136.0\n_src_path: gh:okolovmark/nixodoo-copier-template\n")
        env = {**env, "PYTHON": sys.executable}
        del env["WT_DEMO_NO_VOICE"]
        browser_dir = root / ".worktrees/_env/x/browser"
        # the take the stub returns: two clips, the second after a wait of 2.5 s the video loses
        state = json.dumps({"program": None, "results": [], "voice": {
            "cuts": [[1000, 1500], [4000, 6500]],
            "clips": [{"file": str(browser_dir / "PROJ-1_demo.voice/001.wav"), "at": 1500},
                      {"file": str(browser_dir / "PROJ-1_demo.voice/002.wav"), "at": 6500}]}})
        # no flag asks for it: every take is voiced
        proc = record(root, {**env, "STUB_STATE": state}, cmd, "x", "record", "s.js", "PROJ-1")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        link = root / ".local/state/wt-browser/session-browser-voice"
        # built from the template version the project is on, kept at its link
        assert (root / "nix.builds").read_text().split() == ["github:okolovmark/nixodoo-copier-template/v0.136.0#session-browser-voice"]
        assert "VOICE: building" in proc.stderr and "370 MB" in proc.stderr, proc.stderr
        assert (link / "bin/sherpa-onnx-offline-tts").exists()
        # the scenario got the voice service; it answered while the take ran
        voice = given_env(root)["voice"]
        assert re.fullmatch(r"http://127\.0\.0\.1:\d+", voice["url"]), voice
        convert = ffmpeg_calls(root)[0]
        inputs = [convert[i + 1] for i, a in enumerate(convert) if a == "-i"]
        assert inputs[1:] == [str(browser_dir / "PROJ-1_demo.voice/001.wav"), str(browser_dir / "PROJ-1_demo.voice/002.wav")], inputs
        graph = convert[convert.index("-filter_complex") + 1]
        # the waits cut out of the picture, each clip where its line showed in the cut video
        assert "select='not(between(t\\,1.000\\,1.500)+between(t\\,4.000\\,6.500))',setpts=N/25/TB" in graph, graph
        assert "adelay=1000:all=1" in graph and "adelay=3500:all=1" in graph and "amix=inputs=2" in graph, graph
        assert ["-map", "[a]"] == convert[convert.index("[a]") - 1:convert.index("[a]") + 1] and "-an" not in convert, convert
        assert "VOICE: Kokoro af_bella" in proc.stdout, proc.stdout
        # the next take builds nothing (--voice is taken and changes nothing); a template update builds
        # again
        assert record(root, env, cmd, "x", "record", "s.js", "PROJ-1", "--voice").returncode == 0
        assert len((root / "nix.builds").read_text().split()) == 1
        (root / ".copier-answers.yml").write_text("_commit: v0.137.0\n")
        assert record(root, env, cmd, "x", "record", "s.js", "PROJ-1", "--voice").returncode == 0
        assert (root / "nix.builds").read_text().split()[-1].endswith("/v0.137.0#session-browser-voice")
        # a commit that is no release builds the default branch's
        (root / ".copier-answers.yml").write_text("_commit: v0.137.0-3-gabc1234\n")
        assert record(root, env, cmd, "x", "record", "s.js", "PROJ-1", "--voice").returncode == 0
        assert (root / "nix.builds").read_text().split()[-1] == "github:okolovmark/nixodoo-copier-template#session-browser-voice"
        # only the tool's own tests record without it: nothing is built and the video is silent
        builds = (root / "nix.builds").read_text()
        proc = record(root, {**env, "WT_DEMO_NO_VOICE": "1"}, cmd, "x", "record", "s.js", "PROJ-1")
        assert proc.returncode == 0 and (root / "nix.builds").read_text() == builds, proc.stderr
        assert given_env(root)["voice"] is None and "-an" in ffmpeg_calls(root)[-2], ffmpeg_calls(root)[-2]
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = browser_project(root)
        del env["WT_DEMO_NO_VOICE"]
        # a take that cannot have its voice does not run silent: the tool cannot run here
        proc = record(root, env, cmd, "x", "record", "s.js", "PROJ-1")
        assert proc.returncode == 5 and "nix is not on PATH" in proc.stderr, proc.stderr


@case
def append_adds_another_part_to_the_video_there():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = browser_project(root)
        browser_dir = root / ".worktrees/_env/x/browser"
        refused = record(root, env, cmd, "x", "record", "s.js", "PROJ-1", "--append")
        assert refused.returncode == 2 and "record the first part without it" in refused.stderr, refused.stderr
        assert not pw_calls(root), pw_calls(root)
        state = json.dumps({"program": program_of(DEMO_DATA), "results": [{"checks": []}]})
        assert record(root, {**env, "STUB_STATE": state}, cmd, "x", "record", "s.js", "PROJ-1").returncode == 0
        proc = record(root, env, cmd, "x", "record", "s.js", "PROJ-1", "--append")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        # the part carries on the program and the checks of the part before
        assert given_env(root)["state"] == json.loads(state), given_env(root)["state"]
        join = ffmpeg_calls(root)[-2]
        assert join[join.index("-f") + 1] == "concat" and join[join.index("-c") + 1] == "copy" \
            and join[-1] == "PROJ-1_demo.joined.mp4", join
        assert not list(browser_dir.glob("PROJ-1_demo.part*")) and not (browser_dir / "PROJ-1_demo.joined.mp4").exists()
        assert not (browser_dir / "PROJ-1_demo.joined.parts.txt").exists()
        assert f"VIDEO: {browser_dir / 'PROJ-1_demo.mp4'}" in proc.stdout, proc.stdout


@case
def append_refuses_a_part_of_another_program():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = browser_project(root)
        assert record(root, env, cmd, "x", "record", "s.js", "PROJ-1").returncode == 0
        # the state a take keeps is the program it showed, as the spec has it
        spec = json.loads((root / ".worktrees/_env/x/browser/PROJ-1_demo.spec.json").read_text())
        (root / ".worktrees/_env/x/browser/PROJ-1_demo.state.json").write_text(
            json.dumps({"program": spec["program"], "results": [{"checks": [{"ok": True}]}]}))
        other = json.loads(json.dumps(DEMO_DATA))
        other["why"] = "Another reason"
        runs = len([c for c in pw_calls(root) if "run-code" in c["argv"]])
        proc = record(root, env, cmd, "x", "record", "s.js", "PROJ-1", "--append", data=other)
        assert proc.returncode == 2 and "has another" in proc.stderr, proc.stderr
        assert len([c for c in pw_calls(root) if "run-code" in c["argv"]]) == runs, pw_calls(root)
        assert record(root, env, cmd, "x", "record", "s.js", "PROJ-1", "--append").returncode == 0


@case
def a_side_by_side_part_after_a_one_pane_one_makes_the_file_1920x1080():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = browser_project(root)
        assert record(root, env, cmd, "x", "record", "s.js", "PROJ-1").returncode == 0
        proc = record(root, env, cmd, "x", "record", "s.js", "PROJ-1", "--append", data=cast_of(("A", True), ("B", True)))
        assert proc.returncode == 0 and "FRAME: 1920x1080" in proc.stdout, proc.stdout + proc.stderr
        join = ffmpeg_calls(root)[-2]
        graph = join[join.index("-filter_complex") + 1]
        assert [join[i + 1] for i, a in enumerate(join) if a == "-i"] == ["PROJ-1_demo.mp4", "PROJ-1_demo.part.mp4"], join
        assert graph.count("scale=1920:1080") == 2 and "concat=n=2:v=1:a=0" in graph and "-c" not in join, join


@case
def a_voiced_part_after_a_silent_one_gives_the_silent_one_silence():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = browser_project(root)
        browser_dir = root / ".worktrees/_env/x/browser"
        assert record(root, env, cmd, "x", "record", "s.js", "PROJ-1").returncode == 0
        # the second part was voiced: its mp4 carries sound
        state = json.dumps({"program": None, "results": [], "voice": {
            "cuts": [], "clips": [{"file": str(root / "c.wav"), "at": 0}]}})
        proc = record(root, {**env, "STUB_STATE": state}, cmd, "x", "record", "s.js", "PROJ-1", "--append")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        join = ffmpeg_calls(root)[-2]
        graph = join[join.index("-filter_complex") + 1]
        assert "anullsrc=r=48000:cl=mono,atrim=0:22.700[y0]" in graph and "asplit" not in graph and "lavfi" not in join, (join, graph)
        assert "[1:a]aresample=48000,apad,atrim=0:22.700[y1]" in graph and "concat=n=2:v=1:a=1[v][o]" in graph, graph
        assert join[join.index("[o]") - 1] == "-map" and (browser_dir / "PROJ-1_demo.mp4").exists(), join


@case
def the_concat_list_names_the_video_there_then_the_new_part():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = browser_project(root)
        ffmpeg = root / ".nix-profile/libexec/wt-browser/ffmpeg"
        ffmpeg.write_text(ffmpeg.read_text() + 'if "concat" in sys.argv:\n'
                          '    (root / "parts.txt").write_text(pathlib.Path(sys.argv[sys.argv.index("-i") + 1]).read_text())\n')
        assert record(root, env, cmd, "x", "record", "s.js", "PROJ-1").returncode == 0
        assert record(root, env, cmd, "x", "record", "s.js", "PROJ-1", "--append").returncode == 0
        assert (root / "parts.txt").read_text() == "file 'PROJ-1_demo.mp4'\nfile 'PROJ-1_demo.part.mp4'\n"


@case
def record_refuses_what_is_no_scenario_and_key():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = browser_project(root)
        for args, word in ((["s.js"], "usage:"), ([], "usage:"), (["s.js", "PROJ-1", "more"], "one scenario and one key"),
                           (["s.js", "../x"], "letters, digits"), (["s.js", "PROJ 1"], "letters, digits"),
                           (["missing.js", "PROJ-1"], "no scenario at"), (["s.js", "PROJ-1", "--loop"], "unknown option")):
            proc = record(root, env, cmd, "x", "record", *args)
            assert proc.returncode == 2 and word in proc.stderr and not pw_calls(root), (args, proc.stderr)


@case
def record_without_its_recorder_or_converter_exits_5():
    for project, word in ((dict(recorder=False), "Playwright's recording ffmpeg is not in"),
                          (dict(converter=False), "ffmpeg and ffprobe are not installed")):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            cmd, env = browser_project(root, **project)
            proc = record(root, env, cmd, "x", "record", "s.js", "PROJ-1")
            assert proc.returncode == 5 and word in proc.stderr and "a demo is skipped" in proc.stderr, proc.stderr
            assert not pw_calls(root), pw_calls(root)
            # browsing needs neither
            assert subprocess.run([*cmd, "x", "snapshot"], capture_output=True, env=env).returncode == 0


MAILBOX_SCENARIO = "async (page, demo) => {\n  await demo.start();\n  await demo.mailbox({ to: 'a@example.com' });\n};\n"


class FakeMailpit:
    """An HTTP server on a free loopback port that answers Mailpit's /api/v1/info and logs
    every request line (method and path) to `requests`."""

    def __init__(self):
        import http.server
        import threading
        requests = self.requests = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def _answer(self):
                requests.append(f"{self.command} {self.path}")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"Version": "test"}')

            do_GET = do_DELETE = _answer

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@case
def a_scenario_that_shows_the_mailbox_needs_the_envs_mail_in_mailpit():
    for scenario, data in ((MAILBOX_SCENARIO, DEMO_DATA), ("async (page, demo) => {\n  await demo.start();\n};\n",
                                                            dict(DEMO_DATA, mailbox=True))):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            cmd, env = browser_project(root)
            tag_file = root / ".worktrees/_env/x/mail_tag"
            # wt-start did not point the env's mail at Mailpit
            proc = record(root, env, cmd, "x", "record", "s.js", "PROJ-1", scenario=scenario, data=data)
            assert proc.returncode == 5 and "does not go to Mailpit" in proc.stderr, proc.stderr
            # it did, and Mailpit does not answer
            tag_file.write_text("wt_x_110526")
            dead = socket_free_port()
            proc = record(root, {**env, "WT_MAILPIT_URL": f"http://127.0.0.1:{dead}"}, cmd, "x", "record", "s.js",
                          "PROJ-1", scenario=scenario, data=data)
            assert proc.returncode == 5 and "Mailpit does not answer" in proc.stderr, proc.stderr
            assert not [c for c in pw_calls(root) if "run-code" in c["argv"]], pw_calls(root)
            # it answers: the scenario gets the mailbox and the env's tag, and this session's
            # earlier mail to the cast is gone before the take
            mailpit = FakeMailpit()
            try:
                proc = record(root, {**env, "WT_MAILPIT_URL": mailpit.url}, cmd, "x", "record", "s.js", "PROJ-1",
                              scenario=scenario, data=data)
            finally:
                mailpit.close()
            assert proc.returncode == 0, proc.stdout + proc.stderr
            given = given_env(root)
            assert given["mail"] == {"url": mailpit.url, "api": mailpit.url, "tag": "wt_x_110526"}, given["mail"]
            assert given["castDomain"] == "x.demo.invalid" and mailpit.url in given["allowedOrigins"], given
            assert "DELETE /api/v1/search?query=tag%3A%22wt_x_110526%22+to%3A%22x.demo.invalid%22" in mailpit.requests, mailpit.requests
            # untagged mail (a Mailpit without SMTP AUTH) is mail all the same
            tag_file.write_text("")
            mailpit = FakeMailpit()
            try:
                proc = record(root, {**env, "WT_MAILPIT_URL": mailpit.url}, cmd, "x", "record", "s.js", "PROJ-1",
                              scenario=scenario, data=data)
            finally:
                mailpit.close()
            assert proc.returncode == 0 and given_env(root)["mail"]["tag"] == "", (proc.stderr, given_env(root)["mail"])
            # and without a tag nothing is deleted: the query would reach every env's mail
            assert not [r for r in mailpit.requests if r.startswith("DELETE")], mailpit.requests


def socket_free_port():
    import socket
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@case
def the_mailpit_ui_is_a_url_of_the_env():
    for url, rc in (("http://127.0.0.1:8025/view/abc", 0), ("http://127.0.0.1:8026/", 2),
                    ("http://127.0.0.1:8025.evil.example/", 2)):
        code, _out, err, calls = run_browser(["x", "goto", url])
        assert code == rc, (url, code, err)
        assert bool(calls) == (rc == 0), (url, calls)


@case
def the_demo_helpers_and_the_reference_scenario_fit_what_record_composes():
    helpers, scenario = DEMO_HELPERS.read_text(), DEMO_SCENARIO.read_text()
    code = lambda text: "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("//"))
    # one function expression each, no statement after it
    assert code(helpers).lstrip().startswith("async (page, env) => {") and code(helpers).rstrip().endswith("}"), helpers[:200]
    assert code(scenario).lstrip().startswith("async (page, demo) => {") and code(scenario).rstrip().endswith("}")
    # each pane recorded at its size, 25 fps, from the env record composes
    assert "path: p.video, size: { width: p.width, height: p.height }, fps: 25" in helpers
    for name in ("start", "stop", "title", "program", "begin", "caption", "callout", "step", "unblur", "expect",
                 "mailbox", "summary"):
        assert f"async {name}(" in helpers, name
        assert name in ("stop", "caption", "callout", "mailbox", "unblur") or f"demo.{name}(" in scenario, name
    # a style="..." holds no double quote: the font list once cut every style after it
    assert '"Segoe' not in helpers and "'Segoe UI'" in helpers
    # stop() removes every overlay the take left and closes the panes' contexts
    stop = helpers[helpers.index("async stop() {"):helpers.index("async title(")]
    assert "live" in stop and "hideActions" in stop and "close()" in stop, stop
    # start() refuses a pane that is not its cast member's; each pane logs in by the env's db
    start = helpers[helpers.index("async start() {"):helpers.index("async stop() {")]
    assert "DEMO REFUSED" in start and "/web/session/get_session_info" in start, start
    assert "/web/session/authenticate" in helpers and "db: env.db" in helpers
    # the scenario never logs in: no password, no URL of the login page, no recording of its own
    assert "password" not in code(scenario) and "/web/login" not in code(scenario) and "screencast" not in code(scenario)
    # its data passes wt-demo.py's rules
    data = json.loads(DEMO_DATA_REF.read_text())
    proc = subprocess.run([sys.executable, str(DEMO_TOOL), "prepare", str(DEMO_DATA_REF), str(DEMO_BLUR)],
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert [p["role"] for p in json.loads(proc.stdout)["panes"]] == [m["role"] for m in data["cast"]], proc.stdout
    # the helpers run under node: a parse error would only show in a take
    node = shutil.which("node")
    if node:
        check = subprocess.run([node, "-e", "new Function('return (' + require('fs').readFileSync(process.argv[1], 'utf8') + ')')",
                                str(DEMO_HELPERS)], capture_output=True, text=True)
        assert check.returncode == 0, check.stderr


# The helpers run under node against a stand-in page: a clock that waitForTimeout moves, the
# overlays and the lines the voice is asked to read written down, every clip 3 s long.
VOICE_TAKE = r"""
const fs = require('fs');
const helpers = new Function('return (' + fs.readFileSync(process.argv[2], 'utf8') + ')')();
const env = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
let clock = 1000000;
Date.now = () => clock;
const said = [];
let log = [];
global.fetch = async (url, options) => {
  said.push(JSON.parse(options.body).text);
  return { ok: true, json: async () => ({ file: `/c/${said.length}.wav`, duration: 3 }) };
};
const locator = page => ({
  first() { return this; }, page: () => page, count: async () => 1, isVisible: async () => true,
  waitFor: async () => {}, evaluate: async () => 'OK', boundingBox: async () => ({ x: 10, y: 80, width: 50, height: 20 }),
});
const newPage = () => {
  const page = {
    screencast: {
      showOverlay: async html => { log.push(['show', html.replace(/\s+/g, ' ')]); return { dispose: async () => {} }; },
      start: async () => {}, stop: async () => {}, showActions: async () => {}, hideActions: async () => {},
    },
    goto: async () => {}, url: () => 'http://env/web', setContent: async () => {}, waitForLoadState: async () => {},
    evaluate: async () => ({ result: { uid: 7 }, uid: 7, username: 'x' }),
    locator: () => locator(page), viewportSize: () => ({ width: 1280, height: 720 }),
    waitForTimeout: async ms => { clock += ms; log.push(['hold', ms]); },
    context: () => context,
  };
  return page;
};
const context = {
  browser: () => ({ newContext: async () => context }), route: async () => {}, addInitScript: async () => {},
  newPage: async () => newPage(), close: async () => {},
};
(async () => {
  const demo = await helpers(newPage(), env);
  const parts = {};
  const part = async (name, fn) => { log = []; await fn(); parts[name] = log; };
  await demo.start();
  await part('title', () => demo.title());
  await part('program', () => demo.program());
  for (let n = 1; n <= env.program.steps.length; n++) {
    await part(`begin${n}`, () => demo.begin(n));
    // the last step's action is slower than its caption: a server call of 5 s
    await part(`step${n}`, () => demo.step(`Caption ${n}`, async () => {
      log.push(['action']);
      if (n === env.program.steps.length) clock += 5000;
    }));
    await part(`check${n}`, () => demo.expect(locator(demo.panes[0].page), 'OK', { label: 'L' }));
  }
  await part('summary', () => demo.summary());
  await demo.stop();
  console.log(JSON.stringify({ said, parts }));
})().catch(error => { console.error(error); process.exit(1); });
"""


def voice_take(data):
    """What a take says and holds, the helpers run under node on the spec prepare makes of data."""
    node = shutil.which("node")
    if not node:
        raise Skip("node is not installed: the helpers' take needs it")
    with tempfile.TemporaryDirectory() as tmp:
        source = pathlib.Path(tmp, "data.json")
        source.write_text(json.dumps(data))
        proc = subprocess.run([sys.executable, str(DEMO_TOOL), "prepare", str(source)], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
        spec = json.loads(proc.stdout)
        cast = [dict(m, password="pw", uid=7) for m in spec["cast"]]
        panes = [dict(p, video=f"{tmp}/{i}.webm") for i, p in enumerate(spec["panes"])]
        env = {"key": "PROJ-1", "url": "http://env", "db": "db", "title": spec["title"], "program": spec["program"],
               "cast": cast, "castDomain": spec["castDomain"], "frame": spec["frame"], "panes": panes,
               "notCovered": spec["notCovered"], "notCoveredSay": spec["notCoveredSay"],
               "notCoveredCards": spec["notCoveredCards"], "blur": [], "allowedOrigins": ["http://env"],
               "mail": None, "voice": {"url": "http://voice"}, "state": None}
        pathlib.Path(tmp, "env.json").write_text(json.dumps(env))
        pathlib.Path(tmp, "take.js").write_text(VOICE_TAKE)
        proc = subprocess.run([node, str(pathlib.Path(tmp, "take.js")), str(DEMO_HELPERS), str(pathlib.Path(tmp, "env.json"))],
                              capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout)


VOICE_DATA = {
    "title": "Stage moves work again", "why": "An administrator moves a project on", "mailbox": False,
    "cast": [{"role": "Admin", "name": "Lena Ortiz", "groups": []}],
    "steps": [{"title": f"Step title {n}", "expected": f"Result {n}", "role": "Admin", "cases": [n]} for n in (1, 2, 3, 4)],
    "cases": [{"id": n, "name": f"Case {n}", "state": "passed", "kind": "judge"} for n in range(1, 14)],
    "notCovered": [],
}


def holds(events):
    return [e[1] for e in events if e[0] == "hold"]


@case
def the_voice_reads_the_title_the_why_the_captions_the_result_and_one_sentence_on_what_is_not_covered():
    take = voice_take(VOICE_DATA)
    assert take["said"] == ["Stage moves work again", "What this video shows. An administrator moves a project on",
                            "Caption 1", "Caption 2", "Caption 3", "Caption 4", "4 of 4 expectations met.",
                            "Not shown in this video: 9 cases checked by the acceptance judge."], take["said"]
    # no step, expected result or case name is read
    assert not any("Expected" in s or "Step title" in s or "Case 5" in s for s in take["said"]), take["said"]


@case
def a_card_holds_its_silent_part_a_second_per_item_at_least_two():
    take = voice_take(VOICE_DATA)
    parts = take["parts"]
    # the program: the why read (3 s and a breath), then the card whole for its four steps
    assert holds(parts["program"]) == [3350, 4000], parts["program"]
    shown = [e[1] for e in parts["program"] if e[0] == "show"]
    # the steps are on the card from the start, never dimmed as lines waiting to be read
    assert all(s.count("Expected: Result") == 4 and "opacity: .35" not in s for s in shown), shown
    summary = holds(parts["summary"])
    # the result line read, the card for four steps; the not-covered sentence, one block: two
    assert summary == [3350, 4000, 3350, 2000], summary
    cards = [e[1] for e in parts["summary"] if e[0] == "show" and "Not covered in this video" in e[1]]
    assert cards and all("(9)" in c and "Case 13" in c for c in cards), cards


@case
def a_steps_action_starts_a_second_into_its_caption_and_the_step_waits_for_both():
    take = voice_take(VOICE_DATA)
    for n in (1, 2, 3, 4):
        events = take["parts"][f"step{n}"]
        kinds = [e[0] if e[0] != "hold" else e[1] for e in events]
        # caption shown and read; 1 s in, the action; the rest of the 3 s sentence and a breath; then ms
        # (step 4's action outlasts its sentence: no wait after it but ms)
        assert kinds == (["show", 1000, "action", 2250, 1500] if n < 4 else ["show", 1000, "action", 1500]), (n, events)


@case
def the_step_chip_names_the_step_and_its_role():
    take = voice_take(VOICE_DATA)
    chip = next(e[1] for e in take["parts"]["begin2"] if e[0] == "show")
    assert "Step 2/4" in chip and "Step title 2" in chip and "Admin" in chip and "text-overflow: ellipsis" in chip, chip


@case
def wt_stop_closes_the_envs_browser_sessions_before_it_removes_the_env():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = browser_project(root)
        assert subprocess.run([*cmd, "x", "open"], capture_output=True, env=env).returncode == 0
        for name, body in (("psql", ""), ("systemctl", ""), ("git", ""), ("flock", 'exec "$REAL_FLOCK" "$@"\n')):
            (root / "tools" / name).write_text(f"#!/usr/bin/env bash\n{body}")
            (root / "tools" / name).chmod(0o755)
        for name in ("tr", "sed"):
            if not (root / "tools" / name).exists():
                (root / "tools" / name).symlink_to(shutil.which(name))
        proc = subprocess.run(["bash", str(root / "scripts/wt-stop.sh"), "x"], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, env={**env, "REAL_FLOCK": shutil.which("flock")})
        assert proc.returncode == 0 and "STATUS: removed (x)" in proc.stdout, proc.stdout + proc.stderr
        assert pw_calls(root)[-1]["argv"] == ["-s=x", "close-all"], pw_calls(root)
        assert not (root / ".worktrees/_env/x").exists()


@case
def a_mailbox_call_in_a_comment_needs_no_mailpit():
    # the reference scenario carries two, and every scenario starts as a copy of it
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = browser_project(root)
        scenario = "async (page, demo) => {\n  await demo.start();\n  //   await demo.mailbox({ to: 'a@example.com' });\n};\n"
        proc = record(root, env, cmd, "x", "record", "s.js", "PROJ-1", scenario=scenario)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        proc = record(root, env, cmd, "x", "record", "s.js", "PROJ-1", scenario=MAILBOX_SCENARIO)
        assert proc.returncode == 5, proc.stderr


@case
def what_a_take_writes_is_its_owners_alone():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = browser_project(root)
        browser_dir = root / ".worktrees/_env/x/browser"
        # a run file an earlier take left, readable by others: written anew, not over it
        browser_dir.mkdir(parents=True)
        (browser_dir / "PROJ-1_demo.run.js").write_text("old")
        (browser_dir / "PROJ-1_demo.run.js").chmod(0o664)
        proc = record(root, {**env, "STUB_RUN_RC": "1", "STUB_VIDEO_ON_FAIL": "1"}, cmd, "x", "record", "s.js", "PROJ-1")
        assert proc.returncode == 1, proc.stdout + proc.stderr
        # the failed take keeps the file it ran, which holds the cast's passwords of the take: 0600
        assert (browser_dir / "PROJ-1_demo.run.js").stat().st_mode & 0o077 == 0
        assert "pw-dana.reyes@x.demo.invalid" in (browser_dir / "PROJ-1_demo.run.js").read_text()
        # the composer got the logins in its environment, not as an argument others can list
        wt_browser = (root / "scripts/wt-browser.sh").read_text()
        assert 'WT_DEMO_LOGINS="$CAST_JSON" python3 - ' in wt_browser and '"$SPEC" "$CAST_JSON"' not in wt_browser
        for name in ("PROJ-1_demo.spec.json", "PROJ-1_demo.cast.log"):
            path = browser_dir / name
            assert not path.exists() or path.stat().st_mode & 0o077 == 0, name


@case
def a_part_that_fails_to_join_leaves_the_checks_as_they_were():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = browser_project(root)
        browser_dir = root / ".worktrees/_env/x/browser"
        program = program_of(DEMO_DATA)
        first = json.dumps({"program": program, "results": [{"checks": [{"ok": True}]}]})
        assert record(root, {**env, "STUB_STATE": first}, cmd, "x", "record", "s.js", "PROJ-1").returncode == 0
        ffmpeg = root / ".nix-profile/libexec/wt-browser/ffmpeg"
        ffmpeg.write_text(ffmpeg.read_text() + 'if "concat" in sys.argv:\n    sys.exit(1)\n')
        second = json.dumps({"program": program, "results": [{"checks": [{"ok": True}, {"ok": True}]}]})
        proc = record(root, {**env, "STUB_STATE": second}, cmd, "x", "record", "s.js", "PROJ-1", "--append")
        assert proc.returncode == 1 and "could not append" in proc.stderr, proc.stderr
        assert json.loads((browser_dir / "PROJ-1_demo.state.json").read_text()) == json.loads(first)


# --- session mail: Mailpit (wt-mail.sh) and the cron allow-list (wt-crons.sh) ---

MAIL_SRC = SRC.with_name("wt-mail.sh")
CRONS_SRC = SRC.with_name("wt-crons.sh")


@case
def a_session_runs_one_cron_thread_and_falls_back_to_mailpits_smtp():
    options = conf(render())
    assert options["max_cron_threads"] == "1", options
    assert options["smtp_server"] == "${WT_MAILPIT_SMTP%:*}" and options["smtp_port"] == "${WT_MAILPIT_SMTP##*:}", options


@case
def wt_start_points_the_mail_at_mailpit_after_the_restore_and_before_the_restart():
    text = render()
    call = text.index('bash "$WT_SCRIPT_DIR/wt-mail.sh" "$SLUG"')
    assert text.index('bash "$WT_SCRIPT_DIR/wt-restore.sh"') < call < text.index("systemctl --user restart"), \
        "the mail server is set on the restored DB, before the service starts on it"
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        rc, out, _conf = run_wt_start(root)
        assert rc == 0 and (root / "mail.log").read_text() == "wt-mail.sh x\n", out
        rc, out, _conf = run_wt_start(root, argv=("y", "--vanilla"))
        assert rc == 0 and (root / "mail.log").read_text().splitlines()[-1] == "wt-mail.sh y", out


@case
def wt_stop_deletes_the_envs_mail_with_the_env_and_keeps_it_with_a_dirty_one():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, _events = env_repo_stop_project(root)
        (root / ".worktrees/_envrepo/x/wip.txt").write_text("not committed\n")
        run = subprocess.run(cmd, capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=60)
        assert run.returncode == 0 and "DIRTY-kept" in run.stdout and not (root / "mail.log").exists(), run.stdout
        (root / ".worktrees/_envrepo/x/wip.txt").unlink()
        run = subprocess.run(cmd, capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=60)
        assert run.returncode == 0 and "STATUS: removed (x)" in run.stdout, run.stdout + run.stderr
        assert (root / "mail.log").read_text() == "wt-mail.sh x --clean\n"


@case
def the_session_unit_keeps_the_crons_to_the_allow_list_before_every_start():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env, _repo, _events = bootstrap_project(root)
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        unit = (root / ".config/systemd/user/odoo-wt@.service").read_text().splitlines()
        # the main checkout's script, run by the system's bash: the unit's PATH is the profile's,
        # and a bash of a nix store path would go with a garbage collection
        main = root / ".claude/skills/worktree-env/scripts/wt-crons.sh"
        bash = next(b for b in ("/usr/bin/bash", "/bin/bash", "/run/current-system/sw/bin/bash") if os.access(b, os.X_OK))
        pre = f"ExecStartPre={bash} {main} %i"
        assert pre in unit and unit.index(pre) < next(i for i, l in enumerate(unit) if l.startswith("ExecStart=")), unit
        # never a worktree's script: the unit serves every session and outlives a worktree
        main.unlink()
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
        assert proc.returncode == 1 and f"ERROR: {main} is missing" in proc.stderr, proc.stderr
        assert pre in (root / ".config/systemd/user/odoo-wt@.service").read_text().splitlines()


class FakeSmtp:
    """An SMTP server on a free loopback port that greets, answers EHLO (with AUTH when `auth`)
    and QUIT, and nothing else."""

    def __init__(self, auth):
        import socketserver
        import threading

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                self.wfile.write(b"220 fake ESMTP\r\n")
                for line in self.rfile:
                    verb = line.split(b" ")[0].strip().upper()
                    if verb == b"EHLO":
                        self.wfile.write(b"250-fake\r\n" + (b"250-AUTH LOGIN PLAIN\r\n" if auth else b"") + b"250 HELP\r\n")
                    elif verb == b"QUIT":
                        self.wfile.write(b"221 bye\r\n")
                        return
                    else:
                        self.wfile.write(b"502 no\r\n")

        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.address = f"127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def mail_project(root, binary=False, unit=False, active=True, nix=None, smtp_default=None):
    """Lay out a project at `root` with the rendered wt-common.sh and wt-mail.sh and an env `x`
    (DB wt_x_110526). psql and systemctl are stubs logging to root/events (psql its -v values and
    the SQL it reads); a mailpit binary sits in the default profile's libexec when `binary`, the
    user unit exists when `unit`; `systemctl is-active` answers `active`; `nix profile list`
    prints `nix`; `smtp_default` stands in for the machine Mailpit's SMTP address (a free port,
    so a Mailpit running on this machine stays out of the case). Returns the command and its
    environment."""
    scripts, bin_dir, env_dir = root / "scripts", root / "bin", root / ".worktrees/_env/x"
    for d in (scripts, bin_dir, env_dir):
        d.mkdir(parents=True)
    (env_dir / "db").write_text("wt_x_110526\n")
    common = render_script(COMMON_SRC)
    if smtp_default:
        common = common.replace("WT_MAILPIT_SMTP_DEFAULT=127.0.0.1:1025", f"WT_MAILPIT_SMTP_DEFAULT={smtp_default}")
    (scripts / "wt-common.sh").write_text(common)
    shutil.copy(MAIL_SRC, scripts / "wt-mail.sh")
    events = root / "events"
    stubs = {
        "psql": f'printf "psql %s\\n" "$*" >> {events}\ncat >> {events}\n',
        "systemctl": f'echo "systemctl $*" >> {events}\n'
                     f'[ "$2" != is-active ] || exit {0 if active else 3}\n',
        "nix": f"echo {shlex.quote(nix or '[]')}\n",
    }
    for name, body in stubs.items():
        (bin_dir / name).write_text(f"#!/usr/bin/env bash\n{body}")
        (bin_dir / name).chmod(0o755)
    if binary:
        libexec = root / ".nix-profile/libexec/wt-browser"
        libexec.mkdir(parents=True)
        (libexec / "mailpit").write_text("#!/usr/bin/env bash\n")
        (libexec / "mailpit").chmod(0o755)
    if unit:
        (root / ".config/systemd/user").mkdir(parents=True)
        (root / ".config/systemd/user/mailpit.service").write_text("[Service]\nExecStart=/old/mailpit\n")
    env = {"HOME": str(root), "WT_TEST_PROJECT_DIR": str(root), "PATH": f"{bin_dir}:/usr/bin:/bin"}
    return ["bash", str(scripts / "wt-mail.sh"), "x"], env


def run_mail(root, *args, extra_env=None, **project):
    cmd, env = mail_project(root, **project)
    proc = subprocess.run([*cmd, *args], capture_output=True, text=True, env={**env, **(extra_env or {})}, timeout=60)
    events = (root / "events").read_text() if (root / "events").exists() else ""
    return proc, events


@case
def without_mailpit_installed_the_envs_mail_stays_blocked_and_the_install_is_named():
    for nix, install in (('{"elements":{"session-browser":{}}}', "nix profile upgrade --refresh session-browser"),
                         ("{}", "nix profile add github:okolovmark/nixodoo-copier-template#session-browser")):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            proc, events = run_mail(root, nix=nix)
            assert proc.returncode == 0 and "Mailpit is not installed" in proc.stderr and install in proc.stderr, proc.stderr
            assert "stays blocked" in proc.stderr and "psql" not in events and "systemctl" not in events, events
            assert not (root / ".worktrees/_env/x/mail_tag").exists()
            assert not (root / ".config/systemd/user/mailpit.service").exists()


@case
def the_first_start_writes_the_machines_mailpit_unit_and_a_later_one_leaves_it():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        # nothing answers on the machine Mailpit's port here: the unit is written, the mail stays blocked
        dead = f"127.0.0.1:{socket_free_port()}"
        proc, events = run_mail(root, binary=True, smtp_default=dead)
        unit = (root / ".config/systemd/user/mailpit.service").read_text()
        assert (f"ExecStart=%h/.nix-profile/libexec/wt-browser/mailpit --listen 127.0.0.1:8025 --smtp {dead} "
                "--database %S/mailpit/mailpit.db --smtp-auth-accept-any --smtp-auth-allow-insecure --tags-username") in unit, unit
        assert "StateDirectory=mailpit" in unit and "WantedBy=default.target" in unit, unit
        assert events.splitlines()[:3] == ["systemctl --user daemon-reload", "systemctl --user enable -q mailpit.service",
                                           "systemctl --user is-active -q mailpit.service"], events
        assert proc.returncode == 0 and f"does not answer on {dead}" in proc.stderr and "psql" not in events
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        # another project wrote it already: kept as it is, started when it is not running
        proc, events = run_mail(root, binary=True, unit=True, active=False, smtp_default=f"127.0.0.1:{socket_free_port()}")
        assert (root / ".config/systemd/user/mailpit.service").read_text() == "[Service]\nExecStart=/old/mailpit\n"
        assert "daemon-reload" not in events and "systemctl --user start mailpit.service" in events, events


@case
def a_mailpit_with_smtp_auth_tags_the_envs_mail_with_its_db():
    for auth, login, line in ((True, "wt_x_110526", 'tag:"wt_x_110526"'), (False, "", "untagged")):
        smtp = FakeSmtp(auth)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = pathlib.Path(tmp)
                # a shared test server's own Mailpit: no unit here
                proc, events = run_mail(root, extra_env={"WT_MAILPIT_SMTP": smtp.address,
                                                         "WT_MAILPIT_URL": "http://mail.example.lan:8025"})
                assert proc.returncode == 0, proc.stdout + proc.stderr
                host, port = smtp.address.split(":")
                assert f"-v host={host} -v port={port} -v login={login}" in events, events
                assert "WHERE active AND name <> 'Mailpit (session)'" in events and "INSERT INTO ir_mail_server" in events
                assert "systemctl" not in events and not (root / ".config/systemd/user/mailpit.service").exists()
                assert (root / ".worktrees/_env/x/mail_tag").read_text() == login
                assert f"MAIL: http://mail.example.lan:8025 ({line}" in proc.stdout, proc.stdout
        finally:
            smtp.close()


@case
def clean_deletes_the_envs_tagged_mail_and_nothing_else():
    mailpit = FakeMailpit()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            cmd, env = mail_project(root)
            env["WT_MAILPIT_URL"] = mailpit.url
            # no tag recorded (blocked or untagged mail): nothing to delete
            assert subprocess.run([*cmd, "--clean"], env=env, capture_output=True).returncode == 0
            (root / ".worktrees/_env/x/mail_tag").write_text("")
            assert subprocess.run([*cmd, "--clean"], env=env, capture_output=True).returncode == 0
            assert mailpit.requests == [], mailpit.requests
            (root / ".worktrees/_env/x/mail_tag").write_text("wt_x_110526")
            assert subprocess.run([*cmd, "--clean"], env=env, capture_output=True).returncode == 0
            assert mailpit.requests == ["DELETE /api/v1/search?query=tag%3A%22wt_x_110526%22"], mailpit.requests
    finally:
        mailpit.close()
    # Mailpit gone: the stop goes on
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        cmd, env = mail_project(root)
        (root / ".worktrees/_env/x/mail_tag").write_text("wt_x_110526")
        proc = subprocess.run([*cmd, "--clean"], capture_output=True, text=True,
                              env={**env, "WT_MAILPIT_URL": f"http://127.0.0.1:{socket_free_port()}"})
        assert proc.returncode == 0 and "stays in Mailpit" in proc.stderr and "Traceback" not in proc.stderr, proc.stderr


CRON_FIXTURE = """
CREATE TEMP TABLE ir_cron (id int PRIMARY KEY, active bool, interval_number int, interval_type varchar,
                           nextcall timestamp);
CREATE TEMP TABLE ir_model_data (model varchar, module varchar, name varchar, res_id int);
INSERT INTO ir_cron VALUES (1, true, 1, 'days', '2026-01-01'), (2, false, 1, 'hours', '2030-01-01'),
                           (3, true, 1, 'hours', '2026-01-01'), (4, false, 5, 'minutes', '2026-01-01');
INSERT INTO ir_model_data VALUES ('ir.cron', 'base', 'autovacuum_job', 1),
                                 ('ir.cron', 'mail', 'ir_cron_mail_scheduler_action', 2),
                                 ('ir.cron', 'acme', 'sync_api', 3), ('ir.cron', 'acme', 'digest', 4);
"""


@case
def the_cron_allow_list_creates_every_new_cron_inactive():
    sql = re.search(r"<<'SQL'\n(.*?\n)SQL\n", CRONS_SRC.read_text(), re.S).group(1)
    psql = ["psql", "-X", "-h", "localhost", "-p", str(BASE["postgres_port"]), "-U", BASE["db_user"], "-d", "postgres"]
    env = {**os.environ, "PGPASSWORD": BASE["db_password"], "PGCONNECT_TIMEOUT": "3"}
    probe = shutil.which("psql") and subprocess.run([*psql, "-c", "SELECT 1"], capture_output=True, text=True, env=env)
    if not probe or probe.returncode:
        raise Skip(f"no PostgreSQL on localhost:{BASE['postgres_port']}")
    # one transaction rolled back: temp tables in place of the session's, and the function and
    # trigger the script makes, gone with it
    checks = """
SELECT 'after', string_agg(id || ':' || active || ':' || interval_number || interval_type, ' ' ORDER BY id) FROM ir_cron;
SELECT 'mail_next_soon', nextcall <= (now() AT TIME ZONE 'UTC') + interval '1 minute' FROM ir_cron WHERE id = 2;
UPDATE ir_cron SET active = true WHERE id IN (3, 4);
INSERT INTO ir_cron VALUES (5, true, 1, 'days', '2026-01-01');
SELECT 'reactivated', string_agg(id || ':' || active, ' ' ORDER BY id) FROM ir_cron;
UPDATE ir_cron SET active = false WHERE id = 1;
UPDATE ir_cron SET active = true WHERE id = 1;
SELECT 'allowed_back', active FROM ir_cron WHERE id = 1;
"""
    proc = subprocess.run([*psql, "-tA", "-F", " ", "-v", "ON_ERROR_STOP=1"],
                          input="BEGIN;\n" + CRON_FIXTURE + sql + checks + "ROLLBACK;\n",
                          capture_output=True, text=True, env=env)
    assert proc.returncode == 0, proc.stderr
    rows = dict(line.split(" ", 1) for line in proc.stdout.splitlines() if " " in line)
    assert rows["after"] == "1:true:1days 2:true:1minutes 3:false:1hours 4:false:5minutes", rows
    assert rows["mail_next_soon"] == "t", rows
    # a module's new cron comes in off; one switched on afterwards (Settings, a test) stays on
    assert rows["reactivated"] == "1:true 2:true 3:true 4:true 5:false", rows
    assert rows["allowed_back"] == "t", rows


@case
def wt_crons_runs_from_the_units_bare_path_and_skips_a_db_not_there_yet():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        scripts, bin_dir = root / "scripts", root / "bin"
        for d in (scripts, bin_dir, root / ".worktrees/_env/x"):
            d.mkdir(parents=True)
        (root / ".worktrees/_env/x/db").write_text("wt_x_110526\n")
        (scripts / "wt-common.sh").write_text(render_script(COMMON_SRC))
        shutil.copy(CRONS_SRC, scripts / "wt-crons.sh")
        sql = root / "sql"
        (bin_dir / "psql").write_text(f'#!/bin/sh\ncase "$*" in *pg_database*) [ -e {root}/db_there ] && echo 1 ;; '
                                      f'*) cat > {sql} ;; esac\n')
        (bin_dir / "psql").chmod(0o755)
        # the unit's environment: its profile on PATH, followed by a literal $PATH
        env = {"HOME": str(root), "WT_TEST_PROJECT_DIR": str(root), "PATH": f"{bin_dir}:$PATH"}
        bash = shutil.which("bash")
        proc = subprocess.run([bash, str(scripts / "wt-crons.sh"), "x"], capture_output=True, text=True, env=env)
        assert proc.returncode == 0 and "no database wt_x_110526 yet" in proc.stdout and not sql.exists(), proc
        (root / "db_there").touch()
        proc = subprocess.run([bash, str(scripts / "wt-crons.sh"), "x"], capture_output=True, text=True, env=env)
        assert proc.returncode == 0 and "wt_x_110526 runs autovacuum and the mail queue" in proc.stdout, proc
        assert "CREATE TRIGGER wt_session_cron_guard" in sql.read_text()


if __name__ == "__main__":
    failed = 0
    for fn in CASES:
        try:
            fn()
            print(f"  ok   {fn.__name__}")
        except Skip as exc:
            print(f"  skip {fn.__name__}: {exc}")
        except AssertionError as exc:
            failed += 1
            print(f"  FAIL {fn.__name__}: {exc}")
    print("PASS" if not failed else f"{failed} FAILED")
    sys.exit(1 if failed else 0)
