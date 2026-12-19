#!/usr/bin/env python3
"""Corpus for worktree-env's wt-demo.py, what `wt-browser.sh record` needs beside the browser.

Run from the repo root: python3 tests/test_wt_demo.py

- prepare: the not-covered lines of the summary card, one case per row of the rule table, and
  the refusals that stop a take before anything is made;
- cast: the odoo shell program, run against a stand-in `env` that keeps users, groups and
  employees in dicts;
- convert and join: the ffmpeg argv for the panes, the voice's cuts and clips, and a part after
  a part of another size or sound;
- voice: the service, with a stand-in sherpa-onnx that writes a WAV.
The record cases (the whole take, stubbed) are in tests/test_wt_start_conf.py.
CI runs this file once per push (the wt-scripts job); it needs nothing beyond Python.
"""

import io
import json
import pathlib
import subprocess
import sys
import tempfile
import types
import urllib.error
import urllib.request
from contextlib import redirect_stdout

TOOL = pathlib.Path("template/.claude/skills/worktree-env/scripts/wt-demo.py")
BLUR = TOOL.with_name("demo-blur-fields.txt")
sys.path.insert(0, str(TOOL.parent))
demo = __import__("wt-demo")

CASES = []


def case(fn):
    CASES.append(fn)
    return fn


def data(cases, steps_cover=(), written=()):
    return {
        "title": "T", "why": "W",
        "cast": [{"role": "Buyer", "name": "Dana Reyes"}],
        "steps": [{"title": "s", "expected": "e", "role": "Buyer", "cases": list(steps_cover)}],
        "cases": cases, "notCovered": list(written),
    }


def lines(cases, steps_cover=(1,), written=()):
    return demo.prepare(data([{"id": 1, "name": "shown", "state": "passed", "kind": "manual"}] + cases,
                             steps_cover, written), [])["notCovered"]


def refused(cases, steps_cover=(1,), written=()):
    try:
        lines(cases, steps_cover, written)
    except demo.Refused as error:
        return str(error)
    raise AssertionError("not refused")


# --- the not-covered rule table, row by row ---

@case
def an_automated_case_with_a_reference_reads_covered_by_an_automated_test():
    got = lines([{"id": 7, "name": "Totals", "state": "passed", "kind": "automated", "reference": "/m:T.test_a"}])
    assert got == [{"what": "Totals", "why": "Covered by an automated test", "reference": "/m:T.test_a"}], got


@case
def an_automated_case_without_a_reference_is_refused():
    message = refused([{"id": 7, "name": "Totals", "state": "passed", "kind": "automated", "reference": "  "}])
    assert "case 7" in message and "no test reference" in message, message


@case
def a_manual_or_kindless_passed_case_reads_tested_by_hand():
    got = lines([{"id": 7, "name": "a", "state": "passed", "kind": "manual"}, {"id": 8, "name": "b", "state": "passed"}])
    assert [g["why"] for g in got] == ["Tested by hand, not shown in this video"] * 2, got


@case
def not_run_waiting_and_failed_cases_read_their_state():
    got = lines([{"id": 7, "name": "a", "state": "not_run", "kind": "manual"},
                 {"id": 8, "name": "b", "state": "waiting"},
                 {"id": 9, "name": "c", "state": "failed", "kind": "manual"}])
    assert [g["why"] for g in got] == ["Not tested", "Not tested yet", "Failed in testing (the task says why)"], got


@case
def a_case_the_judge_passed_or_disputed_reads_so():
    got = lines([{"id": 7, "name": "a", "state": "passed", "kind": "judge"},
                 {"id": 8, "name": "b", "state": "disputed", "kind": "judge"},
                 {"id": 9, "name": "c", "state": "failed", "kind": "judge"}])
    assert [g["why"] for g in got] == ["Checked by the acceptance judge, not shown in this video",
                                       "Set aside: it contradicts a decision (the task says which)",
                                       "Failed in testing (the task says why)"], got


@case
def a_not_applicable_case_is_left_out():
    assert lines([{"id": 7, "name": "a", "state": "not_applicable", "kind": "automated", "reference": ""}]) == []


@case
def an_uncovered_demo_case_is_refused_unless_a_reason_is_written():
    case_7 = {"id": 7, "name": "Approve", "state": "passed", "kind": "demo"}
    message = refused([case_7])
    assert "case 7" in message and "Demo case" in message, message
    got = lines([case_7], written=[{"case": 7, "why": "Shown in another video"}])
    assert got == [{"what": "Approve", "why": "Shown in another video", "reference": ""}], got


@case
def a_written_reason_replaces_the_derived_line_and_an_outside_item_gets_its_own():
    got = lines([{"id": 7, "name": "Upgrade keeps reviews", "state": "passed", "kind": "manual"}],
                written=[{"case": 7, "why": "Checked by the upgrade, not on a screen"},
                         {"what": "The mobile layout", "why": "A separate scenario"}])
    assert got == [{"what": "Upgrade keeps reviews", "why": "Checked by the upgrade, not on a screen", "reference": ""},
                   {"what": "The mobile layout", "why": "A separate scenario", "reference": ""}], got


@case
def a_covered_case_is_not_listed():
    got = lines([{"id": 7, "name": "a", "state": "not_run"}], steps_cover=(1, 7))
    assert got == [], got


@case
def a_written_item_needs_a_why_and_a_case_or_a_what():
    for item, word in (({"case": 7}, 'no "why"'), ({"why": "x"}, 'neither a "case" nor a "what"'),
                       ({"case": 99, "why": "x"}, "case 99, which is not among")):
        message = refused([{"id": 7, "name": "a", "state": "passed"}], written=[item])
        assert word in message, (item, message)


# --- the not-covered cards: a block per reason, one sentence for the voice ---

def cards(cases, steps_cover=(1,), written=()):
    spec = demo.prepare(data([{"id": 1, "name": "shown", "state": "passed", "kind": "manual"}] + cases,
                             steps_cover, written), [])
    return spec["notCoveredSay"], spec["notCoveredCards"]


def judged(n, start=10):
    return [{"id": i, "name": f"case {i}", "state": "passed", "kind": "judge"} for i in range(start, start + n)]


@case
def the_cases_of_one_reason_share_a_block_and_the_voice_counts_them():
    say, got = cards(judged(9))
    assert say == "Not shown in this video: 9 cases checked by the acceptance judge.", say
    assert len(got) == 1 and len(got[0]) == 1, got
    block = got[0][0]
    assert block["why"] == "Checked by the acceptance judge, not shown in this video" and block["count"] == 9, block
    assert [m["what"] for m in block["items"]] == [f"case {i}" for i in range(10, 19)] and not block["continued"], block


@case
def reasons_that_differ_in_case_or_a_final_period_are_one_block_and_the_sentence_names_each():
    written = [{"case": 30, "why": "checked by the acceptance judge, not shown in this video."},
               {"case": 31, "why": "Left for a decision"}]
    say, got = cards(judged(12) + [{"id": 30, "name": "a", "state": "passed"}, {"id": 31, "name": "b", "state": "passed"}],
                     written=written)
    assert say == "Not shown in this video: 13 cases checked by the acceptance judge, 1 left for a decision.", say
    assert [(b["why"], b["count"]) for b in got[0]] == [
        ("Checked by the acceptance judge, not shown in this video", 13), ("Left for a decision", 1)], got


@case
def the_sentence_leaves_out_remarks_in_brackets_and_one_case_is_a_case():
    say, _ = cards([{"id": 7, "name": "a", "state": "failed", "kind": "manual"},
                    {"id": 8, "name": "b", "state": "passed", "kind": "automated", "reference": "/m:T.test_b"}])
    assert say == "Not shown in this video: 1 case failed in testing, 1 covered by an automated test.", say


@case
def an_automated_case_keeps_its_reference_in_its_block():
    _, got = cards([{"id": 8, "name": "Totals", "state": "passed", "kind": "automated", "reference": "/m:T.test_b"}])
    assert got[0][0]["items"] == [{"what": "Totals", "reference": "/m:T.test_b"}], got


@case
def items_outside_the_task_are_counted_apart_in_the_sentence():
    say, got = cards(judged(2), written=[{"what": "The ticket script", "why": "A one-off run with no screen"}])
    assert say == ("Not shown in this video: 2 cases checked by the acceptance judge, "
                   "and 1 more item, listed on screen."), say
    assert [b["cases"] for b in got[0]] == [True, False], got
    say, _ = cards([], written=[{"what": "A", "why": "x"}, {"what": "B", "why": "y"}])
    assert say == "Not shown in this video: 2 items, listed on screen.", say


@case
def a_block_too_long_for_a_card_goes_on_to_the_next_under_its_reason_again():
    written = [{"case": 90, "why": "Not implemented yet"}, {"case": 91, "why": "Shown in another video"}]
    say, got = cards(judged(30) + [{"id": 90, "name": "x", "state": "passed"}, {"id": 91, "name": "y", "state": "passed"}],
                     written=written)
    rows = [sum(1 + len(b["items"]) for b in card) for card in got]
    assert len(got) == 3 and all(r <= demo.CARD_ROWS for r in rows), rows
    names = [m["what"] for card in got for b in card for m in b["items"]]
    assert names == [f"case {i}" for i in range(10, 40)] + ["x", "y"], names
    judge = [b for card in got for b in card if b["why"].startswith("Checked")]
    assert len(judge) == 2 and not judge[0]["continued"] and judge[1]["continued"], judge
    assert all(b["count"] == 30 for b in judge), judge
    assert say == ("Not shown in this video: 30 cases checked by the acceptance judge, 1 not implemented yet, "
                   "1 shown in another video."), say


@case
def nothing_uncovered_makes_no_card_and_no_sentence():
    assert cards([]) == ("", []), cards([])


# --- the rest of prepare ---

@case
def the_cast_gets_reserved_logins_and_the_blur_list_is_the_files_fields():
    with tempfile.TemporaryDirectory() as tmp:
        own = pathlib.Path(tmp) / "own.txt"
        own.write_text("# ours\nx_salary_grade\nemail\nNot A Field\n")
        fields = demo.read_blur([BLUR, own, pathlib.Path(tmp) / "missing.txt"])
    assert fields[0] == "email" and fields.count("email") == 1 and fields[-1] == "x_salary_grade", fields
    assert "Not A Field" not in fields and "address_home_id" in fields and "private_street" in fields, fields
    spec = demo.prepare({**data([{"id": 1, "name": "a", "state": "passed"}], (1,)),
                         "cast": [{"role": "Buyer", "name": "Dana  Reyes-Ortiz"}]}, fields)
    assert spec["cast"][0]["login"] == "dana.reyes.ortiz@env.demo.invalid" and spec["castDomain"] == "env.demo.invalid", spec["cast"]
    assert spec["panes"][0]["login"] == spec["cast"][0]["login"] and spec["blur"] == fields, spec


@case
def the_programs_who_is_the_cast_off_screen_members_too():
    spec = demo.prepare({**data([{"id": 1, "name": "a", "state": "passed"}], (1,)),
                         "cast": [{"role": "Buyer", "name": "Dana Reyes"},
                                  {"role": "Approver", "name": "Lee Park", "screen": False}]}, [])
    assert spec["program"]["participants"] == [{"role": "Buyer", "name": "Dana Reyes"},
                                               {"role": "Approver", "name": "Lee Park"}], spec["program"]
    assert [p["kind"] for p in spec["panes"]] == ["user"], spec["panes"]


@case
def prepare_on_the_command_line_exits_2_with_the_rule():
    with tempfile.TemporaryDirectory() as tmp:
        path = pathlib.Path(tmp) / "d.json"
        path.write_text(json.dumps({"title": "T"}))
        proc = subprocess.run([sys.executable, str(TOOL), "prepare", str(path)], capture_output=True, text=True)
        assert proc.returncode == 2 and '"why"' in proc.stderr and not proc.stdout, proc
        path.write_text("{not json")
        proc = subprocess.run([sys.executable, str(TOOL), "prepare", str(path)], capture_output=True, text=True)
        assert proc.returncode == 2 and "cannot be read" in proc.stderr, proc


# --- the cast's odoo shell program ---

class Record:
    def __init__(self, model, rid, values):
        self.model, self.id, self.values = model, rid, dict(values)

    def write(self, values):
        self.values.update(values)

    def __bool__(self):
        return True


class Model:
    def __init__(self, name, fields):
        self.name, self._fields, self.rows = name, fields, []

    def with_context(self, **_):
        return self

    def search(self, domain, limit=None):
        def match(row):
            return all((row.values.get(field, True if field == "active" else None) == value) == (op == "=")
                       for field, op, value in domain)
        found = [r for r in self.rows if match(r)]
        return found[0] if found else Empty()

    def create(self, values):
        if "x_required" in self._fields and "x_required" not in values:
            raise ValueError("missing required field x_required")
        record = Record(self, 100 + len(self.rows), values)
        self.rows.append(record)
        return record


class Empty:
    def __bool__(self):
        return False


class Groups:
    def __init__(self, ids):
        self.ids = ids

    def __or__(self, other):
        return Groups(self.ids + other.ids)


class Env(dict):
    def __init__(self, models, xmlids):
        super().__init__(models)
        self.xmlids = xmlids
        self.cr = types.SimpleNamespace(commit=lambda: setattr(self, "committed", True),
                                        rollback=lambda: setattr(self, "rolled_back", True))

    def ref(self, xmlid):
        if xmlid not in self.xmlids:
            raise ValueError(f"External ID not found in the system: {xmlid}")
        return Groups([self.xmlids[xmlid]])

    def flush_all(self):
        pass


def run_cast(cast, env):
    out = io.StringIO()
    import os
    os.environ["WT_DEMO_CAST"] = json.dumps(cast)
    try:
        with redirect_stdout(out):
            exec(demo.CAST_PROGRAM, {"env": env})
        code = 0
    except SystemExit as exit_:
        code = exit_.code
    return code, out.getvalue()


@case
def the_cast_program_makes_and_then_updates_users_and_employees():
    users = Model("res.users", {"groups_id": 1, "login": 1})
    employees = Model("hr.employee", {"user_id": 1})
    env = Env({"res.users": users, "hr.employee": employees}, {"base.group_user": 1, "purchase.group_purchase_user": 7})
    cast = [{"role": "Buyer", "name": "Dana Reyes", "login": "dana.reyes@demo.invalid", "groups": ["purchase.group_purchase_user"],
             "employee": True, "employee_values": {"job_title": "Buyer"}},
            {"role": "Approver", "name": "Lee Park", "login": "lee.park@demo.invalid"}]
    code, out = run_cast(cast, env)
    assert code == 0 and getattr(env, "committed", False), out
    logins = json.loads(out.split("WT_DEMO_CAST ", 1)[1])
    assert [(m["role"], m["login"], m["uid"]) for m in logins] == [("Buyer", "dana.reyes@demo.invalid", 100),
                                                                  ("Approver", "lee.park@demo.invalid", 101)], logins
    assert len(logins[0]["password"]) >= 20 and logins[0]["password"] != logins[1]["password"], logins
    dana = users.rows[0]
    assert dana.values["groups_id"] == [(6, 0, [1, 7])] and dana.values["email"] == "dana.reyes@demo.invalid", dana.values
    assert dana.password == logins[0]["password"], "the take's password is set on the user"
    assert employees.rows[0].values == {"name": "Dana Reyes", "user_id": 100, "work_email": "dana.reyes@demo.invalid",
                                        "active": True, "job_title": "Buyer"}, employees.rows[0].values
    # a second take finds them by login: no second user or employee, a new password
    code, out = run_cast(cast, env)
    again = json.loads(out.split("WT_DEMO_CAST ", 1)[1])
    assert code == 0 and len(users.rows) == 2 and len(employees.rows) == 1, (users.rows, employees.rows)
    assert again[0]["password"] != logins[0]["password"], again


@case
def the_cast_program_names_what_stopped_it():
    users = Model("res.users", {"group_ids": 1, "login": 1})
    env = Env({"res.users": users}, {"base.group_user": 1})
    code, out = run_cast([{"role": "Buyer", "name": "Dana Reyes", "login": "d@demo.invalid", "groups": ["purchase.x"]}], env)
    assert code == 1 and getattr(env, "rolled_back", False) and "WT_DEMO_CAST " not in out.replace("WT_DEMO_CAST_ERROR", ""), out
    assert json.loads(out.split("WT_DEMO_CAST_ERROR ", 1)[1]).startswith("Buyer (Dana Reyes): External ID not found"), out
    code, out = run_cast([{"role": "Buyer", "name": "Dana Reyes", "login": "d@demo.invalid", "employee": True}], env)
    assert code == 1 and "employees app is not installed" in out, out
    # a real user of the same name: the member would be mistaken for them
    users.rows.append(Record(users, 50, {"name": "Lee Park", "login": "lpark@example.com", "active": True}))
    code, out = run_cast([{"role": "Approver", "name": "Lee Park", "login": "lee.park@x.demo.invalid"}], env)
    assert code == 1 and "another user of this database is named Lee Park" in out, out
    users.rows[-1].values["active"] = False
    code, out = run_cast([{"role": "Approver", "name": "Lee Park", "login": "lee.park@x.demo.invalid"}], env)
    assert code == 0, out
    # 17.0+ names the field group_ids: the program writes that one
    code, out = run_cast([{"role": "Buyer", "name": "Dana Reyes", "login": "d@demo.invalid"}], env)
    assert code == 0 and users.rows[-1].values["group_ids"] == [(6, 0, [1])], users.rows[-1].values


# --- ffmpeg ---

def spec_of(users, mailbox=False):
    frame, panes = demo.layout(users, mailbox)
    return {"frame": frame, "panes": panes}


@case
def convert_cuts_the_voices_waits_and_lays_each_clip_where_its_line_showed():
    state = {"voice": {"cuts": [[4000, 6500], [1000, 1500], [9000, 9000]],
                       "clips": [{"file": "a.wav", "at": 1500}, {"file": "b.wav", "at": 6500}, {"file": "c.wav", "at": 8000}]}}
    args = demo.convert_args(spec_of(1), state, "out.mp4", ["v.webm"])
    assert [args[i + 1] for i, a in enumerate(args) if a == "-i"] == ["v.webm", "a.wav", "b.wav", "c.wav"], args
    graph = args[args.index("-filter_complex") + 1]
    # the empty cut is dropped; the cuts sorted
    assert "select='not(between(t\\,1.000\\,1.500)+between(t\\,4.000\\,6.500))'" in graph, graph
    # 1.5 s less 0.5 cut; 6.5 s less 3.0; 8 s less 3.0
    for i, delay in enumerate((1000, 3500, 5000)):
        assert f"[{i + 1}:a]aresample=48000,adelay={delay}:all=1[c{i}]" in graph, (delay, graph)
    assert "amix=inputs=3:normalize=0:dropout_transition=0,apad[a]" in graph and args[-1] == "out.mp4", graph
    assert "-shortest" in args and "-an" not in args, args
    silent = demo.convert_args(spec_of(1), None, "out.mp4", ["v.webm"])
    assert "-an" in silent and "select=" not in silent[silent.index("-filter_complex") + 1], silent


@case
def convert_lays_two_panes_side_by_side_and_four_in_the_grid():
    two = demo.convert_args(spec_of(2), None, "o.mp4", ["a.webm", "b.webm"])
    assert "hstack=inputs=2:shortest=1" in two[two.index("-filter_complex") + 1], two
    four = demo.convert_args(spec_of(2, True), None, "o.mp4", ["a", "b", "c", "d"])
    graph = four[four.index("-filter_complex") + 1]
    assert "xstack=inputs=4:layout=0_0|960_0|0_540|960_540:shortest=1" in graph and graph.count("scale=960:540") == 4, graph


@case
def the_layout_of_each_row():
    rows = {(1, False): ("1280x720", ["user"]), (1, True): ("1920x1080", ["user", "mailbox"]),
            (2, False): ("1920x1080", ["user", "user"]), (2, True): ("1920x1080", ["user", "user", "mailbox", "steps"]),
            (3, False): ("1920x1080", ["user", "user", "user", "steps"]),
            (3, True): ("1920x1080", ["user", "user", "user", "mailbox"])}
    for (users, mailbox), (frame, kinds) in rows.items():
        got_frame, panes = demo.layout(users, mailbox)
        assert f"{got_frame['width']}x{got_frame['height']}" == frame and [p["kind"] for p in panes] == kinds, (users, mailbox)
    for users, mailbox in ((0, False), (4, False), (4, True)):
        try:
            demo.layout(users, mailbox)
        except demo.Refused:
            continue
        raise AssertionError((users, mailbox))


FFPROBE = r'''#!{python}
import sys
path = sys.argv[-1]
if "stream=width,height" in sys.argv:
    print(open(path).read().split()[0])
elif "stream=index" in sys.argv:
    print("1" if "sound" in open(path).read() else "")
else:
    print(open(path).read().split()[-1])
'''


@case
def join_copies_alike_parts_and_gives_a_silent_part_silence():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        ffprobe = root / "ffprobe"
        ffprobe.write_text(FFPROBE.replace("{python}", sys.executable))
        ffprobe.chmod(0o755)
        first, part = root / "a.mp4", root / "b.mp4"
        first.write_text("1280x720 silent 12.5")
        part.write_text("1280x720 silent 3")
        args = demo.join_args(str(ffprobe), str(first), str(part), str(root / "o.mp4"))
        assert args[args.index("-f") + 1] == "concat" and args[args.index("-c") + 1] == "copy", args
        assert (root / "o.parts.txt").read_text() == f"file '{first}'\nfile '{part}'\n"
        part.write_text("1920x1080 silent 3")
        args = demo.join_args(str(ffprobe), str(first), str(part), str(root / "o.mp4"))
        graph = args[args.index("-filter_complex") + 1]
        assert graph.count("scale=1920:1080") == 2 and "concat=n=2:v=1:a=0" in graph and "-an" in args, args
        part.write_text("1280x720 sound 3")
        args = demo.join_args(str(ffprobe), str(first), str(part), str(root / "o.mp4"))
        graph = args[args.index("-filter_complex") + 1]
        assert "anullsrc=r=48000:cl=mono,atrim=0:12.500[y0]" in graph and "[1:a]aresample=48000,apad,atrim=0:3.000[y1]" in graph, graph
        assert "scale=1280:720" in graph and "concat=n=2:v=1:a=1[v][o]" in graph and "asplit" not in graph, graph


@case
def the_data_cannot_set_what_makes_a_member_fictional():
    for key, values, word in (("user", {"login": "real.person@example.com"}, "login"),
                              ("user", {"email": "x@example.com", "name": "A Real Name"}, "email, name"),
                              ("employee_values", {"work_email": "x@example.com"}, "work_email")):
        d = data([{"id": 1, "name": "a", "state": "passed"}], (1,))
        d["cast"][0][key] = values
        try:
            demo.prepare(d, [])
        except demo.Refused as error:
            assert word in str(error) and key in str(error), str(error)
            continue
        raise AssertionError((key, values))
    d = data([{"id": 1, "name": "a", "state": "passed"}], (1,))
    d["cast"][0]["employee_values"] = {"job_title": "Buyer"}
    assert demo.prepare(d, [])["cast"][0]["employee_values"] == {"job_title": "Buyer"}


@case
def an_unknown_state_or_kind_is_refused():
    for case_ in ({"id": 7, "name": "a", "state": "Passed"}, {"id": 7, "name": "a", "state": "passed", "kind": "ui"}):
        message = refused([case_])
        assert "case 7" in message and "not_applicable" in message, message


def real_ffmpeg():
    import os
    import shutil
    path = os.environ.get("WT_TEST_FFMPEG") or shutil.which("ffmpeg")
    probe = os.environ.get("WT_TEST_FFPROBE") or shutil.which("ffprobe")
    return (path, probe) if path and probe else (None, None)


@case
def a_real_ffmpeg_runs_every_layout_and_every_join():
    ffmpeg, ffprobe = real_ffmpeg()
    if not ffmpeg:
        print("    (no ffmpeg and ffprobe on PATH: skipped)")
        return
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)

        def run(args):
            proc = subprocess.run([ffmpeg, *args], capture_output=True, text=True)
            assert proc.returncode == 0, (args, proc.stderr[-1500:])

        def pane(name, w, h, seconds=4):
            out = str(root / name)
            run(["-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size={w}x{h}:rate=25:duration={seconds}",
                 "-c:v", "libvpx", "-b:v", "200k", out])
            return out

        clip = str(root / "clip.wav")
        run(["-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=24000:duration=1", clip])
        voiced = {"voice": {"cuts": [[500, 1000]], "clips": [{"file": clip, "at": 1000}, {"file": clip, "at": 2500}]}}
        made = {}
        for users, mailbox in ((1, False), (1, True), (2, True), (3, False)):
            spec = spec_of(users, mailbox)
            videos = [pane(f"p{users}{mailbox}{i}.webm", p["width"], p["height"]) for i, p in enumerate(spec["panes"])]
            for state, tag in ((None, "silent"), (voiced, "voiced")):
                out = str(root / f"{users}{mailbox}-{tag}.mp4")
                run(demo.convert_args(spec, state, out, videos))
                size, sound = demo.probe(ffprobe, out)
                assert size == f"{spec['frame']['width']}x{spec['frame']['height']}" and sound == (tag == "voiced"), (out, size, sound)
                # the cut is gone from the picture: 4 s less 0.5 s
                assert abs(demo.duration(ffprobe, out) - (3.5 if state else 4.0)) < 0.3, demo.duration(ffprobe, out)
                made[(users, mailbox, tag)] = out
        for a, b in (((1, False, "silent"), (1, False, "voiced")), ((1, False, "voiced"), (1, False, "silent")),
                     ((1, False, "voiced"), (2, True, "voiced")), ((1, False, "silent"), (1, True, "silent")),
                     ((1, False, "voiced"), (1, False, "voiced"))):
            out = str(root / "joined.mp4")
            run(demo.join_args(ffprobe, made[a], made[b], out))
            size, sound = demo.probe(ffprobe, out)
            assert sound == ("voiced" in (a[2], b[2])) and size in ("1280x720", "1920x1080"), (a, b, size, sound)


# --- the voice service ---

TTS = r'''#!{python}
import sys, wave
out = next(a.split("=", 1)[1] for a in sys.argv if a.startswith("--output-filename="))
sid = next(a.split("=", 1)[1] for a in sys.argv if a.startswith("--sid="))
if sys.argv[-1] == "fail":
    sys.exit(3)
with wave.open(out, "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(b"\0\0" * 12000 * int(sid))
'''


@case
def the_voice_service_answers_each_line_with_its_clip_and_length():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        (root / "pkg/bin").mkdir(parents=True)
        tts = root / "pkg/bin/sherpa-onnx-offline-tts"
        tts.write_text(TTS.replace("{python}", sys.executable))
        tts.chmod(0o755)
        server = subprocess.Popen([sys.executable, str(TOOL), "voice", str(root / "pkg"), str(root / "clips")],
                                  stdout=subprocess.PIPE, text=True)
        try:
            word, port = server.stdout.readline().split()
            assert word == "PORT", word

            def say(text):
                request = urllib.request.Request(f"http://127.0.0.1:{port}/say", data=json.dumps({"text": text}).encode(),
                                                 headers={"Content-Type": "application/json"}, method="POST")
                try:
                    with urllib.request.urlopen(request, timeout=10) as response:
                        return response.status, json.loads(response.read())
                except urllib.error.HTTPError as error:
                    return error.code, json.loads(error.read())

            status, body = say("Step one. Open the orders.")
            # af_bella is speaker 2: the stand-in writes half a second per speaker id
            assert status == 200 and body == {"file": str(root / "clips/001.wav"), "duration": 1.0}, body
            status, body = say("fail")
            assert status == 500 and "returned non-zero exit status 3" in body["error"], body
            status, body = say("again")
            assert status == 200 and body["file"].endswith("003.wav"), body
        finally:
            server.terminate()
            server.wait(5)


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
