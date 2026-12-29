---
state: accepted
date: 2026-12-14
areas: [workflow]
---
# Acceptance is judged apart from the session that develops

Status: accepted (the maintainer, 2026-12-14). **Amended by
[0012](0012-the-judge-runs-last-and-the-ui-scenarios-are-its-own.md)**: the judge runs last in the QC
gate, not in every round; by [0013](0013-an-agent-apart-labels-the-failed-scenarios.md): an
agent labels the failed scenarios, the maintainer only those it is unsure of; and by
[0014](0014-one-question-starts-a-task-and-the-gate-runs-until-nothing-blocks.md): no limit on fix
rounds, and a failed scenario whose fault is not the task's does not block once a High ticket covers it.

The session that steers `dev` used to run a task's test cases and mark them passed, and no gate
read their states: nearly every case came out passed, graded by the session that wrote the code.
Of the bugs later filed against recently delivered work, a few were false passes (a passed case
whose own evidence contradicted it, or one passed on the developer's unit test) and most were
coverage gaps: no case covered the path that broke. The human gates on the pipeline do no acceptance, and the aim is to
take them off, so the verdict must not come from the session it judges.

- **A judge agent.** In the QC gate the session that develops spawns `judge` with a fixed
  prompt: the env's slug and URL, the task keys and the modules of the changed files. It sees no
  diff, no source and no conversation, and pipeline-gates refuses it worktree reads, `git`, `gh`
  and file edits. It runs every case's steps as written on the session env, the UI as the role
  named and the backend by its own shell check, makes the data the steps assume, retries a failed
  UI step once, and never takes the developer's automated test as evidence. Only it records a
  test case's result (kind Judge); a case it cannot run as written is Not run and stops the run
  for the user.
- **Holdout scenarios.** At the end of task reading a `scenario-writer` agent writes up to five
  hidden scenarios per task from the description, the Technical Solution, the confirmed Alignment
  Summary, the visible cases and the bug history of the same modules, and on every bug run one
  library scenario per touched module: the one that would have caught the bug. The judge runs a
  task's scenarios and the library of every changed module, every round. A failed scenario is
  told to the developer in full and becomes a visible case of that task ("from holdout"); a
  library scenario stays hidden for other tasks.
- **Where they live.** In their own models of the production Odoo (`project.holdout.scenario`,
  `project.holdout.result` in project_ai_driven), whose neutralization deletes them from every
  copy of the database, out of the task brief and the chatter. pipeline-gates refuses every Odoo
  call naming them to all but the two agents and records each attempt on the run. The threat is
  an honest developer that reads what its work touches, not one that hunts: the agents share one
  system user and one Odoo login, so no seal on the machine would protect more.
- **Arbiter.** The task's confirmed Alignment Summary and live decision records outrank visible
  cases, which outrank scenarios. A contradicting case or scenario is Disputed, the decision
  quoted, and does not block; a disputed library scenario is archived. The developer may dispute a
  fail once, citing a decision line; a fresh judge rules by the same precedence. No human.
- **Shadow first.** Failed scenarios advise for a few weeks while the maintainer labels each one
  real bug or invented requirement; they block once at least two thirds of at least ten labelled
  failures are real bugs (a system parameter the maintainer sets). Judge fails share the QC gate's
  three fix rounds, and the gate takes a pass only after a judge that finished after the last code
  change with nothing blocking.
- **Measured monthly**: escapes per class, judge-overturned cases per 100, holdout hits, scenario
  precision, disputes, judge cost per run.

Rejected:

- Rules only, with the gate reading the states: no independence.
- A judge of the visible cases alone: cheaper, but it reaches only the false passes, none of the
  coverage gaps.
- The judge as a separate session (every start needs a person's click) or as the review agent
  (it reads the diff).
- The writer as the judge (it would grade its own expectations and lean to what is easy to
  check), or people writing scenarios.
- Scenarios as a flag on the test case (the developer's own reads return them), as memory
  records (task context pulls them in) or in a private repository (on disk, a clone per
  developer).
