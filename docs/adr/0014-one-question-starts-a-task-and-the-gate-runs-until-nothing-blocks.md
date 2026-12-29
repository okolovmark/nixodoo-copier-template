---
state: accepted
date: 2026-12-29
amends: [11, 12]
areas: [workflow]
---
# One question starts a task, and the gate runs until nothing blocks

Status: accepted (the maintainer, 2026-12-29); amends
[0011](0011-acceptance-is-judged-apart-from-the-session-that-develops.md) and
[0012](0012-the-judge-runs-last-and-the-ui-scenarios-are-its-own.md)

The pipeline stopped for the maintainer where the answer was always the same. A task started with a
draft of the Teams status to approve and then a grill gate to confirm. The QC gate stopped after three
fix rounds and asked how to go on. The answer was never to ship with what still blocked.

Failed holdout scenarios met the bar of 0011 to block. Some of them had found faults that other tasks
own, and those would have held up a task that cannot fix them.

- **One question starts a task**: is the grill finished, and do we start. It is the dialog of
  pipeline-gates, which now asks while the Teams status is not sent yet. The press is also the go for
  the status, which follows it with no draft, and for the child sessions of a split run. The status gate
  stays: development waits until the status is sent.
- **No limit on fix rounds.** The run goes on until nothing blocks. pipeline-gates counts the rounds and
  keeps each one in a fresh `dev` agent. Every third round the maintainer gets a progress message
  without a question. A finding that comes back sends the design, not the last patch, to a fresh
  agent for another approach.
- **A failed scenario blocks** once the switch is on. It does not block when both hold: its fault is not
  directly related to the task, and an open ticket at High priority covers it. The judge decides both. It looks
  for an open ticket first, raises one of lower priority, and files one when there is none. When it
  cannot tell whose the fault is, the scenario blocks. pipeline-gates lets the judge change nothing else
  on a task.

Consequences:

- A run can take many rounds and cost what they cost, with nobody asked. The maintainer prefers a longer
  run to a feature with known faults. The progress messages show how it goes, and a run can be stopped
  at any time.
- Tickets appear that nobody asked for one by one. Each is named, with its link, in the judge's report
  and in the run's final summary.
- A scenario that fails on its first run mostly blocks, as nothing shows its fault is older than the
  change. The session can show that in a `Dispute` note.

Rejected:

- The session that develops decides that a fault is not its own, or files the ticket that lifts the
  block: it would grade its own work.
- A question to the maintainer for every such fault: the run waits, and the judge has to run again after
  the answer.
- The status sent before the question: it would announce a task that the maintainer has not agreed to
  start.
- A higher limit in place of none: the same stop, later.
