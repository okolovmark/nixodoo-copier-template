---
state: accepted
date: 2026-12-11
supersedes: [1]
areas: [workflow]
---
# A pipeline run is handed over one way: the child carries it to the end

Status: accepted (the maintainer, 2026-12-11); supersedes
[0001](0001-pipeline-mother-and-child-sessions.md)

[0001](0001-pipeline-mother-and-child-sessions.md) split a run over a mother session (the task,
what kb knows, the grill, the ticket, the brief) and a child session (the env, dev, the QC gate,
docs, the PR), and brought it back to the mother for the PR check, the deploy and the closure. The
split pays: the grill and the ticket work stay out of every dev and QC call. The return trip did not:

- A child's turn-end report or its hand-back did not reach the mother, once for an hour and a half
  and once for three days, and the mother answered from what it had.
- Mother and child filed the same open threads, and asked the user the same questions twice.
- A merge or deploy go relayed from the other session was refused, and the same go typed in both
  raced on one merge and one deploy.
- The mother's own pull requests were refused until its Phase 7, and pipeline-gates carried a path
  that closed one run on another run's QC pass or PR only for this.
- The user deployed from the child anyway.

The return trip is dropped, the split stays where it pays:

- **Run shape.** A run splits when the grill ran, or when independent groups of tickets run in
  parallel, a child per group. One group without a grill runs in one session, Phases 0 to 7, and so
  does every run without a session tool.
- **The mother ends at the hand-off.** It starts its children, ends its pipeline-gates run, writes
  its session record and adds its focused hours to the run's kb task. It stays open only to answer
  the children: it opens no PR and acts on no merge or deploy go, which it points to the child.
- **Questions.** A child asks the mother first. The mother answers from the grill (what it decided,
  the facts, the options, its recommendation) and asks the user nothing. What the grill decided is
  not asked again: the child follows it and names it in its report. What the grill did not cover,
  the child asks the user itself, with the mother's answer, and records on the ticket. When the
  mother cannot be reached, the child asks the user directly and says so.
- **The child carries the rest**: the PR, its review comments and CI, the deploy on the user's
  word, and Phase 7, which closes the ticket with the mother's hours added and offers to archive
  both sessions.
- **pipeline-gates.** A run ends at the hand-off (`hand_off`) only with the status and grill gates
  opened in it and before any development: no code change, no phase past 2, gates not taken from
  another run. Ending a run that developed would leave its PR ungated, so after the hand-off the
  mother's session spawns no `dev` agent, edits no code, opens no PR and starts no run over the
  one its children read, until the user releases it (`/pipeline-gate end`). A child takes the
  gates of a run ended at the hand-off, as of one still in progress. Phase 7 waits for the run's
  own QC pass; the path that closed a run on another run's pass or PR is gone.

## Considered options

- **Keep the return trip and write down a workaround per friction.** Rejected: the frictions came
  back in every split run.
- **One session for every run.** Rejected: it gives up the context split, which pays.
- **Change the skill only, not the gates.** Rejected: the mother's run would stay open with nothing
  left to do, and the closure path would stay for a trip nobody makes.

## Consequences

- The mother no longer looks at the PR before the deploy; the child's QC gate and the deploy
  checks stay. Accepted.
- The child's context grows by the PR fixes, the deploy and Phase 7. Accepted.
- The rollout has no transition: a mother of the earlier scheme still in flight is refused Phase 7
  until the user opens its QC gate by hand (`/pipeline-gate open qc <reason>`). Accepted.
