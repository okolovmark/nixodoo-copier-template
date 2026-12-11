"""Rewrite the runner's block of a ticket folder's RUNS.md from the folder's runs/*.log.

Usage: runs_md.py <ticket dir> --prod-db <db> --prod-hosts <host,host> [--run <log>]

RUNS.md opens with its title, then the block prod-run-odoo-script.sh keeps between the
runs:begin and runs:end markers: the production status line, then one row per run the runner
logged (every runs/*.log that opens with a run header), oldest first. The rest of the file
(notes, incidents, a record kept in an older format) is its authors' and stays as it is. A file
without the block gets one under its title; a missing file is created.

The status line changes only for the production run named by --run:
  - an ok commit makes it LIVE, with the date and the script;
  - any other production run keeps a LIVE line and names itself after it, or says "not live";
  - a run elsewhere (a test box) leaves the line alone.
Rebuilding is deterministic, so two people's records of one folder merge by running it again on
either side's file with its own --run.

Standard library only: it runs on the developer machine's python3, outside the project's env.
"""

import argparse
import pathlib
import re
import sys

HEADER = "# prod-run-odoo-script.sh run record"
SEPARATOR = "# ---"
BEGIN = "<!-- runs:begin: prod-run-odoo-script.sh keeps this block from runs/*.log; notes and incidents go below it -->"
END = "<!-- runs:end -->"
BEGIN_RE = re.compile(r"^<!-- runs:begin\b.*-->$")
COLUMNS = ("When (UTC)", "Who", "Host", "Database", "Mode", "Outcome", "Script", "sha1", "Log")
LIVE_RE = re.compile(r"(?<!NOT )\bLIVE\b")
LAST_RUN_RE = re.compile(r"\s*Last production run: .*$")


def read_run(path):
    """The header fields of a runner log, or None for any other file."""
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            if fh.readline().rstrip("\n") != HEADER:
                return None
            run = {"log": path.name}
            for line in fh:
                line = line.rstrip("\n")
                if line == SEPARATOR:
                    break
                m = re.match(r"^# (\w+):\s*(.*)$", line)
                if m:
                    run[m.group(1)] = m.group(2).strip()
    except OSError:
        return None
    return run if all(run.get(f) for f in ("started", "host", "database", "mode", "outcome")) else None


def when(run):
    return run["started"].replace("T", " ").rstrip("Z")


def cell(text):
    return text.replace("|", "\\|").replace("\n", " ")


def table(runs):
    rows = [
        "| " + " | ".join(COLUMNS) + " |",
        "| " + " | ".join("---" for _ in COLUMNS) + " |",
    ]
    for run in runs:
        rows.append(
            "| "
            + " | ".join(
                (
                    cell(when(run)),
                    cell(run.get("who", "")),
                    cell(run["host"]),
                    cell(run["database"]),
                    cell(run["mode"]),
                    cell(run["outcome"]),
                    "`%s`" % cell(run.get("script", "")),
                    "`%s`" % cell(run.get("sha1", "")[:10]),
                    "[log](runs/%s)" % run["log"],
                )
            )
            + " |"
        )
    return rows


def is_production(run, prod_db, prod_hosts):
    return run["database"] == prod_db and run["host"] in prod_hosts


def status_line(previous, run, prod_db):
    """The status line after the production run `run`, given the line before it."""
    head = "**Production (`%s`):**" % prod_db
    at = "%s UTC" % when(run)[:16]
    of = "%s of `%s`, %s" % (run["mode"], run.get("script", ""), run["outcome"])
    if run["mode"] == "commit" and run["outcome"] == "ok":
        return "%s LIVE: last commit %s, %s." % (head, at, of)
    if previous and LIVE_RE.search(previous):
        return "%s Last production run: %s, %s." % (LAST_RUN_RE.sub("", previous).rstrip(), at, of)
    return "%s not live; last production run %s, %s." % (head, at, of)


def split(text):
    """(before the block, the block's lines, after it); the block is None when the file has none."""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if BEGIN_RE.match(line.strip()):
            for j in range(i + 1, len(lines)):
                if lines[j].strip() == END:
                    return lines[:i], lines[i + 1 : j], lines[j + 1 :]
            break
    return lines, None, []


def first_paragraph(block):
    para = []
    for line in block:
        if line.strip():
            para.append(line.strip())
        elif para:
            break
    return " ".join(para)


def rebuild(ticket_dir, prod_db, prod_hosts, run_log=None):
    ticket_dir = pathlib.Path(ticket_dir)
    runs_md = ticket_dir / "RUNS.md"
    runs = [r for r in (read_run(p) for p in sorted((ticket_dir / "runs").glob("*.log"))) if r]
    runs.sort(key=lambda r: (r["started"], r["log"]))

    text = runs_md.read_text(encoding="utf-8") if runs_md.exists() else "# %s runs\n" % ticket_dir.name
    before, block, after = split(text.rstrip("\n"))
    status = first_paragraph(block) if block else ""
    if status.startswith("|"):  # a block that opens with its table has no status line yet
        status = ""
    if run_log:
        run = read_run(pathlib.Path(run_log))
        if run is None:
            sys.exit("runs_md.py: %s is not a runner log" % run_log)
        if is_production(run, prod_db, prod_hosts):
            status = status_line(status, run, prod_db)
    if not status:
        status = "**Production (`%s`):** not run." % prod_db

    new_block = [BEGIN, status]
    if runs:
        new_block += [""] + table(runs)
    new_block.append(END)

    if block is None:
        # no block yet: right under the title (the first "# " line), else at the top
        title = next((i for i, line in enumerate(before) if line.startswith("# ")), None)
        if title is None:
            before, after = [], before
        else:
            before, after = before[: title + 1], before[title + 1 :]
    # one blank line on each side of the block; the authors' lines stay as they are
    while before and not before[-1].strip():
        before.pop()
    while after and not after[0].strip():
        after.pop(0)
    lines = (before + [""] if before else []) + new_block + ([""] + after if after else [])
    runs_md.write_text("\n".join(lines).rstrip("\n") + "\n", encoding="utf-8")
    return runs_md


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("ticket_dir")
    parser.add_argument("--prod-db", required=True)
    parser.add_argument("--prod-hosts", required=True, help="comma-separated ssh aliases of production")
    parser.add_argument("--run", help="the runner log of the run being recorded")
    args = parser.parse_args(argv)
    rebuild(args.ticket_dir, args.prod_db, set(filter(None, args.prod_hosts.split(","))), args.run)


if __name__ == "__main__":
    main()
