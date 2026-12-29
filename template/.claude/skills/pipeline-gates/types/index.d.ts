export type GateName = 'status' | 'grill' | 'qc'

// how a gate opened (or why the QC gate stays shut), and when; `from`: the session whose run a child
// took the gate from (absent for a gate opened in this run)
export type Gate = { isOpen: boolean; how: string; at: number; from?: string }

// one task of the block a run works through, and where it stands; the agent moves it
export type TaskState = 'pending' | 'active' | 'done'
// `url`: the task's record in the production web client, '' or absent when none was given
export type BlockTask = { key: string; title: string; state: TaskState; at: number; url?: string }

// One pipeline run. The seq fields order what happened: a QC pass counts only when the review and
// the green test run it rests on came after the last code change, and it holds only until the next.
export type Run = {
  task: string
  startedAt: number
  phase: number
  phaseAt: number[]
  status: Gate | null
  grill: Gate | null
  qc: Gate | null
  qcSeq: number
  seq: number
  lastChange: number
  // the code repositories the run changed, each one's state when the gates last looked (its code files
  // changed since its base, with their hashes); the base of every repository a command wrote in or named,
  // its HEAD when the gates first saw it
  codeStates?: Record<string, string>
  codeBases?: Record<string, string>
  lastReview: number
  lastGreen: number
  lastTests: string
  blocked: { what: string; at: number }[]
  // the block of tasks this run works through, one run for all of them (absent in a run stored earlier)
  tasks?: BlockTask[]
  // the grill dialog was declined or went unanswered: it asks again only after the person's next message
  // (absent in a run stored before the dialog existed)
  isAskMuted?: boolean
  // fix rounds: dev work handed out after a review, the seq the last one began at, and the rounds the
  // person granted beyond the first three (absent in a run stored before rounds were counted)
  fixRounds?: number
  roundSeq?: number
  extraRounds?: number
  // the pull request a gh pr create of this run printed (absent until one did), and the session worktrees
  // its pull requests were created in, '*' for one created elsewhere (absent in a run stored earlier)
  pr?: string
  prTops?: string[]
  // a child's run: the mother session whose open status and grill gates it took (absent elsewhere)
  mother?: string
  // a mother's run: when it ended at the hand-off to its children, who take its gates (absent elsewhere)
  handedOffAt?: number
  // the last judge agent that finished: when (a seq), whether its JUDGE: closing line said
  // "blocking: none", and that line (absent until a judge finished)
  lastJudge?: number
  isJudgeClean?: boolean
  judgeLine?: string
  // each judge's spawn seq by its agent id; verdicts of judges whose Agent call has not returned yet;
  // the spawn behind the verdict that last finished
  judgeSpawnOf?: Record<string, number>
  judgePending?: Record<string, { line: string; isAborted: boolean }>
  lastJudgeSpawn?: number
  // a dev agent was spawned in this run: it develops from then on, whatever phase it calls; and the
  // tasks of the block it developed (absent until the first)
  developed?: boolean
  developedTasks?: string[]
  // connector calls that named the holdout scenario store and were refused: the latest few, and
  // how many in all (absent until the first)
  holdoutRefusals?: { what: string; at: number }[]
  holdoutRefusalCount?: number
  // Phase 7 ends a run, and so do the hand-off and the person's /pipeline-gate end; the run stays, to
  // say how it ended
  isDone: boolean
}

declare module 'claude-code' {
  interface PluginState {
    'pipeline-gates': { run: Run | null }
  }
}
