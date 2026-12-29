---
state: accepted
date: 2026-12-29
amends: [11]
areas: [workflow]
---
# An agent apart labels the failed scenarios

Status: accepted (the maintainer, 2026-12-29); amends
[0011](0011-acceptance-is-judged-apart-from-the-session-that-develops.md)

[0011](0011-acceptance-is-judged-apart-from-the-session-that-develops.md) left it to the maintainer to
label every failed scenario real bug or invented requirement, and those labels decide when failed
scenarios start to block. After the first two weeks of the shadow period none of some fifty had a
label. The maintainer knows neither the scenario nor what the judge saw, so each label asks for the
reading that an agent does better, and no session could help, as the store is closed to it.

- **A `holdout-labeler` agent** reads the failed results without a label, the scenarios, the tasks, the
  decision records and the code, and labels those the sources settle. It took no part in the
  development and gets no opinion with its prompt, which is a fixed template.
- **The maintainer decides the rest.** A result the sources do not settle, or one that depends on what
  the owner wants, comes back as a question with its context. The answer goes into the prompt of a fresh
  labeler.
- **pipeline-gates lets it into the store** as the third agent, from a session that runs no pipeline. It
  writes the label of a result and nothing else in Odoo; its shell only reads.
- The bar stays as 0011 has it, and so does who sets the switch: the maintainer.

Consequences:

- The precision that opens the blocking is an agent's judgement of another agent's scenarios. A trial on
  thirty-two results gave the same label as a second, separate reading in thirty-one, and one question
  to the maintainer.
- The maintainer sees the labels by cause and can change any in Odoo.

Rejected:

- Labels by the maintainer alone: none were set.
- The judge labels what it failed: it would grade its own verdict.
- The session that develops, or any session with the store open to it: the scenarios are hidden from it.
