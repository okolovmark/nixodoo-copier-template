#!/usr/bin/env python3
"""What `wt-browser.sh <slug> record` needs beside the browser: the demo's data checked and
laid out, the fictional cast's odoo shell program, the ffmpeg commands that make the mp4, and
the voice service the scenario reaches by fetch. Standard library only.

    wt-demo.py prepare <scenario.json> --env <slug> <blur-file>...  the spec record composes, or exit 2
    wt-demo.py cast                                      the odoo shell program (stdin of shell)
    wt-demo.py convert <spec> <state> <out> <video>...   ffmpeg's argv, one per line
    wt-demo.py join <ffprobe> <first.mp4> <part.mp4> <out>  ffmpeg's argv to append a part
    wt-demo.py voice <tts-dir> <clips-dir>               the voice service; prints PORT <n>

A demo's data lives beside its scenario: <name>.js holds what the users do, <name>.json what
the take is about (the scenario's own reference is demo-scenario.json):

    {
      "title": "...",                      the title card
      "why": "...",                        the program card's one line
      "cast": [{"role": "HR Manager", "name": "Dana Reyes", "groups": ["hr.group_hr_manager"],
                "employee": true, "screen": true, "user": {...}, "employee_values": {...}}],
      "mailbox": false,                    a live pane of the cast's mail
      "steps": [{"title": "...", "expected": "...", "role": "HR Manager", "cases": [7001]}],
      "cases": [{"id": 7001, "name": "...", "state": "passed", "kind": "manual", "reference": ""}],
      "notCovered": [{"case": 7002, "why": "Shown in another video"}, {"what": "...", "why": "..."}]
    }

The cast is fictional, always: record creates its users (and employees) in the session DB
and logs each pane in as its member; no other account is logged into in a take. `cases` are
the task's test cases as the ticket holds them; every case no step covers is listed on the
summary's cards, "Not covered in this video, and why", with its reason by the rules of
not_covered_line, the cases of one reason in one block; the voice reads one sentence of how many
cases each reason holds (not_covered_cards).
"""

import json
import pathlib
import re
import subprocess
import sys
import threading
import wave
from http.server import BaseHTTPRequestHandler, HTTPServer

# Kokoro v1.0's speaker id of the voice the demos speak in: af_bella.
VOICE_SID = 2
# Where a cast member's address lives: under a reserved top-level domain (RFC 2606), so no
# mail to it leaves the machine, one domain per env (<slug>.demo.invalid), so the mailbox pane
# and a check of it read this env's cast only, also on a Mailpit that tags no mail.
CAST_DOMAIN = "demo.invalid"
# What the data may not set on a cast member: it is what makes the member fictional.
RESERVED_USER = {"login", "email", "name", "password", "active", "groups_id", "group_ids", "partner_id"}
RESERVED_EMPLOYEE = {"name", "user_id", "work_email", "active", "work_contact_id", "address_home_id"}
STATES = {"passed", "failed", "not_run", "waiting", "disputed", "not_applicable"}
KINDS = {"judge", "manual", "automated", "demo"}
MAX_USERS = 3

# A frame and its panes, by who is on screen: (users, mailbox) -> (frame, [(kind, x, y, w, h,
# scale)]). A pane is recorded at w x h and drawn at scale in the frame: the 2x2 grid records
# Odoo's desktop layout, 1280x720, and shows it at 960x540.
GRID = [(0, 0), (960, 0), (0, 540), (960, 540)]
LAYOUTS = {
    (1, False): ((1280, 720), ["user"]),
    (1, True): ((1920, 1080), ["user", "mailbox"]),
    (2, False): ((1920, 1080), ["user", "user"]),
    (2, True): ((1920, 1080), ["user", "user", "mailbox", "steps"]),
    (3, False): ((1920, 1080), ["user", "user", "user", "steps"]),
    (3, True): ((1920, 1080), ["user", "user", "user", "mailbox"]),
}

AUTOMATED_LINE = "Covered by an automated test"
# Rows a not-covered card holds: a reason's line or a case's line (a case's is smaller).
CARD_ROWS = 16


class Refused(Exception):
    """The demo's data breaks a rule: record stops before the take (exit 2)."""


def slug(text):
    return re.sub(r"[^a-z0-9]+", ".", text.lower()).strip(".")


def layout(users, mailbox):
    """The frame and its panes for this many users on screen and the mailbox pane or not."""
    if users < 1:
        raise Refused("a take needs a cast member on screen: give the cast one with \"screen\" true")
    if users > MAX_USERS or (users, mailbox) not in LAYOUTS:
        raise Refused(f"{users} users{' and the mailbox' if mailbox else ''} on screen: a take shows up to "
                      f"{MAX_USERS} users and the mailbox; split the rest into --append parts")
    (width, height), kinds = LAYOUTS[(users, mailbox)]
    if len(kinds) == 1:
        spots = [(0, 0, width, height, 1)]
    elif len(kinds) == 2:
        spots = [(0, 0, 960, 1080, 1), (960, 0, 960, 1080, 1)]
    else:
        spots = [(x, y, 1280, 720, 0.75) for x, y in GRID]
    return {"width": width, "height": height}, [
        {"kind": kind, "x": x, "y": y, "width": w, "height": h, "scale": s}
        for kind, (x, y, w, h, s) in zip(kinds, spots)
    ]


def not_covered_line(case):
    """The summary card's line for a test case no step covers: (why, reference), or None when the
    case is left out. Raises Refused where the case needs a reason written by hand."""
    state, kind = case.get("state") or "not_run", case.get("kind") or "manual"
    if state not in STATES or kind not in KINDS:
        raise Refused(f"case {case['id']} has state {state!r} and kind {kind!r}: the ticket's are "
                      f"{', '.join(sorted(STATES))} and {', '.join(sorted(KINDS))}")
    reference = (case.get("reference") or "").strip()
    if state == "not_applicable":
        return None
    if kind == "automated":
        if not reference:
            raise Refused(f"case {case['id']} \"{case.get('name', '')}\" is an automated test with no test "
                          "reference: name the test on the ticket, or show the case in the video")
        if state == "passed":
            return AUTOMATED_LINE, reference
    if kind == "demo" and state not in ("not_run", "waiting", "failed"):
        raise Refused(f"case {case['id']} \"{case.get('name', '')}\" is a Demo case no step covers: cover it, "
                      "or give it a reason in notCovered (a separate scenario, shown in another video)")
    if state == "not_run":
        return "Not tested", ""
    if state == "waiting":
        return "Not tested yet", ""
    if state == "failed":
        return "Failed in testing (the task says why)", ""
    if state == "disputed":
        return "Set aside: it contradicts a decision (the task says which)", ""
    if kind == "judge":
        return "Checked by the acceptance judge, not shown in this video", ""
    return "Tested by hand, not shown in this video", ""


def not_covered(steps, cases, written):
    """Every case no step covers, with its reason: a reason written by hand for the case first,
    else the rules of not_covered_line; then the items written by hand outside the task."""
    found, outside = uncovered(steps, cases, written)
    return found + outside


def uncovered(steps, cases, written):
    """not_covered's lines in two lists: the task's cases, and the items outside the task."""
    covered = {case_id for step in steps for case_id in step.get("cases", [])}
    by_hand = {}
    outside = []
    for item in written:
        if not str(item.get("why", "")).strip():
            raise Refused(f"notCovered item {item} has no \"why\"")
        if "case" in item:
            by_hand[item["case"]] = item["why"]
        elif str(item.get("what", "")).strip():
            outside.append({"what": item["what"], "why": item["why"], "reference": ""})
        else:
            raise Refused(f"notCovered item {item} names neither a \"case\" nor a \"what\"")
    known = {case["id"] for case in cases}
    for case_id in by_hand:
        if case_id not in known:
            raise Refused(f"notCovered names case {case_id}, which is not among \"cases\"")
    lines = []
    for case in cases:
        if case["id"] in covered:
            continue
        if case["id"] in by_hand:
            lines.append({"what": case.get("name", ""), "why": by_hand[case["id"]], "reference": ""})
            continue
        line = not_covered_line(case)
        if line:
            lines.append({"what": case.get("name", ""), "why": line[0], "reference": line[1]})
    return lines, outside


def reason_key(why):
    """Reasons that differ only in case, spaces or a final period are one."""
    return re.sub(r"\s+", " ", why).strip().rstrip(".").strip().casefold()


def by_reason(lines, cases):
    """The lines in one block per reason, in the order each reason first comes."""
    blocks = {}
    for line in lines:
        block = blocks.setdefault(reason_key(line["why"]), {"why": line["why"].strip(), "cases": cases, "items": []})
        block["items"].append({"what": line["what"], "reference": line["reference"]})
    return list(blocks.values())


def spoken_reason(why):
    """A reason as the not-covered sentence reads it, after "Not shown in this video:": without
    that tail of its own, a final period or a remark in brackets, its first letter small."""
    text = re.sub(r",?\s*not shown in this video\s*$", "", why.strip().rstrip("."), flags=re.I)
    text = re.sub(r"\s*\([^)]*\)", "", text).strip() or "not shown"
    if len(text) > 1 and text[0].isupper() and text[1].islower():
        text = text[0].lower() + text[1:]
    return text


def not_covered_cards(found, outside):
    """What the summary says of the cases no step covers: the sentence the voice reads, the count
    of cases per reason ("Not shown in this video: 12 cases checked by the acceptance judge, 1 left
    for a decision."), and the cards, CARD_ROWS rows each (a reason's line, a case's line), every
    block a reason with its count and its cases; a block too long for what is left of a card goes
    on to the next under its reason again, marked continued."""
    blocks = by_reason(found, True) + by_reason(outside, False)
    if not blocks:
        return "", []
    parts = []
    for block in (b for b in blocks if b["cases"]):
        count = len(block["items"])
        noun = "" if parts else (" case" if count == 1 else " cases")
        parts.append(f"{count}{noun} {spoken_reason(block['why'])}")
    more = sum(len(b["items"]) for b in blocks if not b["cases"])
    if more:
        parts.append(f"{'and ' if parts else ''}{more}{' more' if parts else ''} item{'' if more == 1 else 's'}, "
                     "listed on screen")
    cards, card, rows = [], [], 0
    for block in blocks:
        items, first = block["items"], True
        while items:
            room = CARD_ROWS - rows - 1
            if card and room < min(2, len(items)):
                cards.append(card)
                card, rows = [], 0
                continue
            take, items = items[:room], items[room:]
            card.append({"why": block["why"], "count": len(block["items"]), "cases": block["cases"],
                         "continued": not first, "items": take})
            rows, first = rows + 1 + len(take), False
            if items:
                cards.append(card)
                card, rows = [], 0
    if card:
        cards.append(card)
    return f"Not shown in this video: {', '.join(parts)}.", cards


def prepare(data, blur_fields, env_slug="env"):
    """The spec record composes into the take, from the demo's data; raises Refused on a rule."""
    domain = f"{slug(env_slug).replace('.', '-')}.{CAST_DOMAIN}"
    for key in ("title", "why", "cast", "steps", "cases"):
        if key not in data:
            raise Refused(f"the demo's data has no \"{key}\" (the reference is demo-scenario.json)")
    cast = []
    seen = set()
    for member in data["cast"]:
        if not member.get("role") or not member.get("name"):
            raise Refused(f"a cast member needs a \"role\" and a \"name\": {member}")
        login = f"{slug(member['name'])}@{domain}"
        for key, reserved in (("user", RESERVED_USER), ("employee_values", RESERVED_EMPLOYEE)):
            taken = sorted(reserved & set(member.get(key, {})))
            if taken:
                raise Refused(f"the cast member {member['name']} sets {', '.join(taken)} in \"{key}\": "
                              "record sets those, so the member stays fictional")
        if login in seen:
            raise Refused(f"two cast members are named {member['name']}")
        seen.add(login)
        if any(m["role"] == member["role"] for m in cast):
            raise Refused(f"two cast members play {member['role']}: give each a role of its own")
        cast.append({**member, "login": login, "screen": member.get("screen", True) is not False})
    on_screen = [m for m in cast if m["screen"]]
    mailbox = bool(data.get("mailbox"))
    frame, panes = layout(len(on_screen), mailbox)
    users = iter(on_screen)
    for pane in panes:
        if pane["kind"] == "user":
            member = next(users)
            pane["role"], pane["login"] = member["role"], member["login"]
    roles = {m["role"] for m in cast}
    case_ids = [case["id"] for case in data["cases"]]
    if len(set(case_ids)) != len(case_ids):
        raise Refused("a case id is in \"cases\" twice")
    for number, step in enumerate(data["steps"], 1):
        if step.get("role") and step["role"] not in roles:
            raise Refused(f"step {number} is played by {step['role']}, who is not in the cast")
        if data["cases"] and not step.get("cases"):
            raise Refused(f"step {number} \"{step.get('title', '')}\" names no case it covers (\"cases\": [<id>])")
        for case_id in step.get("cases", []):
            if case_id not in case_ids:
                raise Refused(f"step {number} covers case {case_id}, which is not among \"cases\"")
    found, outside = uncovered(data["steps"], data["cases"], data.get("notCovered", []))
    say, cards = not_covered_cards(found, outside)
    return {
        "title": data["title"],
        "program": {
            "why": data["why"],
            "participants": [{"role": m["role"], "name": m["name"]} for m in cast],
            "steps": [{k: v for k, v in step.items() if k in ("title", "expected", "role", "cases")}
                      for step in data["steps"]],
        },
        "cast": cast,
        "frame": frame,
        "panes": panes,
        "mailbox": mailbox,
        "castDomain": domain,
        "notCovered": found + outside,
        "notCoveredSay": say,
        "notCoveredCards": cards,
        "blur": blur_fields,
    }


def read_blur(paths):
    fields = []
    for path in paths:
        path = pathlib.Path(path)
        if not path.is_file():
            continue
        for line in path.read_text().splitlines():
            name = line.split("#", 1)[0].strip()
            if name and re.fullmatch(r"[a-z_][a-z0-9_]*", name) and name not in fields:
                fields.append(name)
    return fields


# The odoo shell program that makes the cast: run as the superuser on the session DB, it creates
# or updates each member's user (and employee), gives it a password of this take, commits, and
# prints the logins on one line. WT_DEMO_CAST holds the cast, as prepare wrote it.
CAST_PROGRAM = r'''
import json, os, secrets
cast = json.loads(os.environ["WT_DEMO_CAST"])
Users = env["res.users"].with_context(active_test=False, no_reset_password=True, mail_create_nolog=True,
                                      mail_create_nosubscribe=True, tracking_disable=True)
groups_field = "group_ids" if "group_ids" in Users._fields else "groups_id"
logins = []
for member in cast:
    try:
        groups = env.ref("base.group_user")
        for xmlid in member.get("groups", []):
            groups |= env.ref(xmlid)
        values = {**member.get("user", {}), "name": member["name"], "login": member["login"],
                  "email": member["login"], "active": True, groups_field: [(6, 0, groups.ids)]}
        # A name someone else here has would be picked for them in a dropdown, or read as theirs.
        namesakes = Users.search([("name", "=", member["name"]), ("login", "!=", member["login"]), ("active", "=", True)])
        if namesakes:
            raise ValueError(f"another user of this database is named {member['name']}: give the member a made-up "
                             "name no one here has")
        user = Users.search([("login", "=", member["login"])], limit=1)
        if user:
            user.write(values)
        else:
            user = Users.create(values)
        password = secrets.token_urlsafe(18)
        user.password = password
        if member.get("employee"):
            if "hr.employee" not in env:
                raise ValueError("the cast asks for an employee and the employees app is not installed")
            Employees = env["hr.employee"].with_context(active_test=False, tracking_disable=True)
            employee = Employees.search([("user_id", "=", user.id)], limit=1)
            employee_values = {**member.get("employee_values", {}), "name": member["name"], "user_id": user.id,
                               "work_email": member["login"], "active": True}
            if employee:
                employee.write(employee_values)
            else:
                Employees.create(employee_values)
        env.flush_all() if hasattr(env, "flush_all") else env["base"].flush()
    except Exception as error:
        env.cr.rollback()
        print("WT_DEMO_CAST_ERROR " + json.dumps(f"{member['role']} ({member['name']}): {error}"))
        raise SystemExit(1)
    logins.append({"role": member["role"], "login": member["login"], "password": password, "uid": user.id})
env.cr.commit()
print("WT_DEMO_CAST " + json.dumps(logins))
'''


def cut_before(at, cuts):
    """How much of the take's first `at` ms the cuts take away."""
    return sum(min(end, at) - start for start, end in cuts if start < at)


def convert_args(spec, state, out, videos):
    """ffmpeg's argv that makes the demo's mp4 from the panes' WebMs: the panes laid out in the
    frame, the voice's waits cut out, the voice's clips laid under the picture."""
    frame, panes = spec["frame"], spec["panes"]
    voice = (state or {}).get("voice") or {}
    cuts = sorted(tuple(c) for c in voice.get("cuts", []) if c[1] > c[0])
    clips = voice.get("clips", [])
    args = ["-hide_banner", "-loglevel", "error", "-y"]
    for video in videos:
        args += ["-i", video]
    for clip in clips:
        args += ["-i", clip["file"]]
    graph = []
    if len(panes) == 1:
        w, h = frame["width"], frame["height"]
        graph.append(f"[0:v]scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1[s]")
    elif len(panes) == 2:
        pane = "scale=960:1080:force_original_aspect_ratio=decrease,pad=960:1080:(ow-iw)/2:(oh-ih)/2,setsar=1"
        graph.append(f"[0:v]{pane}[a];[1:v]{pane}[b];[a][b]hstack=inputs=2:shortest=1[s]")
    else:
        quarter = "scale=960:540:force_original_aspect_ratio=decrease,pad=960:540:(ow-iw)/2:(oh-ih)/2,setsar=1"
        graph.append(";".join(f"[{i}:v]{quarter}[q{i}]" for i in range(len(panes))) + ";"
                     + "".join(f"[q{i}]" for i in range(len(panes)))
                     + f"xstack=inputs={len(panes)}:layout=0_0|960_0|0_540|960_540:shortest=1[s]")
    video = "[s]fps=25"
    if cuts:
        keep = "+".join(f"between(t\\,{start / 1000:.3f}\\,{end / 1000:.3f})" for start, end in cuts)
        video += f",select='not({keep})',setpts=N/25/TB"
    graph.append(f"{video},format=yuv420p[v]")
    if clips:
        for i, clip in enumerate(clips):
            delay = max(0, round(clip["at"] - cut_before(clip["at"], cuts)))
            graph.append(f"[{len(videos) + i}:a]aresample=48000,adelay={delay}:all=1[c{i}]")
        graph.append("".join(f"[c{i}]" for i in range(len(clips)))
                     + f"amix=inputs={len(clips)}:normalize=0:dropout_transition=0,apad[a]")
    args += ["-filter_complex", ";".join(graph), "-map", "[v]"]
    if clips:
        args += ["-map", "[a]", "-c:a", "aac", "-b:a", "128k", "-shortest"]
    else:
        args += ["-an"]
    return args + ["-c:v", "libx264", "-preset", "medium", "-crf", "23", "-movflags", "+faststart", out]


def probe(ffprobe, path):
    """(width x height, whether it has sound) of a video."""
    size = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                           "stream=width,height", "-of", "csv=p=0:s=x", path],
                          capture_output=True, text=True, check=True).stdout.strip()
    sound = subprocess.run([ffprobe, "-v", "error", "-select_streams", "a", "-show_entries",
                            "stream=index", "-of", "csv=p=0", path],
                           capture_output=True, text=True, check=True).stdout.strip()
    return size, bool(sound)


def join_args(ffprobe, first, part, out):
    """ffmpeg's argv that puts a part after the video there: copied when both are of a size and
    both silent or both voiced, else both laid at 1920x1080 (or the size they share) and a silent
    one given silence as long as its picture."""
    (size_a, sound_a), (size_b, sound_b) = probe(ffprobe, first), probe(ffprobe, part)
    base = ["-hide_banner", "-loglevel", "error", "-y"]
    encode = ["-c:v", "libx264", "-preset", "medium", "-crf", "23", "-movflags", "+faststart", out]
    if size_a == size_b and sound_a == sound_b:
        listing = pathlib.Path(out).with_suffix(".parts.txt")
        listing.write_text("".join(f"file '{p}'\n" for p in (first, part)))
        return base + ["-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", "-movflags", "+faststart", out]
    w, h = ("1920", "1080") if "1920x1080" in (size_a, size_b) else size_a.split("x")
    fit = f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=25,format=yuv420p"
    args = base + ["-i", first, "-i", part]
    if not (sound_a or sound_b):
        return args + ["-filter_complex", f"[0:v]{fit}[a];[1:v]{fit}[b];[a][b]concat=n=2:v=1:a=0[v]",
                       "-map", "[v]", "-an"] + encode
    lengths = [duration(ffprobe, p) for p in (first, part)]
    graph = [f"[0:v]{fit}[a]", f"[1:v]{fit}[b]"]
    for i, sound in enumerate((sound_a, sound_b)):
        source = f"[{i}:a]aresample=48000,apad" if sound else "anullsrc=r=48000:cl=mono"
        graph.append(f"{source},atrim=0:{lengths[i]:.3f}[y{i}]")
    graph.append("[a][y0][b][y1]concat=n=2:v=1:a=1[v][o]")
    return (args + ["-filter_complex", ";".join(graph), "-map", "[v]", "-map", "[o]", "-c:a", "aac", "-b:a", "128k"]
            + encode)


def duration(ffprobe, path):
    out = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of",
                          "default=nw=1:nk=1", path], capture_output=True, text=True, check=True).stdout
    return float(out.strip() or 0)


def voice_server(tts_dir, clips_dir):
    """The voice the scenario reaches by fetch: POST /say {"text": "..."} answers {"file":
    <wav>, "duration": <seconds>}, a clip of Kokoro reading the text. One clip at a time."""
    tts = pathlib.Path(tts_dir)
    model = tts / "share/kokoro"
    binary = tts / "bin/sherpa-onnx-offline-tts"
    clips = pathlib.Path(clips_dir)
    clips.mkdir(parents=True, exist_ok=True)
    lock = threading.Lock()
    count = [0]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.path != "/say":
                self.send_error(404)
                return
            try:
                text = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))["text"]
                with lock:
                    count[0] += 1
                    out = clips / f"{count[0]:03d}.wav"
                    subprocess.run([str(binary), f"--kokoro-model={model}/model.onnx",
                                    f"--kokoro-voices={model}/voices.bin", f"--kokoro-tokens={model}/tokens.txt",
                                    f"--kokoro-data-dir={model}/espeak-ng-data",
                                    f"--kokoro-lexicon={model}/lexicon-us-en.txt", "--num-threads=4",
                                    f"--sid={VOICE_SID}", f"--output-filename={out}", str(text)],
                                   check=True, capture_output=True)
                with wave.open(str(out)) as clip:
                    seconds = clip.getnframes() / clip.getframerate()
                body = json.dumps({"file": str(out), "duration": seconds}).encode()
                self.send_response(200)
            except Exception as error:  # the scenario names it in its error
                body = json.dumps({"error": str(error)}).encode()
                self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    print(f"PORT {server.server_address[1]}", flush=True)
    server.serve_forever()


def main(argv):
    command, args = (argv[0], argv[1:]) if argv else ("", [])
    try:
        if command == "prepare":
            env_slug = args.pop(args.index("--env") + 1) if "--env" in args else "env"
            args = [a for a in args if a != "--env"]
            data = json.loads(pathlib.Path(args[0]).read_text())
            print(json.dumps(prepare(data, read_blur(args[1:]), env_slug)))
        elif command == "cast":
            sys.stdout.write(CAST_PROGRAM)
        elif command == "convert":
            spec = json.loads(pathlib.Path(args[0]).read_text())
            state = json.loads(pathlib.Path(args[1]).read_text() or "null")
            print("\n".join(convert_args(spec, state, args[2], args[3:])))
        elif command == "join":
            print("\n".join(join_args(*args)))
        elif command == "voice":
            voice_server(*args)
        else:
            print(__doc__, file=sys.stderr)
            return 2
    except Refused as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    except (ValueError, KeyError, IndexError) as error:
        print(f"ERROR: the demo's data cannot be read: {error!r}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
