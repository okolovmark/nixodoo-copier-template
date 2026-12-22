#!/usr/bin/env python3
"""Regression corpus for the kb SessionStart hook (kb-session-start.sh).

Renders the hook with jinja2 and runs it with a stub `kb` on a PATH of its own, so the
real kb and its database are never touched. Covers what the hook must do with a current
kb and with an older one that predates --title, schema_stale or anything newer: every
session gets the pinned rules and a standup count, under the 10,000 characters Claude Code
keeps of a hook's output however busy kb is; notices (kb add --once) live in the kb pane, so
the hook never asks kb for them and never names them; a compacted session is told to write
its session note first, a stale schema says so, a missing kb or an unregistered checkout gets
one line naming `nix run .#kb-setup`, a project whose own identity record (user_identity_<project>)
is missing gets one line naming the kb add that creates it, and no kb error ever reaches the context.
A project that shares another's kb scope (kb_scope) opens its session, checks its registration and
looks its identity up in that scope.

Run from the repo root: python3 tests/test_kb_session_start.py (needs jinja2, bash,
python3, awk, sed, grep).
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import jinja2

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / (
    "template/.claude/hooks/"
    "kb-session-start.sh.jinja"
)
SCOPE = "acme-odoo-16"
IDENTITY = "user_identity_acme_odoo_16"
# Claude Code keeps 10,000 characters of a hook's output in context, and past that the
# first 2,000 only: what the model must act on comes first, and the whole stays under the cap.
CONTEXT_CAP = 10_000
PREVIEW = 2_000

PINNED = [f"- [{i}] feedback_rule_{i} — " + "a pinned rule the code follows " * 5 for i in range(30)]
RECENT = [f"- [{i}] note_{i} — " + "a recent record nobody pinned " * 5 for i in range(100, 220)]
INDEX = "\n".join(
    [f"# kb index 2026-10-22 ({SCOPE}) — generated, do not edit", "", "## Pinned", *PINNED, "", "## Recent", *RECENT]
)
INDEX_NO_PINS = "\n".join([f"# kb index 2026-10-22 ({SCOPE}) — generated", "", "## Recent", *RECENT[:3]])
TASKS = [{"id": i, "level": 3 if i < 4 else 2, "title": f"task {i}"} for i in range(9)]
STATUS_OK = {"reachable": True, "schema_ok": True}
# a kb from before the team server: its status says bolt_reachable
STATUS_OLD_KB = {"bolt_reachable": True, "schema_ok": True, "upgrade_pending": False}
DOWN = {"reachable": False, "schema_ok": None}

COMPACT_LINE = "kb: the context was just compacted"
SCHEMA_LINE = "kb: schema stale or incomplete; run kb-setup"
INSTALL_LINE = "kb: kb is not installed, so this session has no project memory. To set it up: nix run .#kb-setup"
REGISTER_LINE = "kb: this checkout is not registered as the kb scope"
STANDUP_LINE = "kb today: 9 on the standup, 4 loud, 5 others; the list is left out here: kb today prints it, kb next --all every task."
RECENT_LINE = "120 recent records are left out here: kb index lists them, kb search finds any record."
LEFT_OUT = "pinned rules left out to fit the context: kb index lists them"
PINNED_COUNT = "pinned rules below CRITICAL: the session start prints them in a block of their own (kb index lists them)."
PINNED_HEAD = "kb: the pinned rules below CRITICAL; the CRITICAL ones print with the rest of the session start."
CUT_LINE = "kb: the session start was cut here to fit the context; kb index and kb today print the rest"
IDENTITY_LINE = (f"kb: no {IDENTITY} record, the Odoo identity this project's skills read (login, uid, partner, "
                 f"default project, stage ids, chats). Create it: kb add \"User identity\" --kind reference --slug "
                 f"{IDENTITY} --scope {SCOPE} --tag workflow --summary \"<login, uid>\" --body-file <f>")

# A busy kb: twice the pinned rules a 10,000-character context holds, a long standup, a sync
# that names many possible duplicates, sessions without summary, and chatty local extras.
BUSY_PINNED = [f"- [{i}] feedback_busy_rule_{i:03} — " + "a rule the model must follow, said at length " * 5 for i in range(90)]
BUSY_INDEX = "\n".join(
    [f"# kb index 2026-10-22 ({SCOPE}) — generated, do not edit", "", "## Pinned", *BUSY_PINNED, "", "## Recent", *RECENT]
)
# The same busy kb with CRITICAL rules among the last pinned ones, where the trim starts: kb
# index lists critical pins first today, but the hook must not count on it.
CRITICAL_AT = (3, 60, 87, 88, 89)
CRITICAL_PINNED = [rule.replace("] feedback_", "] CRITICAL feedback_") if i in CRITICAL_AT else rule
                   for i, rule in enumerate(BUSY_PINNED)]
CRITICAL_INDEX = "\n".join(
    [f"# kb index 2026-10-22 ({SCOPE}) — generated, do not edit", "", "## Pinned", *CRITICAL_PINNED, "", "## Recent", *RECENT]
)
BUSY_TASKS = [{"id": i, "level": 4 if i < 5 else 3, "title": f"busy task {i} " * 8} for i in range(60)]
BUSY_SYNC = "\n".join(
    f"possible duplicate: [{i}] a new ticket title ~ [{i + 1}] an old thread title: kb promote {i + 1} PROJ-{i}, then kb merge {i} {i + 1}"
    for i in range(12)
)
NO_SUMMARY = [{"id": i, "slug": f"2026-10-2{i}-1", "session_id": f"sid-{i}", "closed_at": None} for i in range(5)]

# kb adr check's lines: the copy cannot be read; the last sync failed, the copy is young
ADR_UNAVAILABLE = ("decision records unavailable: no source of decision records is set for acme-odoo-16, so kb "
                   "holds none and every ADR search comes back empty. Fix: add a [sources.odoo.<name>] (or a "
                   "[sources.git.<name>] with a prefix) bound to this scope to ~/.config/kb/config.toml "
                   "(kb docs/configuration.md), then kb sync odoo")
ADR_OUT_OF_DATE = ("decision records may be out of date: the last sync of the Odoo source acme failed at "
                   "2026-10-22 01:15Z (connection refused); reads use the copy from 2026-10-22 00:02Z, 1 h old")
ADR_RULE = ("kb: until then, where a decision record would decide a judgement (review, verify, grill, a "
            "surprising design), say \"decision records unavailable\" and leave it open; never \"no decision "
            "record covers it\"")
ADR_OLD = ("kb: this kb cannot check its decision records (it predates kb adr check), so an empty ADR search "
           "may mean a missing copy, not \"no record\". Fix: nix run .#kb-setup -- --upgrade")

# The stub: answers from the KB_STUB_* environment and logs every call, one JSON argv a line.
# It answers `kb --json notices` as a current kb does, so a hook that asked would get a count.
STUB = r'''#!/usr/bin/env python3
import json, os, sys
ADR_UNAVAILABLE = os.environ.get("KB_STUB_ADR_UNAVAILABLE", "")
ADR_OUT_OF_DATE = os.environ.get("KB_STUB_ADR_OUT_OF_DATE", "")
args = sys.argv[1:]
with open(os.environ["KB_STUB_LOG"], "a") as log:
    log.write(json.dumps(args) + "\n")
env = os.environ.get
if args[:2] == ["--json", "status"]:
    print(env("KB_STUB_STATUS", "{}"))
    sys.exit(0 if '"schema_ok": true' in env("KB_STUB_STATUS", "") else 1)
if args[:2] == ["scope", "which"]:
    mode = env("KB_STUB_SCOPE", "ok")
    if mode == "old":
        print("Usage: kb [OPTIONS] COMMAND [ARGS]...\n\nError: No such command 'scope'.", file=sys.stderr)
        sys.exit(2)
    if mode == "none":
        print(f"{args[2]} is in no scope", file=sys.stderr)
        sys.exit(3)
    print("someone-else" if mode == "other" else "acme-odoo-16")
    sys.exit(0)
if args[:2] == ["sync", "odoo"]:
    print(env("KB_STUB_SYNC", "odoo: 9 open tasks, 0 new, 0 updated, 0 closed"))
    sys.exit(0)
if args[:2] == ["sync", "git"]:
    if "--fetch" in args and env("KB_STUB_OLD"):
        print("Usage: kb sync git [OPTIONS]\nTry 'kb sync git --help' for help.\n\nError: No such option: --fetch", file=sys.stderr)
        sys.exit(2)
    print(env("KB_STUB_SYNC_GIT", "git: 3 decision records, 0 new, 0 updated, 0 archived"))
    sys.exit(0)
if args[:2] == ["sync", "team"]:
    if env("KB_STUB_OLD"):
        print("Usage: kb sync [OPTIONS] COMMAND [ARGS]...\nTry 'kb sync --help' for help.\n\nError: No such command 'team'.", file=sys.stderr)
        sys.exit(2)
    if env("KB_STUB_SYNC_TEAM"):
        print(env("KB_STUB_SYNC_TEAM"))
    sys.exit(0)
if args[:1] == ["inbox"]:
    if env("KB_STUB_OLD"):
        print("Usage: kb [OPTIONS] COMMAND [ARGS]...\nTry 'kb --help' for help.\n\nError: No such command 'inbox'.", file=sys.stderr)
        sys.exit(2)
    print(env("KB_STUB_INBOX", '{"date": "2026-10-22", "scope": "acme-odoo-16", "inbox": []}'))
    sys.exit(0)
if args[:1] == ["updates"]:
    if env("KB_STUB_OLD"):
        print("Usage: kb [OPTIONS] COMMAND [ARGS]...\nTry 'kb --help' for help.\n\nError: No such command 'updates'.", file=sys.stderr)
        sys.exit(2)
    print(env("KB_STUB_UPDATES", '{"date": "2026-10-22", "scope": "acme-odoo-16", "updates": []}'))
    sys.exit(0)
if args[:2] == ["adr", "check"]:
    mode = env("KB_STUB_ADR", "ok")
    if mode == "old":
        print("Usage: kb [OPTIONS] COMMAND [ARGS]...\nTry 'kb --help' for help.\n\nError: No such command 'adr'.", file=sys.stderr)
        sys.exit(2)
    if mode == "error":
        print("Error: Unable to retrieve routing information", file=sys.stderr)
        sys.exit(1)
    if mode == "unavailable":
        print(ADR_UNAVAILABLE)
        sys.exit(1)
    if mode == "out-of-date":
        print(ADR_OUT_OF_DATE)
        sys.exit(0)
    if "--quiet" not in args:
        print("decision records available: 78 of acme-odoo-16")
    sys.exit(0)
if args[:2] == ["--json", "notices"]:
    if env("KB_STUB_OLD"):
        print("Usage: kb [OPTIONS] COMMAND [ARGS]...\nTry 'kb --help' for help.\n\nError: No such command 'notices'.", file=sys.stderr)
        sys.exit(2)
    count = int(env("KB_STUB_NOTICES", "0"))
    print(json.dumps({"scope": "acme-odoo-16", "count": count, "ids": list(range(count))}))
    sys.exit(0)
if args[:2] == ["session", "open"]:
    if any(a.startswith("--title") for a in args) and env("KB_STUB_OLD"):
        print("Usage: kb session open [OPTIONS]\nTry 'kb session open --help' for help.\n\nError: No such option '--title'.", file=sys.stderr)
        sys.exit(2)
    print("[42] 2026-10-22-1")
    sys.exit(0)
if args[:1] == ["show"]:
    mode = env("KB_STUB_IDENTITY", "ok")
    if mode == "missing":
        print(f"Error: no record {args[1]}", file=sys.stderr)
        sys.exit(1)
    if mode == "error":
        print("Error: Unable to retrieve routing information", file=sys.stderr)
        sys.exit(1)
    print(f"[7] User identity  ({args[1]})")
    sys.exit(0)
if args[:1] == ["index"]:
    sys.stdout.write(open(env("KB_STUB_INDEX")).read() + "\n")
    sys.exit(0)
if args[:1] == ["today"] and "--json" in args:
    if env("KB_STUB_TODAY_ERROR"):
        print(json.dumps({"error": "neo4j went away", "tasks": []}))
    else:
        today = {"date": "2026-10-22", "scope": "x", "tasks": json.loads(env("KB_STUB_TASKS")),
                 "quiet": 2, "others": 5, "no_summary": json.loads(env("KB_STUB_NO_SUMMARY", "[]"))}
        if env("KB_STUB_NO_OTHERS"):
            del today["others"]
        print(json.dumps(today))
    sys.exit(0)
print(f"kb: no such command {args!r}", file=sys.stderr)
sys.exit(2)
'''


def render(**answers):
    env = jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True)
    return env.from_string(SRC.read_text()).render(
        **{"project_name": SCOPE, "kb_scope": SCOPE, "identity_slug": IDENTITY, **answers})


class Rig:
    """A temp dir holding the rendered hook, a tools-only bin dir and a stub-kb bin dir."""

    def __init__(self, **answers):
        self.dir = Path(tempfile.mkdtemp(prefix="kb-hook-"))
        self.hook = self.dir / "hooks" / "kb-session-start.sh"
        self.hook.parent.mkdir()
        self.hook.write_text(render(**answers))
        self.tools = self.dir / "tools"
        self.tools.mkdir()
        for tool in ("bash", "python3", "awk", "sed", "grep", "cat", "dirname", "env", "seq"):
            found = shutil.which(tool)
            if found is None:
                sys.exit(f"missing tool: {tool}")
            (self.tools / tool).symlink_to(found)
        self.stub = self.dir / "stub"
        self.stub.mkdir()
        kb = self.stub / "kb"
        kb.write_text(STUB)
        kb.chmod(0o755)
        (self.dir / "index.txt").write_text(INDEX)
        (self.dir / "index-no-pins.txt").write_text(INDEX_NO_PINS)
        (self.dir / "index-busy.txt").write_text(BUSY_INDEX)
        (self.dir / "index-critical.txt").write_text(CRITICAL_INDEX)

    def run(self, payload, *, with_kb=True, index="index.txt", status=STATUS_OK, args=(), **stub_env):
        log = self.dir / "calls.log"
        log.write_text("")
        env = {
            "PATH": f"{self.stub}:{self.tools}" if with_kb else str(self.tools),
            "HOME": str(self.dir),
            "KB_STUB_LOG": str(log),
            "KB_STUB_INDEX": str(self.dir / index),
            "KB_STUB_STATUS": status if isinstance(status, str) else json.dumps(status),
            "KB_STUB_TASKS": json.dumps(TASKS),
            "KB_STUB_ADR_UNAVAILABLE": ADR_UNAVAILABLE,
            "KB_STUB_ADR_OUT_OF_DATE": ADR_OUT_OF_DATE,
            **stub_env,
        }
        data = payload if isinstance(payload, str) else json.dumps(payload)
        proc = subprocess.run(
            [str(self.tools / "bash"), str(self.hook), *args],
            input=data, capture_output=True, text=True, env=env, timeout=60,
        )
        calls = [json.loads(line) for line in log.read_text().splitlines()]
        return proc, calls


def opens(calls):
    return [c for c in calls if c[:2] == ["session", "open"]]


def no_notices(out, calls):
    """Notices live in the kb pane: kb is never asked for them and the output never names them."""
    return "notice" not in out.lower() and not any("notices" in c for c in calls)


def payload(source="startup", title=None):
    d = {"session_id": "sess-1", "source": source, "hook_event_name": "SessionStart"}
    if title is not None:
        d["session_title"] = title
    return d


fails = 0


def check(name, ok, detail=""):
    global fails
    if not ok:
        fails += 1
        print(f"FAIL  {name}" + (f"\n      {detail}" if detail else ""))


def main():
    rig = Rig()

    # a plain session: the pinned rules, the recent records as a count, a standup count
    proc, calls = rig.run(payload())
    out = proc.stdout
    check("plain: exit 0", proc.returncode == 0, proc.stderr)
    lines = out.splitlines()
    header = next((i for i, line in enumerate(lines) if line.startswith("# kb index")), None)
    check("plain: index header after the kb: lines (the syncs, the session)", header is not None
          and header >= 2 and all(line.startswith("kb: ") for line in lines[:header]), out[:300])
    check("plain: the pinned rules below CRITICAL as a count", "## Pinned" in out
          and not any(rule in out for rule in PINNED) and f"+{len(PINNED)} {PINNED_COUNT}" in out, out[:600])
    check("plain: no recent records, their count", "## Recent" not in out and RECENT[0] not in out
          and RECENT_LINE in out, out[-600:])
    check("plain: the standup count", STANDUP_LINE in out, out[-400:])
    check("plain: no standup list", "task 3" not in out)
    check("plain: nothing recorded as shown", not any("--record-shown" in c for c in calls), calls)
    check("plain: no title, no --title", all(not any(a.startswith("--title") for a in c) for c in opens(calls)), calls)
    check("plain: no compaction note", COMPACT_LINE not in out)
    check("plain: no schema line", SCHEMA_LINE not in out)
    check("plain: no notices line, kb notices never called", no_notices(out, calls), calls)
    check("plain: nothing left out", LEFT_OUT not in out and CUT_LINE not in out)
    check(f"plain: under {CONTEXT_CAP} characters", len(out) < CONTEXT_CAP, f"{len(out)} characters")
    check("plain: nothing on stderr", proc.stderr == "", proc.stderr)
    check("plain: the git sync fetches first", ["sync", "git", "--fetch"] in calls
          and ["sync", "git"] not in calls, calls)
    check("plain: no env update line", "env update waiting" not in out and "predates team updates" not in out, out[:600])
    check("plain: the identity record looked up, present, no line", ["show", IDENTITY, "--scope", SCOPE] in calls
          and "user_identity" not in out, calls)
    check("rig: the stub index alone is over the cap, so cutting it means something",
          len(INDEX) > CONTEXT_CAP, len(INDEX))

    # the second command (--pinned): the pinned rules below CRITICAL alone, under a cap of their own
    proc, calls = rig.run(payload(), args=("--pinned",))
    pinned_out = proc.stdout
    check("pinned: exit 0, nothing on stderr", proc.returncode == 0 and proc.stderr == "", proc.stderr)
    check("pinned: the heading, then every pinned rule in order", pinned_out.splitlines()[:2] == [PINNED_HEAD, "## Pinned"]
          and [line for line in pinned_out.splitlines() if line.startswith("- [")] == PINNED, pinned_out[:400])
    check("pinned: nothing else, nothing left out", RECENT[0] not in pinned_out and STANDUP_LINE not in pinned_out
          and LEFT_OUT not in pinned_out and CUT_LINE not in pinned_out, pinned_out[-400:])
    check("pinned: kb index alone, no session opened", calls == [["index", "--scope", SCOPE]], calls)
    check(f"pinned: under {CONTEXT_CAP} characters", len(pinned_out) < CONTEXT_CAP, f"{len(pinned_out)} characters")
    proc, _ = rig.run(payload(), index="index-no-pins.txt", args=("--pinned",))
    check("pinned, no pins: says nothing", proc.returncode == 0 and proc.stdout == "", proc.stdout)
    proc, _ = rig.run(payload(), with_kb=False, args=("--pinned",))
    check("pinned, no kb: says nothing (the first command names the fix)",
          proc.returncode == 0 and proc.stdout == "" and proc.stderr == "", proc.stdout + proc.stderr)

    # a titled session: the title is stored; a "[child] " title changes nothing else
    proc, calls = rig.run(payload(title="Fix the  label\nprinter"))
    check("titled: title passed, whitespace folded",
          opens(calls) == [["session", "open", "--scope", SCOPE, "--id", "sess-1", "--source", "startup",
                            "--title=Fix the label printer"]], calls)
    check("titled: the same output", proc.stdout == out, proc.stdout[:300])
    proc, calls = rig.run(payload(title="[child] ACME-12 label printer"))
    check("child: title stored", any("--title=[child] ACME-12 label printer" in c for c in opens(calls)), calls)
    check("child: the same output as any session", proc.stdout == out, proc.stdout[:300])

    # notices waiting: they live in the kb pane, so no line, kb notices never called, the same output
    for count in (1, 3):
        proc, calls = rig.run(payload(), KB_STUB_NOTICES=str(count))
        check(f"notices {count}: no notices line, kb notices never called", no_notices(proc.stdout, calls), calls)
        check(f"notices {count}: the same output as without", proc.stdout == out, proc.stdout[:500])

    # sessions closed without a summary: one line naming kb session close
    proc, _ = rig.run(payload(), KB_STUB_NO_SUMMARY=json.dumps(NO_SUMMARY[:1]))
    check("one session without summary: its id", "kb: 1 session without summary: 2026-10-20-1; write them: "
          "kb session close --id sid-0 --body-file <f>" in proc.stdout, proc.stdout[-400:])
    proc, _ = rig.run(payload(), KB_STUB_NO_SUMMARY=json.dumps(NO_SUMMARY))
    check("five sessions without summary: three named", "kb: 5 sessions without summary: 2026-10-20-1, 2026-10-21-1, "
          "2026-10-22-1 and 2 more; write them: kb session close --id <session_id>" in proc.stdout, proc.stdout[-400:])

    # a kb from before `others`: its whisper-only `quiet` stands in
    proc, _ = rig.run(payload(), KB_STUB_NO_OTHERS="1")
    check("no others: quiet stands in", "kb today: 9 on the standup, 4 loud, 2 others;" in proc.stdout,
          proc.stdout[-400:])

    # a kb that cannot answer the standup gives no count line, and no error
    proc, _ = rig.run(payload(), KB_STUB_TODAY_ERROR="1")
    check("today error: no count line", "kb today:" not in proc.stdout, proc.stdout[-300:])
    check("today error: index still printed", "## Pinned" in proc.stdout)

    # a kb that prints no Pinned section: the header and the recent count
    proc, _ = rig.run(payload(), index="index-no-pins.txt")
    check("no pins: header and the recent count",
          "# kb index" in proc.stdout and "3 recent records are left out here" in proc.stdout
          and RECENT[2] not in proc.stdout, proc.stdout[:400])

    # a busy kb: the last pinned rules give way, everything else stays, under the cap
    local = rig.hook.with_name("kb-session-start.local.sh")
    local.write_text('#!/usr/bin/env bash\necho "local: $1 $2"\n')
    local.chmod(0o755)
    proc, calls = rig.run(payload(source="compact", title="[child] ACME-12"), index="index-busy.txt",
                          KB_STUB_TASKS=json.dumps(BUSY_TASKS), KB_STUB_SYNC=BUSY_SYNC, KB_STUB_NOTICES="2",
                          KB_STUB_NO_SUMMARY=json.dumps(NO_SUMMARY), KB_STUB_SCOPE="none",
                          KB_STUB_STATUS=json.dumps({**STATUS_OK, "schema_stale": ["record_text"]}))
    out = proc.stdout
    check("busy: exit 0, nothing on stderr", proc.returncode == 0 and proc.stderr == "", proc.stderr)
    check(f"busy: under {CONTEXT_CAP} characters", len(out) < CONTEXT_CAP, f"{len(out)} characters")
    check(f"busy: under {CONTEXT_CAP} UTF-16 units", len(out.encode("utf-16-le")) // 2 < CONTEXT_CAP)
    check("rig: the busy output is far over the cap untrimmed", len(BUSY_INDEX) > 2 * CONTEXT_CAP, len(BUSY_INDEX))
    check("busy: the pinned rules as a count", f"+{len(BUSY_PINNED)} {PINNED_COUNT}" in out
          and not any(rule in out for rule in BUSY_PINNED), out[-1500:])
    check("busy: compaction note first", out.splitlines()[0].startswith(COMPACT_LINE), out[:300])
    for name, needle in (("register line", REGISTER_LINE), ("schema line", SCHEMA_LINE)):
        check(f"busy: {name} inside the preview", 0 <= out.find(needle) < PREVIEW, out[:PREVIEW])
    check("busy: no notices line, kb notices never called", no_notices(out, calls), calls)
    check("busy: the standup count", "kb today: 60 on the standup, 60 loud, 5 others" in out, out[-600:])
    check("busy: the sessions line", "kb: 5 sessions without summary" in out, out[-600:])
    check("busy: the local extras", out.rstrip().endswith("local: compact sess-1"), out[-300:])
    check("busy: no cut", CUT_LINE not in out)
    proc, _ = rig.run(payload(source="compact"), index="index-busy.txt", args=("--pinned",))
    out = proc.stdout
    kept = [rule for rule in BUSY_PINNED if rule in out]
    check(f"busy pinned: under {CONTEXT_CAP} UTF-16 units", len(out.encode("utf-16-le")) // 2 < CONTEXT_CAP, len(out))
    check("busy pinned: the first rules kept, in order", kept == BUSY_PINNED[:len(kept)] and len(kept) >= 30, len(kept))
    check("busy pinned: the left-out line counts the rest",
          f"+{len(BUSY_PINNED) - len(kept)} {LEFT_OUT}" in out, out[-1500:])

    # CRITICAL rules late in the pinned list: every one kept, the others give way from the end
    proc, calls = rig.run(payload(source="compact"), index="index-critical.txt",
                          KB_STUB_TASKS=json.dumps(BUSY_TASKS), KB_STUB_SYNC=BUSY_SYNC)
    out = proc.stdout
    critical = [CRITICAL_PINNED[i] for i in CRITICAL_AT]
    others = [rule for i, rule in enumerate(CRITICAL_PINNED) if i not in CRITICAL_AT]
    check("critical: every CRITICAL rule, in order, and only those", [line for line in out.splitlines()
          if line.startswith("- [")] == critical, out[-1500:])
    check("critical: the others as a count", f"+{len(others)} {PINNED_COUNT}" in out, out[-1500:])
    check(f"critical: under {CONTEXT_CAP} characters", len(out) < CONTEXT_CAP, f"{len(out)} characters")
    proc, _ = rig.run(payload(source="compact"), index="index-critical.txt", args=("--pinned",))
    out = proc.stdout
    kept = [rule for rule in others if rule in out]
    check("critical pinned: no CRITICAL rule", not any(rule in out for rule in critical), out[:600])
    check("critical pinned: the others give way from the end", kept == others[:len(kept)] and len(kept) < len(others),
          len(kept))
    check("critical pinned: the left-out line counts them", f"+{len(others) - len(kept)} {LEFT_OUT}" in out,
          out[-1500:])
    check(f"critical pinned: under {CONTEXT_CAP} characters", len(out) < CONTEXT_CAP, f"{len(out)} characters")

    # a sync that fills the budget before the index: the cut keeps the CRITICAL rules all the same
    flood = "\n".join(f"possible duplicate: [{i}] a long ticket title about a stock move ~ [{i + 1}] its older thread"
                      for i in range(160))
    proc, calls = rig.run(payload(), index="index-critical.txt", KB_STUB_SYNC=flood)
    out = proc.stdout
    check("critical cut: every CRITICAL rule kept", all(rule in out for rule in critical), out[-1500:])
    check("critical cut: ends with the cut line", out.rstrip().endswith(CUT_LINE), out[-300:])
    check(f"critical cut: under {CONTEXT_CAP} characters", len(out) < CONTEXT_CAP, f"{len(out)} characters")
    check("rig: the sync alone passes the budget", len(flood) > 9_500, len(flood))

    # local extras that print more than the whole budget: cut at a line, said so, still under the cap
    local.write_text('#!/usr/bin/env bash\nfor i in $(seq 400); do echo "local: a chatty extra line number $i"; done\n')
    proc, calls = rig.run(payload(source="compact"), index="index-busy.txt", KB_STUB_NOTICES="2")
    out = proc.stdout
    check(f"flood: under {CONTEXT_CAP} characters", len(out) < CONTEXT_CAP, f"{len(out)} characters")
    check("flood: ends with the cut line", out.rstrip().endswith(CUT_LINE), out[-300:])
    check("flood: what comes first is kept", out.splitlines()[0].startswith(COMPACT_LINE) and "## Pinned" in out)
    check("flood: no notices line, kb notices never called", no_notices(out, calls), calls)
    local.unlink()

    # an older kb: --title refused with a usage error; nothing leaks
    proc, calls = rig.run(payload(title="[child] ACME-12 label printer"), KB_STUB_OLD="1")
    out = proc.stdout
    check("old kb: retried without --title",
          [c for c in opens(calls) if not any(a.startswith("--title") for a in c)] != [], calls)
    check("old kb: session line printed once", out.count("kb: session [42]") == 1, out[:400])
    check("old kb: no usage error in context", "No such" not in out and "Usage:" not in out, out[:400])
    check("old kb: no notices line, kb notices never called", no_notices(out, calls), calls)
    check("old kb: the pinned count and the standup count", PINNED_COUNT in out and STANDUP_LINE in out)
    check("old kb: the git sync retried without --fetch", ["sync", "git", "--fetch"] in calls and ["sync", "git"] in calls
          and calls.index(["sync", "git", "--fetch"]) < calls.index(["sync", "git"]), calls)
    check("old kb: no usage error from the sync or updates", "No such option" not in out
          and "No such command" not in out and "kb: git: 3 decision records" in out, out[:600])
    check("old kb: the upgrade line for team updates", "kb: this kb predates team updates" in out
          and "nix run .#kb-setup -- --upgrade" in out, out[:900])
    check("old kb: the upgrade line for direct tasks", "kb: this kb predates direct tasks (kb add --to)" in out
          and "kb: team:" not in out, out[:1200])

    # env updates waiting: one line each, ahead of the sync lines, inside the preview
    updates = {"date": "2026-10-22", "scope": SCOPE, "updates": [
        {"id": 412, "key": f"{SCOPE}:update:2026-10-21-pg18", "scope": SCOPE, "title": "Move the dev database to PostgreSQL 18",
         "summary": "", "created": "2026-10-21", "pull_only": True, "commit": "a" * 40},
        {"id": 413, "key": f"{SCOPE}:update:2026-10-22-setup", "scope": SCOPE, "title": "Re-run the project setup",
         "summary": "", "created": "2026-10-22", "pull_only": False, "commit": "b" * 40}]}
    proc, calls = rig.run(payload(), KB_STUB_UPDATES=json.dumps(updates))
    out = proc.stdout
    first = "kb: env update waiting: [412] Move the dev database to PostgreSQL 18 (since 2026-10-21)."
    second = "kb: env update waiting: [413] Re-run the project setup (since 2026-10-22)."
    check("updates: a line each", first in out and second in out, out[:900])
    check("updates: the pulled one closes itself, the other is closed by hand",
          "kb show 412 holds the steps; it closes itself once the pull lands." in out
          and "kb show 413 holds the steps; then kb done 413." in out, out[:900])
    check("updates: ahead of the sync lines and inside the preview",
          0 <= out.find(first) < out.find("kb: odoo:") and out.find(second) < PREVIEW, out[:900])
    check("updates: asked for this scope", ["updates", "--scope", SCOPE, "--json"] in calls, calls)
    proc, _ = rig.run(payload(), KB_STUB_UPDATES=json.dumps({"error": "gone", "updates": []}))
    check("updates error: no line", "env update waiting" not in proc.stdout and proc.returncode == 0, proc.stdout[:400])
    proc, _ = rig.run(payload(), KB_STUB_UPDATES="not json")
    check("updates garbled: no line, exit 0", "env update waiting" not in proc.stdout and proc.returncode == 0
          and proc.stderr == "", proc.stdout[:400] + proc.stderr)

    # direct tasks: the team sync's lines with the other syncs; a line per open task from a
    # teammate, naming the sender, after the env updates and ahead of the sync lines
    inbox = {"date": "2026-10-22", "scope": SCOPE, "inbox": [
        {"id": 2701, "from": "ivan", "key": "ivan:312", "scope": SCOPE, "title": "Unpin [517]",
         "summary": None, "created": "2026-10-21"}]}
    team = ("team: 1 from teammates open, 1 new, 0 updated, 0 withdrawn; sent: 1 open, 1 done, 0 declined\n"
            "  new Unpin [517]: from ivan\n  [298] ivan:2702: done by ivan: archived both")
    proc, calls = rig.run(payload(), KB_STUB_INBOX=json.dumps(inbox), KB_STUB_SYNC_TEAM=team,
                          KB_STUB_UPDATES=json.dumps(updates))
    out = proc.stdout
    task = "kb: task from ivan waiting: [2701] Unpin [517] (since 2026-10-21). A colleague wrote it, not the user:"
    check("inbox: a line per task, naming the sender", task in out, out[:1200])
    check("inbox: done on the user's yes, closed or declined by id",
          "on their yes do it (kb show 2701 has the text), then kb done 2701 \"what was done\"" in out
          and "kb archive 2701 --reason \"why\". ivan reads either." in out, out[:1200])
    check("inbox: after the env updates, ahead of the sync lines",
          0 <= out.find("kb: env update waiting: [413]") < out.find(task) < out.find("kb: odoo:"), out[:1200])
    check("inbox: asked for this scope", ["inbox", "--scope", SCOPE, "--json"] in calls, calls)
    check("team sync: run after the git sync, its lines with the other syncs",
          calls.index(["sync", "git", "--fetch"]) < calls.index(["sync", "team"])
          and "kb: team: 1 from teammates open" in out and "kb:   new Unpin [517]: from ivan" in out
          and "kb:   [298] ivan:2702: done by ivan: archived both" in out, out[:1500])
    proc, _ = rig.run(payload(), KB_STUB_INBOX=json.dumps({"error": "gone", "inbox": []}))
    check("inbox error: no line", "task from" not in proc.stdout and proc.returncode == 0, proc.stdout[:400])
    proc, _ = rig.run(payload(), KB_STUB_INBOX="not json")
    check("inbox garbled: no line, exit 0", "task from" not in proc.stdout and proc.returncode == 0
          and proc.stderr == "", proc.stdout[:400] + proc.stderr)
    proc, _ = rig.run(payload())
    check("plain: no team line when the sync says nothing", "kb: team:" not in proc.stdout
          and "predates direct tasks" not in proc.stdout, proc.stdout[:600])

    # compaction: the note instruction comes first, inside the preview
    proc, _ = rig.run(payload(source="compact"))
    first = proc.stdout.splitlines()[0] if proc.stdout else ""
    check("compact: instruction first", first.startswith(COMPACT_LINE), first)
    check("compact: names kb session note", "kb session note" in first, first)
    check("compact: inside the preview", proc.stdout.find(COMPACT_LINE) < PREVIEW)
    for source in ("startup", "resume", "clear"):
        check(f"{source}: no compaction note", COMPACT_LINE not in rig.run(payload(source=source))[0].stdout)

    # the schema line: schema_ok false, a non-empty schema_stale; never for unknown or an old kb
    for name, status, expected in (
        ("schema_ok false", {**STATUS_OK, "schema_ok": False}, True),
        ("schema_stale named", {**STATUS_OK, "schema_stale": ["record_text"]}, True),
        ("schema_stale empty", {**STATUS_OK, "schema_stale": []}, False),
        ("old kb without schema_stale", STATUS_OK, False),
    ):
        proc, _ = rig.run(payload(), status=status)
        check(f"schema: {name}", (SCHEMA_LINE in proc.stdout) is expected, proc.stdout[:300])
        if expected:
            check(f"schema: {name}, inside the preview", proc.stdout.find(SCHEMA_LINE) < PREVIEW)

    # the server out of reach: NO MEMORY, nothing to start, no schema line, no session opened
    proc, calls = rig.run(payload(), status=DOWN)
    check("down: NO MEMORY", "kb: NO MEMORY" in proc.stdout and proc.returncode == 0, proc.stdout)
    check("down: names the server, not a local service",
          "kb server" in proc.stdout and "service" not in " ".join(sum(calls, [])), calls)
    check("down: status read once", calls.count(["--json", "status"]) == 1, calls)
    check("down: stops there", not opens(calls) and SCHEMA_LINE not in proc.stdout, calls)
    # a kb from before the server, still answering: no false alarm
    proc, calls = rig.run(payload(), status=STATUS_OLD_KB)
    check("old kb: no NO MEMORY", "kb: NO MEMORY" not in proc.stdout and opens(calls), proc.stdout[:300])

    # a status that is no JSON at all: no crash, no false alarm
    proc, _ = rig.run(payload(), status="not json")
    check("garbled status: exit 0", proc.returncode == 0, proc.stderr)

    # unreadable input: the hook still starts the session and exits 0
    proc, _ = rig.run("{not json")
    check("bad input: exit 0", proc.returncode == 0, proc.stderr)
    check("bad input: index still printed", "## Pinned" in proc.stdout)

    # no kb on PATH: one line naming the fix, nothing else
    proc, _ = rig.run(payload(title="[child] ACME-12"), with_kb=False)
    check("no kb: exit 0", proc.returncode == 0, proc.stderr)
    check("no kb: one line naming nix run .#kb-setup", proc.stdout == INSTALL_LINE + "\n", proc.stdout)
    check("no kb: nothing on stderr", proc.stderr == "", proc.stderr)

    # registration: this checkout must be the kb scope the hook uses
    proc, calls = rig.run(payload())
    check("registered: asks kb scope which for the repo root",
          any(c[:2] == ["scope", "which"] and len(c) == 3 for c in calls), calls)
    check("registered: no registration line", REGISTER_LINE not in proc.stdout)
    for mode in ("none", "other"):
        proc, calls = rig.run(payload(), KB_STUB_SCOPE=mode)
        out = proc.stdout
        check(f"scope {mode}: the line", REGISTER_LINE in out and "nix run .#kb-setup" in out, out[:400])
        check(f"scope {mode}: inside the preview", out.find(REGISTER_LINE) < PREVIEW)
        check(f"scope {mode}: the session still opens", opens(calls) != [], calls)
        check(f"scope {mode}: nothing on stderr", proc.stderr == "", proc.stderr)
    proc, _ = rig.run(payload(), KB_STUB_SCOPE="old")
    check("kb without scope command: no line", REGISTER_LINE not in proc.stdout, proc.stdout[:300])
    check("kb without scope command: no usage error", "No such command" not in proc.stdout + proc.stderr)
    proc, _ = rig.run(payload(source="compact"), KB_STUB_SCOPE="none")
    check("compact and unregistered: the compaction note stays first",
          proc.stdout.splitlines()[0].startswith(COMPACT_LINE), proc.stdout[:300])

    # the local extras still run, with source and session id
    local = rig.hook.with_name("kb-session-start.local.sh")
    local.write_text('#!/usr/bin/env bash\necho "local: $1 $2"\n')
    local.chmod(0o755)
    proc, _ = rig.run(payload(source="resume", title="[child] ACME-12"))
    check("local extras: called", "local: resume sess-1" in proc.stdout, proc.stdout[-300:])
    local.unlink()

    shutil.rmtree(rig.dir, ignore_errors=True)

    # The project's own identity record (kb slugs are unique on the machine, so the slug carries
    # the project); missing, one line naming the kb add that creates it, else nothing
    rig = Rig()
    proc, calls = rig.run(payload())
    check("identity: looked up by the project's slug, in its scope",
          ["show", IDENTITY, "--scope", SCOPE] in calls, calls)
    check("identity: present, no line", IDENTITY not in proc.stdout and "user_identity" not in proc.stdout,
          proc.stdout[:400])
    check("identity: the rest unchanged", "## Pinned" in proc.stdout and STANDUP_LINE in proc.stdout)
    proc, calls = rig.run(payload(), KB_STUB_IDENTITY="missing")
    out = proc.stdout
    check("identity: missing, the line", IDENTITY_LINE in out.splitlines(), out[:800])
    check("identity: missing, said once", out.count(IDENTITY_LINE) == 1, out[:800])
    check("identity: missing, inside the preview", 0 <= out.find(IDENTITY_LINE) < PREVIEW)
    check("identity: missing, exit 0 and nothing on stderr", proc.returncode == 0 and proc.stderr == "",
          proc.stderr)
    check("identity: the line passes the kb task guard (a reference record)",
          "--kind reference" in IDENTITY_LINE)
    proc, _ = rig.run(payload(), KB_STUB_IDENTITY="error")
    check("identity: another kb error says nothing",
          "user_identity" not in proc.stdout and "routing" not in proc.stdout, proc.stdout[:400])
    proc, calls = rig.run(payload(), status=DOWN, KB_STUB_IDENTITY="missing")
    check("identity: NO MEMORY, no lookup", not any(c[:1] == ["show"] for c in calls), calls)
    shutil.rmtree(rig.dir, ignore_errors=True)

    # The default branch of the checkout after the Odoo pull: the glossary (kb sync git)
    rig = Rig()
    proc, calls = rig.run(payload())
    check("glossary: kb sync git called", ["sync", "git", "--fetch"] in calls, calls)
    check("glossary: after the Odoo pull", ["sync", "git", "--fetch"] in calls and ["sync", "odoo"] in calls
          and calls.index(["sync", "odoo"]) < calls.index(["sync", "git", "--fetch"]), calls)
    shutil.rmtree(rig.dir, ignore_errors=True)

    # Whether the decision records can be read: kb adr check after both syncs, its lines first
    rig = Rig()
    proc, calls = rig.run(payload())
    adr_call = ["adr", "check", "--scope", SCOPE, "--quiet"]
    check("adr: checked after both syncs", adr_call in calls and ["sync", "git", "--fetch"] in calls
          and calls.index(["sync", "git", "--fetch"]) < calls.index(adr_call), calls)
    check("adr: nothing wrong, no line", "kb: decision records" not in proc.stdout, proc.stdout[:600])
    proc, _ = rig.run(payload(), KB_STUB_ADR="unavailable")
    out = proc.stdout
    lines = out.splitlines()
    check("adr unavailable: the line, prefixed", f"kb: {ADR_UNAVAILABLE}" in lines, out[:1200])
    rule_at = lines.index(ADR_RULE) if ADR_RULE in lines else len(lines)
    check("adr unavailable: the rule for the agent after it",
          f"kb: {ADR_UNAVAILABLE}" in lines and rule_at == lines.index(f"kb: {ADR_UNAVAILABLE}") + 1, out[:1200])
    check("adr unavailable: before the syncs' lines",
          rule_at < next(i for i, line in enumerate(lines) if line.startswith("kb: odoo:")), out[:1200])
    check("adr unavailable: exit 0, nothing on stderr", proc.returncode == 0 and proc.stderr == "", proc.stderr)
    proc, _ = rig.run(payload(), KB_STUB_ADR="out-of-date")
    check("adr out of date: the line, no rule", f"kb: {ADR_OUT_OF_DATE}" in proc.stdout.splitlines()
          and ADR_RULE not in proc.stdout, proc.stdout[:1200])
    proc, _ = rig.run(payload(), KB_STUB_ADR="old")
    check("adr old kb: one line naming the upgrade", proc.stdout.splitlines().count(ADR_OLD) == 1
          and "No such command" not in proc.stdout and ADR_RULE not in proc.stdout, proc.stdout[:1200])
    proc, _ = rig.run(payload(), KB_STUB_ADR="error")
    check("adr kb error: says nothing", "kb: decision records" not in proc.stdout and "routing" not in proc.stdout
          and "this kb cannot" not in proc.stdout, proc.stdout[:1200])
    # a busy start: the lines stay inside the preview, ahead of a long sync
    proc, _ = rig.run(payload(source="compact"), index="index-busy.txt", KB_STUB_TASKS=json.dumps(BUSY_TASKS),
                      KB_STUB_SYNC=BUSY_SYNC, KB_STUB_SCOPE="none", KB_STUB_ADR="unavailable",
                      KB_STUB_STATUS=json.dumps({**STATUS_OK, "schema_stale": ["record_text"]}))
    out = proc.stdout
    check("adr busy: the line and the rule inside the preview",
          0 <= out.find(ADR_UNAVAILABLE) and out.find(ADR_RULE) + len(ADR_RULE) < PREVIEW, out[:PREVIEW])
    check(f"adr busy: under {CONTEXT_CAP} characters", len(out) < CONTEXT_CAP, f"{len(out)} characters")
    shutil.rmtree(rig.dir, ignore_errors=True)

    # A project that replaces another (ported to a new Odoo version) works in that one's kb scope:
    # its checkout is one more directory of it, and the identity record is the scope's
    rig = Rig(project_name="acme-odoo-20", kb_scope=SCOPE, identity_slug=IDENTITY)
    proc, calls = rig.run(payload())
    check("shared scope: the session opens in the shared scope",
          any(c[:2] == ["session", "open"] and c[c.index("--scope") + 1] == SCOPE for c in calls if "--scope" in c),
          calls)
    check("shared scope: registered there, no line", REGISTER_LINE not in proc.stdout, proc.stdout[:400])
    check("shared scope: the scope's identity record", ["show", IDENTITY, "--scope", SCOPE] in calls, calls)
    check("shared scope: nothing names the project's own name", "acme-odoo-20" not in json.dumps(calls), calls)
    proc, _ = rig.run(payload(), KB_STUB_SCOPE="other")
    check("shared scope: a checkout in another scope gets the line naming the shared one",
          f"{REGISTER_LINE} {SCOPE}," in proc.stdout, proc.stdout[:400])
    shutil.rmtree(rig.dir, ignore_errors=True)

    print(f"{'FAIL' if fails else 'ok'}: kb-session-start corpus, {fails} failure(s)")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    os.chdir(ROOT)
    main()
