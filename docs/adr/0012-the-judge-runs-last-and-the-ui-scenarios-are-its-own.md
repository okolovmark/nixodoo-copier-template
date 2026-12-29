---
state: accepted
date: 2026-12-23
amends: [11]
areas: [workflow]
---
# The judge runs last, and the UI scenarios are its own

Status: accepted (the maintainer, 2026-12-23); amends
[0011](0011-acceptance-is-judged-apart-from-the-session-that-develops.md). **Amended by
[0014](0014-one-question-starts-a-task-and-the-gate-runs-until-nothing-blocks.md)**: fix rounds have no
limit.

[0011](0011-acceptance-is-judged-apart-from-the-session-that-develops.md) put the judge in every
round of the QC gate. It is the longest step of the gate, a full run each time. About one in five
of the recorded runs ended clean and was followed by another judge run on the same work. The
session that develops also clicked through the same UI flows before the judge did, in a context
that every later call re-reads.

- **The judge goes last.** It starts only once the review, the tests and the mutants no longer
  block and the pre-PR checklist is walked, so no fix those ask for comes after it. After a fix
  round the checks run first again, and a fresh judge runs everything once they are clear.
- **The session's own UI check is an opening check.** Every screen the change touches opens as
  the right role and the browser console has no error, so a broken screen does not cost a judge
  run. The UI scenarios are the judge's.
- **The demo is written from the ticket's UI test cases**, no longer from the path the session
  clicked through.

The rest stays as 0011 has it. Every layer stays: review, verify, mutants, judge and holdout
scenarios. So do who records a result and the shared budget of three fix rounds. A QC pass still
needs a judge with nothing blocking since the last code change. pipeline-gates checks that pass as
before; the order lives in the skill.

Consequences:

- A fault only the judge finds shows later, after the review's rounds have used up part of the
  budget. When three rounds are spent the report says whether a judge has run at all.
- A run whose first judge comes after the fixes shows it cleaner code, so the monthly number of
  cases overturned per 100 is not comparable with the months before.

Rejected:

- A judge of the failed cases only after a fix round: a fix breaks what passed.
- A cheaper model for the judge: its miss is a false pass nobody sees.
