import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register, RenderChildren } from 'claude-code'

import type { BlockTask, Gate, GateName, Run, TaskState } from '../types'
import {
  ASK_CONFIRM,
  ASK_HEADER,
  ASK_MECHANICAL,
  ASK_NOT_YET,
  GATE_LABELS,
  JUDGE,
  JUDGE_RESUME_REFUSAL,
  LABELER,
  SCENARIO_WRITER,
  PHASES,
  RESUME_REFUSAL,
  addTasks,
  addressOf,
  askedNote,
  bashCodeWrites,
  changedCodeFiles,
  codeState,
  commandDirs,
  enteredDirs,
  blockLine,
  bump,
  carriesDevelopment,
  caseOps,
  caseRefusal,
  caseRole,
  closedForDev,
  connectorModel,
  agentIdIn,
  bindJudgeSpawn,
  devRefusal,
  enterPhase,
  filePathOf,
  grantRounds,
  grillQuestion,
  handOff,
  handOffBar,
  handedOffRefusal,
  hasDeveloped,
  hasTask,
  holdoutRefusal,
  isActive,
  isAwayGrillAnswer,
  isChildArgs,
  isCodeEdit,
  isCodeRepo,
  isReadOnlyCommand,
  isWorktreeCode,
  localCommitsCarryCode,
  isDocPath,
  isHandedOff,
  isKbKey,
  isMotherRunFor,
  isNewRound,
  isOpen,
  isPrCreate,
  isTestRun,
  labelerSpawnProblem,
  labelerStoreProblem,
  labelerToolProblem,
  judgeOrderRefusal,
  judgePromptFields,
  judgePromptProblem,
  judgePromptRefusal,
  judgeToolProblem,
  judgeToolRefusal,
  judgeWaitsFor,
  markJudgeSpawn,
  mayAskGrill,
  mayReachHoldout,
  moveTasks,
  namesHoldout,
  newRun,
  openGate,
  phaseFileLine,
  prCreateDir,
  prRefusal,
  prUrlIn,
  qcEvidence,
  qcHolds,
  recordJudge,
  recordVerdict,
  roundsLeft,
  roundsLine,
  roundsRefusal,
  startRound,
  takeGates,
  taskCounts,
  taskKeyIn,
  taskKeysIn,
  tasksOf,
  testSummary,
  withBlock,
  withDevelopedTask,
  withHoldoutRefusal,
  withoutStrayTasks,
  writerRefusal,
  writerSpawnProblem,
  writerStoreProblem,
  writerToolProblem,
} from './gates'
import { HAS_STATUS_GATE, ODOO_VERSION, ODOO_WEB_URL, TASK_URL_BASE, TICKET_PREFIXES } from './config'

const PANE = 'pipeline'
const RUNS_KEPT = 20
const GATES: readonly GateName[] = ['status', 'grill', 'qc']
// the person's own input: the prompt box, the desktop bridge, an SDK host; never a plugin or another agent
const PERSON_ORIGINS = new Set(['composer', 'bridge', 'sdk'])
const USAGE = 'usage: /pipeline-gate [status] | open <status|grill|qc|rounds> <reason> | start [TASK-KEY ...] | end'
const TASK_STATES: readonly TaskState[] = ['pending', 'active', 'done']
// a task key as the model is shown one, in this project's first ticket prefix
const SAMPLE_KEY = `${TICKET_PREFIXES[0] ?? 'PROJ'}-1234`

const run = atom({ plugin: 'pipeline-gates', key: 'run' } as const, null)

// the copier answers file at a project's root
const ANSWERS_FILE = '.copier-answers.yml'
let project: string | null = null

// the project root: the nearest folder up from the session's root holding the copier answers file
async function projectDir($: EngineInterface): Promise<string> {
  if (project !== null) return project
  const root = await $.session.root()
  for (let dir = root; dir !== ''; dir = dir.slice(0, dir.lastIndexOf('/'))) {
    if (await $.fs.exists(`${dir}/${ANSWERS_FILE}`)) return (project = dir)
  }
  return (project = root)
}

// git without the optional index lock, which a parallel git write in the same repository would hit
const GIT = ['git', '--no-optional-locks', '-C']
let home: string | null = null

// The code repository a folder is in, its top; null where the folder is none's or the tooling's. A
// folder no repository holds yet is asked again next time: it may be made.
const tops = new Map<string, string>()
async function codeRepoOf($: EngineInterface, folder: string): Promise<string | null> {
  if (folder === '~' || folder.startsWith('~/')) {
    home ??= (await $.process.run(['printenv', 'HOME'], { timeoutMs: 5000 })).stdout.trim() || null
    if (home === null) return null
    folder = `${home}${folder.slice(1)}`
  }
  const known = tops.get(folder)
  if (known !== undefined) return known === '' ? null : known
  const run = await $.process.run([...GIT, folder, 'rev-parse', '--show-toplevel'], { timeoutMs: 5000 })
  if (run.exitCode !== 0) {
    // a folder that exists outside any repository stays there; one not made yet is asked again
    if (run.stderr.includes('not a git repository')) tops.set(folder, '')
    return null
  }
  const top = run.stdout.trim()
  tops.set(folder, isCodeRepo(top) ? top : '')
  return isCodeRepo(top) ? top : null
}

// the commit a repository's code state is measured from: its HEAD when the gates first saw it, so a
// commit of the code changes nothing
async function baseOf($: EngineInterface, top: string): Promise<string | null> {
  const head = await $.process.run([...GIT, top, 'rev-parse', 'HEAD'], { timeoutMs: 5000 })
  // a repository with no commit yet: the empty tree
  return head.exitCode === 0 ? head.stdout.trim() : '4b825dc642cb6eb9a060e54bf8d69288fbee4904'
}

// a repository's code state now against its base, null when git cannot tell
async function codeStateOf($: EngineInterface, top: string, base: string): Promise<string | null> {
  const diff = await $.process.run([...GIT, top, 'diff', '--no-renames', '--ignore-submodules=all', '--name-status', '-z', base], {
    timeoutMs: 10_000,
  })
  const others = await $.process.run([...GIT, top, 'ls-files', '-z', '--others', '--exclude-standard'], { timeoutMs: 10_000 })
  if (diff.exitCode !== 0 || others.exitCode !== 0) return null
  const files = changedCodeFiles(top, diff.stdout, others.stdout)
  const present = files.filter(file => file.exists).map(file => file.path)
  if (present.length === 0) return codeState(files, [])
  const hashes = await $.process.run([...GIT, top, 'hash-object', '--', ...present], { timeoutMs: 10_000 })
  return hashes.exitCode === 0 ? codeState(files, hashes.stdout.split('\n')) : null
}

// a repository's HEAD now, null when git cannot tell
async function headOf($: EngineInterface, top: string): Promise<string | null> {
  const head = await $.process.run([...GIT, top, 'rev-parse', 'HEAD'], { timeoutMs: 5000 })
  return head.exitCode === 0 ? head.stdout.trim() : null
}

// Whether the commits HEAD took going from `from` to `to` carry no code of the run: each is one a remote
// has (a pull, a rebase onto the remote, a record commit pushed), or a local commit that changes no code
// file (a run record not pushed yet). A local merge counts as code, and so does a range git cannot list.
async function takesNoRunCode($: EngineInterface, top: string, from: string, to: string): Promise<boolean> {
  const range = [to, '--not', from, '--remotes']
  const merges = await $.process.run([...GIT, top, 'rev-list', '--merges', ...range], { timeoutMs: 10_000 })
  if (merges.exitCode !== 0) return false
  const files = await $.process.run([...GIT, top, 'log', '--no-merges', '--format=', '--name-only', '-z', ...range], {
    timeoutMs: 10_000,
  })
  return files.exitCode === 0 && !localCommitsCarryCode(top, merges.stdout, files.stdout)
}

// Whether a merge commit is the one git makes of its two parents by itself, with nothing edited in it.
async function isAutomaticMerge($: EngineInterface, top: string, sha: string): Promise<boolean> {
  const made = await $.process.run([...GIT, top, 'merge-tree', '--write-tree', `${sha}^1`, `${sha}^2`], { timeoutMs: 30_000 })
  const kept = await $.process.run([...GIT, top, 'rev-parse', `${sha}^{tree}`], { timeoutMs: 5000 })
  return made.exitCode === 0 && kept.exitCode === 0 && made.stdout.trim() === kept.stdout.trim()
}

// Once the run's pull request is open on a pass that stands, a session worktree may follow the mainline
// with no code of the run in it. Whether going from `from` to `to` did that: `to` is on the mainline (the
// merged work brought down), or, in a worktree no pull request of the run was created in, every commit it
// took is one a remote has, or git's own merge of such commits (the mainline merged in to try the two
// together). In the pull request's own worktree a merge changes what the pull request carries, and counts.
async function followsMainline($: EngineInterface, top: string, from: string, to: string, isPrTop: boolean): Promise<boolean> {
  const landed = await $.process.run([...GIT, top, 'merge-base', '--is-ancestor', to, `refs/remotes/origin/${ODOO_VERSION}`], { timeoutMs: 10_000 })
  if (landed.exitCode === 0) return true
  if (isPrTop) return false
  const range = [to, '--not', from, '--remotes']
  const merges = await $.process.run([...GIT, top, 'rev-list', '--merges', ...range], { timeoutMs: 10_000 })
  const files = await $.process.run([...GIT, top, 'log', '--no-merges', '--format=', '--name-only', '-z', ...range], { timeoutMs: 10_000 })
  if (merges.exitCode !== 0 || files.exitCode !== 0 || localCommitsCarryCode(top, '', files.stdout)) return false
  for (const sha of merges.stdout.split('\n').filter(line => line !== '')) {
    if (!(await isAutomaticMerge($, top, sha))) return false
  }
  return true
}

async function codeStatesOf($: EngineInterface, bases: Record<string, string>): Promise<Record<string, string>> {
  const states: Record<string, string> = {}
  for (const [top, base] of Object.entries(bases)) {
    const state = await codeStateOf($, top, base)
    if (state !== null) states[top] = state
  }
  return states
}

// The bases of the repositories given, those the run has kept and the new ones from their HEAD now.
async function basesOf($: EngineInterface, current: Run, repos: readonly string[]): Promise<Record<string, string>> {
  const bases: Record<string, string> = {}
  for (const top of repos) {
    const base = current.codeBases?.[top] ?? (await baseOf($, top))
    if (base !== null) bases[top] = base
  }
  return bases
}

// A code change seen in the repositories' state: it voids the QC pass, as an edit does, and one made
// while the dev gates are closed is kept as a block.
function withCodeChange(run: Run, at: number): Run {
  const [next, seq] = bump(withDevelopedTask(run))
  const changed = { ...next, lastChange: seq }
  return closedForDev(run).length > 0 ? withBlock(changed, 'code changed through the shell while the gates were closed', at) : changed
}

// A judge prompt that is the template names an env of this project, that env's own URL (as wt-start
// prints it from the database and port it recorded) and modules of that env's farm.
async function judgeEnvProblem($: EngineInterface, prompt: string): Promise<string> {
  const { slug, url, modules } = judgePromptFields(prompt)
  const env = `${await projectDir($)}/.worktrees/_env/${slug}`
  if (!(await $.fs.exists(`${env}/odoo.conf`))) return `line 2 names no env of this project (.worktrees/_env/${slug})`
  const recorded = async (name: string) => (await $.fs.read(`${env}/${name}`).catch(() => '')).trim()
  const [db, port] = [await recorded('db'), await recorded('port')]
  // wt-start prints http://<db>.<WT_HOST_SUFFIX>:<port>/web, the suffix localhost unless the .env names one
  const dotenv = await $.fs.read(`${await projectDir($)}/.env`).catch(() => '')
  const suffix = /^WT_HOST_SUFFIX=["']?([^"'\s]+)/m.exec(dotenv)?.[1] ?? 'localhost'
  const envUrl = `http://${db}.${suffix}:${port}/web`
  if (db === '' || port === '' || url.replace(/^https:/, 'http:').replace(/\/$/, '') !== envUrl) {
    return `line 3 is not that env's URL (${db !== '' && port !== '' ? envUrl : 'its db or port file is missing'})`
  }
  for (const name of modules) {
    if (!(await $.fs.exists(`${env}/data/addons/${ODOO_VERSION}/${name}/__manifest__.py`))) return `line 5 names ${name}, no module of that env`
  }
  return ''
}

// subagent id -> its type (dev, review, documenter, ...), from $.agent.list()
const agentTypes = new Map<string, string>()

async function agentType($: EngineInterface, agentId: string): Promise<string> {
  if (!agentTypes.has(agentId)) {
    for (const agent of await $.agent.list()) agentTypes.set(agent.id, agent.type)
  }
  return agentTypes.get(agentId) ?? ''
}

// the type of the agent SendMessage addresses, by its id or its name
async function addresseeType($: EngineInterface, to: unknown): Promise<string> {
  const address = addressOf(to)
  if (address === '') return ''
  const agent = (await $.agent.list()).find(each => each.id === address || each.name === address)
  return agent?.type ?? ''
}

async function save($: EngineInterface, next: Run | null): Promise<void> {
  await update($, run, () => next)
  await $.store.set(`run:${await $.session.id()}`, next)
}

// applied to the run as it is when the change lands: two calls at once lose neither
async function change($: EngineInterface, apply: (current: Run) => Run): Promise<void> {
  await changeAny($, current => (isActive(current) ? apply(current) : current))
}

// the same for the session's run whatever its state, ended or handed off included
async function changeAny($: EngineInterface, apply: (current: Run) => Run): Promise<void> {
  let changed: Run | null = null
  await update($, run, current => {
    changed = current === null ? null : apply(current)
    return changed
  })
  if (changed !== null) await $.store.set(`run:${await $.session.id()}`, changed)
}

// A run for another task is a new run with its gates closed again: an earlier run left open (stopped
// halfway, never ended) must not lend its open gates to the next one. A block is one run: a task of the
// block keeps it, and `block` (the keys a pipeline started with) joins it. A run handed off stays: the
// store keeps one run per session, and its children take their gates from it.
async function start($: EngineInterface, task: string, block: readonly string[] = []): Promise<void> {
  const current = await read($, run)
  if (isHandedOff(current)) return
  const now = await $.clock.now()
  if (isActive(current) && (task === '' || current.task === '' || task === current.task || hasTask(current, task))) {
    const named = task !== '' && current.task === '' ? { ...current, task } : current
    const joined = addTasks(named, block, now, ODOO_WEB_URL)
    if (joined !== current) await save($, joined)
    return
  }
  const fresh = newRun(task, now, HAS_STATUS_GATE)
  await save($, addTasks(carriesDevelopment(current) ? { ...fresh, developed: true } : fresh, block, now, ODOO_WEB_URL))
  void $.ui.open({ id: PANE, title: 'pipeline' })
}

// The runs of the other sessions, newest first: the store holds every session's run under run:<id>.
async function otherRuns($: EngineInterface): Promise<{ id: string; run: Run }[]> {
  const mine = `run:${await $.session.id()}`
  const found: { id: string; run: Run }[] = []
  for (const key of await $.store.keys()) {
    if (!key.startsWith('run:') || key === mine) continue
    const other = (await $.store.get(key)) as Run | null | undefined
    if (other !== null && other !== undefined) found.push({ id: key.slice('run:'.length), run: other })
  }
  return found.sort((a, b) => b.run.startedAt - a.run.startedAt)
}

// A child session takes the gates the person opened in its mother: the newest run of another session
// that works on `task` with the Teams status and the grill both opened there.
async function adoptMother($: EngineInterface, task: string): Promise<boolean> {
  const current = await read($, run)
  if (!isActive(current) || task === '' || closedForDev(current).length === 0) return false
  const mother = (await otherRuns($)).find(other => isMotherRunFor(other.run, task))
  if (mother === undefined) return false
  await save($, takeGates(current, mother.run, mother.id, await $.clock.now()))
  return true
}

// The pipeline skill loaded with `args`, typed as /pipeline or called through the Skill tool: its task
// keys start or join the run, and a child takes its mother's gates.
async function startPipeline($: EngineInterface, args: string): Promise<void> {
  const keys = taskKeysIn(args)
  await start($, keys[0] ?? '', keys)
  if (isChildArgs(args)) {
    for (const key of keys) if (await adoptMother($, key)) break
  }
}

async function restore($: EngineInterface): Promise<void> {
  const saved = await $.store.get(`run:${await $.session.id()}`)
  if (saved !== undefined && saved !== null) await update($, run, () => withoutStrayTasks(saved as Run))
  const keys = (await $.store.keys()).filter(key => key.startsWith('run:'))
  for (const key of keys.slice(0, Math.max(0, keys.length - RUNS_KEPT))) await $.store.delete(key)
}

// the whole output of a Bash call: inline, or the file a large one was persisted to
async function bashOutput($: EngineInterface, result: unknown, text: string | undefined): Promise<string> {
  const record = (result ?? {}) as { stdout?: string; stderr?: string; persistedOutputPath?: string }
  if (typeof record.persistedOutputPath === 'string') {
    try {
      return await $.fs.read(record.persistedOutputPath)
    } catch {
      // fall through to what the record holds inline
    }
  }
  return `${record.stdout ?? ''}\n${record.stderr ?? ''}\n${text ?? ''}`
}

async function confirmGrill($: EngineInterface, how: string): Promise<void> {
  const at = await $.clock.now()
  await change($, current => openGate(current, 'grill', how, at))
  $.ui.toast(`pipeline-gates: grill gate open (${how})`)
}

// a block task's link: the record URL it was given, else its key's /tasks/<key> (a kb task has none)
function taskLink(task: BlockTask): string {
  if (task.url !== undefined && task.url !== '') return task.url
  return isKbKey(task.key) ? '' : `${TASK_URL_BASE}${task.key}`
}

// one grill dialog at a time: a call blocked while it is open waits for the same answer
let asking: Promise<string> | null = null

// The grill gate waits on the person. They get a push (on the phone through Remote Control; the engine
// skips it while they are at the screen) and the engine's own question dialog, which every surface draws,
// the phone included. Only a press on Confirm or Mechanical opens the gate; Not yet, a dismissal, a dialog
// that resolved itself while they were away and text typed under Other leave it shut and mute the dialog
// until the person's next message.
async function askGrill($: EngineInterface, current: Run, what: string): Promise<string> {
  const task = current.task || 'pipeline'
  try {
    await $.tool.call({ tool: 'PushNotification', message: `${task}: ${what} waits on your grill confirm`, status: 'proactive' })
  } catch {
    // notifications off or nowhere to send them: the dialog still asks
  }
  let answer = ''
  try {
    const options = [ASK_CONFIRM, ASK_MECHANICAL, ASK_NOT_YET]
    answer = (await $.ui.ask(grillQuestion(task, what), { header: ASK_HEADER, options })).trim()
  } catch {
    // dismissed, or a run with no one to ask
  }
  if (answer === ASK_CONFIRM) await confirmGrill($, 'confirmed by you in the dialog')
  else if (answer === ASK_MECHANICAL) await confirmGrill($, 'mechanical task, grill skipped by you in the dialog')
  else await change($, r => ({ ...r, isAskMuted: true }))
  return answer
}

function waitForGrill($: EngineInterface, current: Run, what: string): Promise<string> {
  asking ??= askGrill($, current, what).finally(() => {
    asking = null
  })
  return asking
}

// A step of the run the gates may refuse (a phase, the hand-off): refused while the grill gate alone is
// shut, it asks the person (when the step `waitsOnGrill`) and tries again on the run their answer left.
// A refusal is kept in the run's blocks; a step taken is saved and described.
async function gatedStep(
  $: EngineInterface,
  what: string,
  waitsOnGrill: (current: Run) => boolean,
  take: (current: Run, now: number) => Run | string,
): Promise<{ result: string }> {
  const current = await read($, run)
  if (!isActive(current)) return { result: describe(current) }
  let taken = take(current, await $.clock.now())
  let asked = ''
  if (typeof taken === 'string' && waitsOnGrill(current) && mayAskGrill(current)) {
    const answer = await waitForGrill($, current, what)
    const fresh = await read($, run)
    if (!isActive(fresh)) return { result: describe(fresh) }
    taken = take(fresh, await $.clock.now())
    if (typeof taken === 'string' && !isOpen(fresh.grill)) asked = askedNote(answer)
  }
  if (typeof taken === 'string') {
    const at = await $.clock.now()
    await change($, r => withBlock(r, what, at))
    return { result: asked === '' ? taken : `${taken} ${asked}` }
  }
  // the step taken again on the run as it lands, so a change made meanwhile stays
  const now = await $.clock.now()
  let landed: Run | string | null = null
  await change($, r => {
    landed = take(r, now)
    return typeof landed === 'string' ? withBlock(r, what, now) : landed
  })
  const result: Run | string | null = landed
  if (result === null) return { result: describe(await read($, run)) }
  return { result: typeof result === 'string' ? result : describe(result) }
}

// how a run that is over ended: Phase 7 ends it, and so do the mother's hand-off and the person's
// /pipeline-gate end
function endedLine(current: Run): string {
  const how =
    current.handedOffAt !== undefined
      ? 'was handed off to its child sessions at'
      : current.phase === PHASES.length - 1
        ? 'ended at'
        : 'was ended by you at'
  return `the pipeline run for ${current.task || '(task not set)'} ${how} Phase ${current.phase} ${PHASES[current.phase]}`
}

// A call about a run that is over (its task, a task of its block, or none named) answers how it
// ended and never opens a fresh run with its gates closed again: a pipeline that marked its tasks
// done after Phase 7 got an empty run that gated what came next.
function isOfEnded(current: Run | null, keys: readonly string[]): current is Run {
  return current !== null && current.isDone && keys.every(key => key === current.task || hasTask(current, key))
}

// a tasks call with no run in progress changes nothing
function noRunAnswer(current: Run | null): string {
  if (current === null) return 'pipeline-gates: no pipeline run is active, so nothing changed; a tasks call starts a run only when `add` names a task.'
  const hint = current.phase === PHASES.length - 1 ? " Mark a block's tasks done before Phase 7, which ends the run." : ''
  return `pipeline-gates: ${endedLine(current)}, so nothing changed.${hint}`
}

function describe(current: Run | null): string {
  if (current === null) return 'pipeline-gates: no pipeline run in this session.'
  if (current.isDone) {
    return [
      `pipeline-gates: ${endedLine(current)}${isHandedOff(current) ? '.' : '; nothing is gated any more.'}`,
      // Phase 7 ends the run on entry, with its own steps still ahead
      ...(!isHandedOff(current) && current.phase === PHASES.length - 1 ? [phaseFileLine(current.phase)] : []),
      ...(blockLine(current) === '' ? [] : [`tasks: ${blockLine(current)}`]),
      `PR: ${current.pr ?? 'no gh pr create seen in this run'}`,
      ...((current.holdoutRefusalCount ?? 0) > 0 ? [`calls naming the holdout store refused: ${current.holdoutRefusalCount}`] : []),
      ...(isHandedOff(current)
        ? [
            'A child session (the pipeline skill loaded as `child <TASK-KEYS>`) takes its status and grill gates and carries the run to its PR and Phase 7.',
            'This session only answers its children: no dev agent, code edit or gh pr create, and no new run, until the person releases it with /pipeline-gate end.',
          ]
        : [
            hasDeveloped(current)
              ? 'This session developed: the next task goes to a new session (one run per session); a run started here keeps the developing rules.'
              : 'A new pipeline (the pipeline skill, Phase 0, or tasks with `add` naming another task) starts a new run.',
          ]),
    ].join('\n')
  }
  const evidence = qcEvidence(current)
  return [
    `pipeline ${current.task || '(task not set)'} · phase ${current.phase} ${PHASES[current.phase]}`,
    phaseFileLine(current.phase),
    ...(blockLine(current) === '' ? [] : [`tasks: ${blockLine(current)}`]),
    ...GATES.map(name => {
      const gate = current[name]
      return `${GATE_LABELS[name]}: ${gate === null ? 'closed' : `${gate.how}${gate.isOpen ? '' : ' (closed)'}`}`
    }),
    `QC evidence since the last code change: review ${evidence.review ? 'yes' : 'no'}, green tests ${evidence.tests ? 'yes' : 'no'}${current.lastTests ? ` (last run: ${current.lastTests})` : ''}, judge ${evidence.judge ? 'yes' : 'no'}${current.judgeLine ? ` (last: ${current.judgeLine})` : ''}`,
    `dev allowed: ${closedForDev(current).length === 0 ? 'yes' : 'no'} · PR allowed: ${qcHolds(current) ? 'yes' : 'no'}`,
    roundsLine(current),
    ...((current.holdoutRefusalCount ?? 0) > 0 ? [`calls naming the holdout store refused: ${current.holdoutRefusalCount}`] : []),
  ].join('\n')
}

async function runCommand($: EngineInterface, args: string, isPerson: boolean): Promise<string> {
  const [verb = 'status', name = '', ...rest] = args.trim().split(/\s+/).filter(part => part !== '')
  const current = await read($, run)
  if (verb === 'status') return describe(current)
  // `end` and `open` let work past the gates; `start` may come from anyone, a new run's gates are closed
  if ((verb === 'end' || verb === 'open') && !isPerson) {
    return 'pipeline-gates: only the person at the keyboard ends a run or opens a gate by hand.'
  }
  if (verb === 'start') {
    // by hand the label is taken as typed: PROJ-1234, a block of keys, or a name for a trial run
    const keys = taskKeysIn([name, ...rest].join(' ').toUpperCase())
    await start($, keys[0] ?? name.toUpperCase().slice(0, 40), keys)
    return describe(await read($, run))
  }
  if (verb === 'end') {
    // a run handed off is released: its children keep the gates they took, no new child takes any
    if (isHandedOff(current)) {
      const released: Run = { ...current }
      delete released.handedOffAt
      await save($, released)
      return 'pipeline-gates: the hand-off is released; no child takes its gates any more, and nothing is gated in this session.'
    }
    if (!isActive(current)) return describe(current)
    await save($, { ...current, isDone: true })
    return 'pipeline-gates: the run is ended; nothing is gated any more.'
  }
  if (verb === 'open') {
    if (!isActive(current)) return describe(current)
    if (name === 'rounds' && rest.length > 0) {
      const granted = grantRounds(current)
      await save($, granted)
      return `pipeline-gates: three more fix rounds (${rest.join(' ')}); ${roundsLine(granted)}.`
    }
    if (!GATES.includes(name as GateName) || rest.length === 0) return USAGE
    await save($, openGate(current, name as GateName, `opened by you: ${rest.join(' ')}`, await $.clock.now()))
    return `pipeline-gates: the ${GATE_LABELS[name as GateName]} gate is open (${rest.join(' ')}).`
  }
  return USAGE
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const started = await next(e)
    await $.tool.register({
      name: 'phase',
      description:
        "Records that the pipeline enters a phase (0 memory bootstrap ... 7 memory closure), with the task key once known. Call it at the start of every phase. Refused for Phase 2 and later while the Teams status gate or the grill gate is closed, and for Phase 6 and later until the QC verdict passed; the refusal says what is missing. The answer names the file with the phase's steps. A child session (the pipeline skill loaded as `child <TASK-KEYS>`) runs on the status and grill gates the person opened in its mother's run for the task, each naming that run; its QC gate stays its own. Phase 7 ends the run. Starts the run when none is active.",
      inputSchema: {
        type: 'object',
        properties: {
          phase: { type: 'integer', minimum: 0, maximum: 7 },
          task: { type: 'string', description: `The task key, ${SAMPLE_KEY}` },
        },
        required: ['phase'],
      },
    })
    await $.tool.register({
      name: 'hand_off',
      description:
        "Ends this session's pipeline run at the hand-off: the mother of a split run calls it once its child sessions are started, and only answers their questions from then on. A child (the pipeline skill loaded as `child <TASK-KEYS>`) takes the status and grill gates from a run ended this way and carries the run to its PR and Phase 7. Afterwards this session spawns no dev agent, edits no code, runs no gh pr create and starts no new run, until the person releases it with /pipeline-gate end. Refused while the Teams status or the grill gate is closed (with the grill alone closed it asks the user, as phase does), and for a run that took its gates from another session or has developed (a dev agent, a code change, a phase past 2, or this session developed in an earlier run): that run carries on to its own PR and Phase 7.",
      inputSchema: { type: 'object', properties: {} },
    })
    await $.tool.register({
      name: 'qc_verdict',
      description:
        'Records the Phase-3 QC gate decision. A pass is accepted only when a review agent finished, a green Odoo test run (more than 0 tests) happened, and a judge agent spawned and finished with "blocking: none" in its JUDGE: closing line, all after the last code change in the worktree; otherwise it is refused with what is missing. Until a pass stands, gh pr create is refused; a later code change, or a judge that blocks, voids it.',
      inputSchema: {
        type: 'object',
        properties: {
          verdict: { type: 'string', enum: ['pass', 'blocking'] },
          summary: { type: 'string', description: 'The gate report line' },
        },
        required: ['verdict', 'summary'],
      },
    })
    await $.tool.register({
      name: 'tasks',
      description:
        `The block of tasks this pipeline run works through, and where each stands: the user watches it as progress in the pipeline pane and band. A block is one run (one Teams status, one grill alignment), so a task of the block never resets the gates. \`add\` the block's tasks, each "${SAMPLE_KEY} short title <its _url from the Odoo connector>" (the URL gives the task an open button in the pane; a pipeline started with several keys has the keys already, add again to give titles and URLs). Then move them as the work goes: \`active\` when you start on a task, \`done\` when it is finished (its part is in the PR, or it closed without code), \`pending\` to put one back. Tasks that share one PR are yours to mark.`,
      inputSchema: {
        type: 'object',
        properties: {
          add: { type: 'array', items: { type: 'string' }, description: `Tasks of the block: "${SAMPLE_KEY} short title https://…/web#id=…" (title and URL optional)` },
          active: { type: 'array', items: { type: 'string' }, description: 'Task keys now in work' },
          done: { type: 'array', items: { type: 'string' }, description: 'Task keys finished' },
          pending: { type: 'array', items: { type: 'string' }, description: 'Task keys put back to pending' },
        },
      },
    })
    await $.tool.register({
      name: 'gates',
      description: 'The current pipeline run: phase, the three gates, and what the QC gate still lacks.',
      inputSchema: { type: 'object', properties: {} },
    })
    await $.command.register({
      name: 'pipeline-gate',
      description: 'The pipeline gates: status, or open a gate by hand with a reason',
      argumentHint: '[status | open <status|grill|qc> <reason> | start [TASK ...] | end]',
    })
    await restore($)
    if (isActive(await read($, run))) void $.ui.open({ id: PANE, title: 'pipeline' })
    return started
  })

  // /pipeline typed; not at skill.prompt, which Claude Code's built-in cc-plugin-sec-default (outermost
  // for Team and Enterprise organizations) sends past every plugin a person installs
  on('prompt.submit', { command: { name: 'pipeline' } }, async ($, e, next) => {
    await startPipeline($, e.command?.args ?? '')
    return next(e)
  })

  on('tool.call', { tool: 'mcp__pipeline-gates__phase' }, async ($, e) => {
    const input = e as unknown as Record<string, unknown>
    const task = typeof input.task === 'string' ? taskKeyIn(input.task.toUpperCase()) : ''
    const phase = Number(input.phase)
    // Phase 0 starts a pipeline; a later phase of the run that is over starts none
    const before = await read($, run)
    if (phase !== 0 && isOfEnded(before, task === '' ? [] : [task])) return { result: describe(before) }
    await start($, task)
    return gatedStep($, `Phase ${String(input.phase)}`, () => phase >= 2, (current, now) => enterPhase(current, phase, task, now))
  })

  // the grill is asked for only when the gates are all that stands in the hand-off's way
  on('tool.call', { tool: 'mcp__pipeline-gates__hand_off' }, async $ =>
    gatedStep($, 'the hand-off', current => handOffBar(current) === '', handOff),
  )

  on('tool.call', { tool: 'mcp__pipeline-gates__qc_verdict' }, async ($, e) => {
    const input = e as unknown as Record<string, unknown>
    const current = await read($, run)
    if (!isActive(current)) return { result: describe(current) }
    const summary = typeof input.summary === 'string' ? input.summary.slice(0, 300) : ''
    const now = await $.clock.now()
    // recorded on the run as it lands, so a change made meanwhile stays
    let recorded: Run | string | null = null
    await change($, r => {
      recorded = recordVerdict(r, String(input.verdict), summary, now)
      return typeof recorded === 'string' ? r : recorded
    })
    const result: Run | string | null = recorded
    if (result === null) return { result: describe(await read($, run)) }
    return { result: typeof result === 'string' ? result : describe(result) }
  })

  on('tool.call', { tool: 'mcp__pipeline-gates__gates' }, async $ => ({ result: describe(await read($, run)) }))

  on('tool.call', { tool: 'mcp__pipeline-gates__tasks' }, async ($, e) => {
    const input = e as unknown as Record<string, unknown>
    const list = (value: unknown) => (Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : [])
    const added = list(input.add)
    const now = await $.clock.now()
    const current = await read($, run)
    // added to the run in progress, never a reason to start over; with none, a run starts only for a
    // task `add` names that the run just over did not have, and a move alone changes nothing
    if (isActive(current)) await change($, r => addTasks(r, added, now, ODOO_WEB_URL))
    else {
      const named = added.map(item => taskKeyIn(item.toUpperCase())).filter(key => key !== '')
      if (named.length === 0 || isOfEnded(current, named)) return { result: noRunAnswer(current) }
      await start($, named[0] ?? '', added)
    }
    for (const state of TASK_STATES) {
      const keys = list(input[state])
      if (keys.length > 0) await change($, r => moveTasks(r, keys, state, now))
    }
    return { result: describe(await read($, run)) }
  })

  // a grill dialog that resolved itself while the person was away carries no press: its answer is dropped
  on('tool.call', { tool: 'AskUserQuestion' }, async ($, e, next) => {
    const ran = await next(e)
    if (!isAwayGrillAnswer(e.questions, ran.result)) return ran
    const result = { ...(ran.result as object), answers: {} }
    return ran.context === undefined ? { result } : { result, context: ran.context }
  })

  // the person's own message lets the grill dialog ask again
  on('prompt.submit', async ($, e, next) => {
    if (PERSON_ORIGINS.has(e.origin.kind) && (await read($, run))?.isAskMuted === true) {
      await change($, r => ({ ...r, isAskMuted: false }))
    }
    return next(e)
  })

  // the surface already heads a command's output with the plugin's name
  on('command.run', { command: 'pipeline-gate' }, async ($, e) => ({
    text: (await runCommand($, e.args, PERSON_ORIGINS.has(e.origin.kind))).replace(/^pipeline-gates: /, ''),
  }))

  // the gates themselves, and the facts the QC gate rests on
  on('tool.call', async ($, e, next) => {
    const tool = String(e.tool)
    const input = e as unknown as Record<string, unknown>
    if (tool === 'Skill' && input.skill === 'pipeline') await startPipeline($, String(input.args ?? ''))

    let current = await read($, run)
    let judgeSpawn = 0
    let judgeRun = 0
    const agentId = (e as { agentId?: string }).agentId
    const caller = agentId === undefined ? '' : await agentType($, agentId)
    const refuse = async (what: string, deny: string) => {
      const at = await $.clock.now()
      await change($, r => withBlock(r, what, at))
      $.ui.toast(`pipeline-gates: ${what} blocked`)
      return { deny }
    }

    // the holdout store: only the judge, the scenario-writer and the labeler reach it, in a run or not; every
    // other attempt is refused and kept on the session's run, ended or handed off included
    if (namesHoldout(tool, input) && !mayReachHoldout(caller)) {
      const who = caller === '' ? 'the session' : `a ${caller} agent`
      const at = await $.clock.now()
      await changeAny($, r => withHoldoutRefusal(r, `${tool} by ${who}`, at))
      $.ui.toast('pipeline-gates: a call naming the holdout store blocked')
      return { deny: holdoutRefusal(tool) }
    }
    if (caller === SCENARIO_WRITER) {
      const problem = connectorModel(tool, input) !== null ? writerStoreProblem(tool, input) : writerToolProblem(tool, input)
      if (problem !== '') return refuse(`${tool} by the scenario-writer`, writerRefusal(problem))
    }
    if (caller === LABELER) {
      const problem = connectorModel(tool, input) !== null ? labelerStoreProblem(tool, input) : labelerToolProblem(tool, input)
      if (problem !== '') return refuse(`${tool} by the holdout-labeler`, writerRefusal(problem))
    }
    // the judge judges the running env as a black box: no source, no diff, no file edit
    if (caller === JUDGE) {
      const problem = judgeToolProblem(tool, input)
      if (problem !== '') return refuse(`${tool} by the judge`, judgeToolRefusal(problem))
    }
    // a test case's result is the judge's; after task reading the session only adds cases
    const ops = caseOps(tool, input)
    if (ops.length > 0) {
      const refusal = caseRefusal(caseRole(caller, current), ops)
      if (refusal !== '') return refuse('a test case change', refusal)
    }
    // the judge starts from the template prompt only, and nothing goes into one afterwards
    if (tool === 'Agent' && input.subagent_type === JUDGE) {
      const prompt = typeof input.prompt === 'string' ? input.prompt : ''
      const problem = judgePromptProblem(prompt, current) || (await judgeEnvProblem($, prompt))
      if (problem !== '') return refuse('a judge spawn off the template', judgePromptRefusal(problem))
      if (isActive(current)) {
        const atWork = (await $.agent.list()).filter(agent => agent.status === 'running' || agent.status === 'pending')
        const waitsFor = judgeWaitsFor(current, atWork.map(agent => agent.type))
        if (waitsFor !== '') return refuse('a judge spawn ahead of the review or the tests', judgeOrderRefusal(waitsFor))
      }
      await change($, r => {
        const [marked, seq] = markJudgeSpawn(r)
        judgeSpawn = seq
        judgeRun = r.startedAt
        return marked
      })
    }
    if (tool === 'Agent' && input.subagent_type === SCENARIO_WRITER) {
      const problem = writerSpawnProblem(current, typeof input.prompt === 'string' ? input.prompt : '')
      if (problem !== '') return refuse('a scenario-writer spawn', writerRefusal(`spawning the scenario-writer: ${problem}`))
    }
    if (tool === 'Agent' && input.subagent_type === LABELER) {
      const problem = labelerSpawnProblem(current, typeof input.prompt === 'string' ? input.prompt : '')
      if (problem !== '') return refuse('a holdout-labeler spawn', writerRefusal(`spawning the holdout-labeler: ${problem}`))
    }
    const addressee = tool === 'SendMessage' ? await addresseeType($, input.to) : ''
    if (addressee === JUDGE) return refuse('a message into a judge', JUDGE_RESUME_REFUSAL)
    if (addressee === SCENARIO_WRITER) return refuse('a message into a scenario-writer', writerRefusal('nothing goes into a scenario-writer: it gets its prompt, writes and returns the counts'))

    if (addressee === LABELER) return refuse('a message into a holdout-labeler', writerRefusal('nothing goes into a holdout-labeler: the answers to its questions go to a fresh one, in its prompt'))

    const path = filePathOf(tool, input)
    const command = tool === 'Bash' && typeof input.command === 'string' ? input.command : ''
    const isPr = command !== '' && isPrCreate(command)
    const isDev = tool === 'Agent' && input.subagent_type === 'dev'
    // code a shell command writes counts as an edit of it; a subagent's shell starts at the root each call,
    // the session's where its last cd left it
    const shell = (tool === 'Bash' || tool === 'Monitor') && typeof input.command === 'string' ? input.command : ''
    const start = shell === '' ? '' : agentId === undefined ? await $.session.cwd() : await $.session.root()
    const bashWrites = shell === '' ? [] : bashCodeWrites(shell, start)
    // What the shell changes in code, seen in the repositories' state: the run's own (those it changed)
    // and the ones a command that writes names, before and after it runs.
    let bases: Record<string, string> = {}
    let before: Record<string, string> = {}
    // a repository outside the session worktrees, and with the pull request open on a pass that stands a
    // session worktree too: its HEAD and its code against that HEAD, before the command
    const beforeHeads: Record<string, string> = {}
    const beforeOwn: Record<string, string> = {}
    if (shell !== '' && isActive(current)) {
      const own = Object.keys(current.codeStates ?? {})
      const named = isReadOnlyCommand(shell) ? [] : await Promise.all(commandDirs(shell, start).map(dir => codeRepoOf($, dir)))
      bases = await basesOf($, current, [...new Set([...own, ...named.filter((top): top is string => top !== null)])])
      before = await codeStatesOf($, bases)
      // a change to the run's own code since the gates last looked (a write in the background) counts
      // before the gates decide on this call
      const isNew = Object.keys(bases).some(top => current?.codeBases?.[top] === undefined)
      const isMoved = (r: Run) => own.some(top => before[top] !== undefined && (r.codeStates ?? {})[top] !== before[top])
      if (isNew || isMoved(current)) {
        const at = await $.clock.now()
        let moved = false
        await change($, r => {
          const seen = { ...r, codeBases: { ...bases, ...(r.codeBases ?? {}) } }
          moved = isMoved(r)
          if (!moved) return seen
          const states = { ...(seen.codeStates ?? {}) }
          for (const top of own) if (before[top] !== undefined) states[top] = before[top] ?? ''
          return withCodeChange({ ...seen, codeStates: states }, at)
        })
        current = await read($, run)
        if (moved) $.ui.toast('pipeline-gates: code changed since the gates last looked')
        // a parallel call saw a repository first: its base is the one kept
        for (const top of Object.keys(bases)) {
          const kept = current?.codeBases?.[top]
          if (kept !== undefined && kept !== bases[top]) {
            bases[top] = kept
            const state = await codeStateOf($, top, kept)
            if (state === null) delete before[top]
            else before[top] = state
          }
        }
      }
      const isLanding = isActive(current) && current.pr !== undefined && qcHolds(current)
      for (const top of Object.keys(before)) {
        if (isWorktreeCode(`${top}/`) && !isLanding) continue
        const head = await headOf($, top)
        const own = head === null ? null : head === bases[top] ? (before[top] ?? null) : await codeStateOf($, top, head)
        if (head === null || own === null) continue
        beforeHeads[top] = head
        beforeOwn[top] = own
      }
    }
    const editedPath = path !== null && isCodeEdit(path) ? path : (bashWrites[0] ?? null)
    const isWorktreeEdit = editedPath !== null
    const editing = path !== null && isCodeEdit(path) ? `editing ${path}` : `editing ${editedPath} through Bash`
    // a session that handed its run off develops nothing more: its children do
    if (isHandedOff(current) && (isDev || isWorktreeEdit || isPr)) {
      const what = isDev ? 'spawning the dev agent' : isPr ? 'gh pr create' : editing
      $.ui.toast(`pipeline-gates: ${what} blocked`)
      return { deny: handedOffRefusal(what) }
    }
    if (isActive(current)) {
      if ((isDev || isWorktreeEdit) && closedForDev(current).length > 0) {
        const what = isDev ? 'spawning the dev agent' : editing
        const answer = mayAskGrill(current) ? await waitForGrill($, current, what) : null
        const latest = await read($, run)
        if (isActive(latest) && closedForDev(latest).length > 0) {
          const at = await $.clock.now()
          await change($, r => withBlock(r, what, at))
          $.ui.toast(`pipeline-gates: ${what} blocked`)
          return { deny: devRefusal(latest, what, answer === null || isOpen(latest.grill) ? '' : askedNote(answer)) }
        }
      }
      // a fix round: a fresh dev agent, and no more than the rounds the person allows
      if (isNewRound(current) && closedForDev(current).length === 0) {
        if (tool === 'SendMessage' && (await addresseeType($, input.to)) === 'dev') {
          const at = await $.clock.now()
          await change($, r => withBlock(r, 'a fix round sent into an old dev agent', at))
          $.ui.toast('pipeline-gates: fix round into an old dev agent blocked')
          return { deny: RESUME_REFUSAL }
        }
        if (isDev) {
          if (roundsLeft(current) <= 0) {
            const at = await $.clock.now()
            await change($, r => withBlock(r, `fix round ${(r.fixRounds ?? 0) + 1}`, at))
            $.ui.toast('pipeline-gates: fix round blocked, the user decides')
            return { deny: roundsRefusal(current) }
          }
          await change($, r => (isNewRound(r) ? startRound(r) : r))
        }
      }
      if (isPr && !qcHolds(current)) {
        const at = await $.clock.now()
        await change($, r => withBlock(r, 'gh pr create', at))
        $.ui.toast('pipeline-gates: gh pr create blocked')
        return { deny: prRefusal(current) }
      }
    }

    if (isDev) await change($, r => withDevelopedTask(r.developed === true ? r : { ...r, developed: true }))
    const ran = await next(e)
    // the judge's agent id joins its spawn; a spawn refused or failed starts none
    if (judgeSpawn !== 0 && ran.deny === undefined && ran.isError !== true) {
      const agentId = agentIdIn(ran.result, ran.text ?? '')
      // into the run the spawn was marked in only: another run started meanwhile joins none of it
      await change($, r => (r.startedAt === judgeRun ? bindJudgeSpawn(r, agentId, judgeSpawn) : r))
    }
    // a command that failed may have written too; one refused ran nothing
    if (Object.keys(before).length > 0 && ran.deny === undefined && isActive(await read($, run))) {
      const after = await codeStatesOf($, bases)
      // a state git could not take on either side tells nothing
      const movedTops = Object.keys(before).filter(top => after[top] !== undefined && before[top] !== after[top])
      // A repository outside the session worktrees (the scripts repository, the base checkout) whose HEAD
      // took only commits that carry no code of the run, its own uncommitted code unchanged, is no code
      // change: a pull, prod-run-odoo-script.sh's rebase of a run record onto the remote, the base checkout
      // brought up to the merged PR. Its base moves to that HEAD. A session worktree counts every move, but
      // for one that follows the mainline once the pull request is open on a pass (followsMainline).
      const rebased: Record<string, string> = {}
      for (const top of movedTops) {
        const from = beforeHeads[top]
        if (from === undefined) continue
        const to = await headOf($, top)
        if (to === null || to === from) continue
        const prTops = current?.prTops ?? ['*']
        const isPrTop = prTops.includes('*') || prTops.includes(top)
        if (!(await (isWorktreeCode(`${top}/`) ? followsMainline($, top, from, to, isPrTop) : takesNoRunCode($, top, from, to)))) continue
        const own = await codeStateOf($, top, to)
        if (own === null || own !== beforeOwn[top]) continue
        rebased[top] = to
        after[top] = own
      }
      const changedTops = movedTops.filter(top => !(top in rebased))
      const at = await $.clock.now()
      // a command left running in the background writes after this look: the session worktrees it names
      // and the folders it enters (not the one it starts in) become the run's, so the next call compares them
      const isLeftRunning = tool === 'Monitor' || input.run_in_background === true
      const startTop = isLeftRunning ? await codeRepoOf($, start) : null
      const entered = isLeftRunning ? await Promise.all(enteredDirs(shell, start).map(dir => codeRepoOf($, dir))) : []
      const kept = new Set([...entered.filter(top => top !== startTop), ...Object.keys(after).filter(top => isWorktreeCode(`${top}/`))])
      const isBackground = (top: string) => isLeftRunning && kept.has(top)
      await change($, r => {
        const states = { ...(r.codeStates ?? {}) }
        for (const top of Object.keys(after)) {
          if (top in before && (top in states || isBackground(top) || changedTops.includes(top) || top in rebased)) {
            states[top] = after[top] ?? ''
          }
        }
        const seen = { ...r, codeStates: states, codeBases: { ...(r.codeBases ?? {}), ...rebased } }
        // the documenter's own docstrings change no code the gates weigh
        return changedTops.length === 0 || caller === 'documenter' ? seen : withCodeChange(seen, at)
      })
      if (changedTops.length > 0 && caller !== 'documenter') $.ui.toast('pipeline-gates: code changed through the shell')
    }
    if (!isActive(await read($, run)) || ran.deny !== undefined || ran.isError === true) return ran

    // an edit's repository: its new state is the one the gates know
    if (path !== null && isCodeEdit(path)) {
      const top = await codeRepoOf($, path.slice(0, path.lastIndexOf('/')) || '/')
      const latest = await read($, run)
      if (top !== null && isActive(latest)) {
        const edited = await basesOf($, latest, [top])
        const states = await codeStatesOf($, edited)
        await change($, r => ({
          ...r,
          codeBases: { ...edited, ...(r.codeBases ?? {}) },
          codeStates: { ...(r.codeStates ?? {}), ...states },
        }))
      }
    }
    const changed = (path === null ? [] : [path]).filter(file => isCodeEdit(file) && !isDocPath(file))
    if (changed.length > 0) {
      if (caller !== 'documenter') {
        await change($, r => {
          const [next2, seq] = bump(withDevelopedTask(r))
          return { ...next2, lastChange: seq }
        })
      }
    }
    const output = command === '' ? '' : await bashOutput($, ran.result, ran.text)
    if (command !== '' && isTestRun(command, output)) {
      const summary = testSummary(output)
      if (summary !== null) {
        await change($, r => {
          const [next2, seq] = bump(r)
          return { ...next2, lastTests: summary.text, lastGreen: summary.isGreen ? seq : r.lastGreen }
        })
      }
    }
    if (isPr) {
      const url = prUrlIn(await bashOutput($, ran.result, ran.text))
      if (url !== '') {
        const top = await codeRepoOf($, prCreateDir(command, start))
        const created = top !== null && isWorktreeCode(`${top}/`) ? top : '*'
        await change($, r => ({ ...r, pr: url, prTops: [...new Set([...(r.prTops ?? (r.pr === undefined ? [] : ['*'])), created])] }))
      }
    }
    if (tool.endsWith('__teams_send_chat_message')) {
      const chat = typeof input.chatId === 'string' ? input.chatId : 'a chat'
      const at = await $.clock.now()
      await change($, r => (isOpen(r.status) ? r : openGate(r, 'status', `sent to ${chat.slice(0, 16)}…`, at)))
    }
    return ran
  })

  // a subagent's end: dev counts as a code change, review as the review the QC gate needs, the
  // judge's closing line as its verdict
  on('turn.complete', async ($, e, next) => {
    const result = await next(e)
    if (e.agentId !== undefined && isActive(await read($, run))) {
      const type = await agentType($, e.agentId)
      // a judge that stopped gives no verdict, but its spawn is done with
      if (type === JUDGE) {
        const answer = typeof (e as { answer?: unknown }).answer === 'string' ? String((e as { answer?: unknown }).answer) : ''
        await change($, r => recordJudge(r, e.agentId ?? '', answer, e.isAborted))
      }
      if (!e.isAborted && (type === 'dev' || type === 'review')) {
        await change($, r => {
          const [next2, seq] = bump(r)
          return type === 'dev' ? { ...withDevelopedTask(next2), lastChange: seq } : { ...next2, lastReview: seq }
        })
      }
    }
    return result
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const below = await next(e)
    const current = await read($, run)
    if (!isActive(current) || e.props.hasSurvey) return below
    const { Box, Button, Text } = $.ui.resolve(e)
    const counts = taskCounts(current)
    const mark = (gate: Gate | null, holds: boolean) => (holds && isOpen(gate) ? '✓' : '○')

    return (
      <Box flexDirection="column">
        {below}
        <Box key="pipeline-row" flexDirection="row" columnGap={1} alignItems="center">
          <Text dimColor>pipeline</Text>
          <Text bold>{current.task || 'task?'}</Text>
          {counts.total > 1 && <Text color={counts.done === counts.total ? 'green' : 'cyan'}>{`${counts.done}/${counts.total}`}</Text>}
          <Text>{`${current.phase} ${PHASES[current.phase]}`}</Text>
          <Text color={isOpen(current.status) ? 'green' : 'yellow'}>{`status ${mark(current.status, true)}`}</Text>
          <Text color={isOpen(current.grill) ? 'green' : 'yellow'}>{`grill ${mark(current.grill, true)}`}</Text>
          <Text color={qcHolds(current) ? 'green' : 'yellow'}>{`qc ${mark(current.qc, qcHolds(current))}`}</Text>
          <Button key="pipeline-open" label="open" onPress={() => $.ui.open({ id: PANE, title: 'pipeline' })} />
        </Box>
      </Box>
    )
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Button, Link, Text } = $.ui.resolve(e)
    const current = await read($, run)
    if (current === null) return <Text dimColor>No pipeline run in this session. /pipeline-gate start [TASK] starts one by hand.</Text>
    if (current.isDone) {
      const ended = endedLine(current)
      return (
        <Box flexDirection="column" rowGap={1}>
          <Text key="pipeline-ended" bold>{`${ended.charAt(0).toUpperCase()}${ended.slice(1)}.`}</Text>
          {blockLine(current) !== '' && <Text key="pipeline-ended-tasks" dimColor>{`tasks: ${blockLine(current)}`}</Text>}
          {(current.holdoutRefusalCount ?? 0) > 0 && (
            <Text key="pipeline-ended-holdout" dimColor>{`calls naming the holdout store refused: ${current.holdoutRefusalCount}`}</Text>
          )}
          {current.pr !== undefined && (
            <Box key="pipeline-ended-pr" flexDirection="row" columnGap={1}>
              <Text dimColor>PR</Text>
              <Link href={current.pr} label={current.pr} />
            </Box>
          )}
          <Text key="pipeline-ended-next" dimColor>
            {isHandedOff(current)
              ? 'Its child sessions carry the run. This session only answers them: no dev agent, code edit or gh pr create, and no new run, until you release it with /pipeline-gate end.'
              : 'Nothing is gated. The next pipeline starts a new run; /pipeline-gate start [TASK] starts one by hand.'}
          </Text>
        </Box>
      )
    }
    const now = await $.clock.now()
    const ago = (at: number) => {
      const minutes = Math.max(0, Math.round((now - at) / 60_000))
      return minutes < 1 ? 'just now' : minutes < 60 ? `${minutes}m ago` : `${Math.floor(minutes / 60)}h${minutes % 60}m ago`
    }
    const hasCards = e.surface !== 'terminal'
    const card = (key: string, children: RenderChildren) => (
      <Box key={key} flexDirection="column" rowGap={hasCards ? 1 : 0} borderStyle={hasCards ? 'round' : undefined} borderDimColor={hasCards ? true : undefined}>
        {children}
      </Box>
    )
    const evidence = qcEvidence(current)
    const tasks = tasksOf(current)
    const counts = taskCounts(current)
    const taskRow = (task: BlockTask) => (
      <Box key={`task-${task.key}`} flexDirection="row" columnGap={1}>
        <Text color={task.state === 'done' ? 'green' : task.state === 'active' ? 'cyan' : undefined} dimColor={task.state === 'pending'}>
          {task.state === 'done' ? '✓' : task.state === 'active' ? '●' : '○'}
        </Text>
        <Text bold={task.state === 'active'} dimColor={task.state === 'pending'}>
          {task.key}
        </Text>
        {task.title !== '' && <Text dimColor>{task.title}</Text>}
        {task.state !== 'pending' && <Text dimColor>{`${task.state === 'done' ? 'done' : 'in work'} ${ago(task.at)}`}</Text>}
        {taskLink(task) !== '' && <Link href={taskLink(task)} label="open in Odoo" />}
      </Box>
    )
    const gateRow = (name: GateName, holds: boolean, extra: RenderChildren) => {
      const gate = current[name]
      const isUp = holds && isOpen(gate)
      return (
        <Box key={`gate-${name}`} flexDirection="column">
          <Box flexDirection="row" columnGap={1}>
            <Text color={isUp ? 'green' : 'yellow'}>{isUp ? '✓' : '○'}</Text>
            <Text bold>{GATE_LABELS[name]}</Text>
            <Text dimColor>{gate === null ? 'closed' : `${gate.how} · ${ago(gate.at)}`}</Text>
          </Box>
          {extra}
        </Box>
      )
    }

    return (
      <Box flexDirection="column" rowGap={1}>
        <Box key="pipeline-head" flexDirection="column">
          <Text bold>{`pipeline ${current.task || '(task not set yet)'}${tasks.length > 1 ? ` · block of ${tasks.length}` : ''}`}</Text>
          <Text dimColor>{`started ${ago(current.startedAt)} · dev ${closedForDev(current).length === 0 ? 'allowed' : 'gated'} · PR ${qcHolds(current) ? 'allowed' : 'gated'}`}</Text>
        </Box>
        {tasks.length > 1 &&
          card(
            'pipeline-tasks',
            <Box flexDirection="column">
              <Text bold>Tasks</Text>
              <Box flexDirection="row">
                <Text color="green">{'■'.repeat(counts.done)}</Text>
                <Text color="cyan">{'■'.repeat(counts.active)}</Text>
                <Text dimColor>{'□'.repeat(counts.pending)}</Text>
              </Box>
              <Text dimColor>{blockLine(current)}</Text>
              {tasks.map(task => taskRow(task))}
            </Box>,
          )}
        {card(
          'pipeline-phases',
          <Box flexDirection="column">
            <Text bold>Phases</Text>
            {PHASES.map((name, i) => {
              const reached = (current.phaseAt[i] ?? 0) > 0
              // a phase passed over without being entered (the optional demo video) reads as skipped, not done
              const isSkipped = i < current.phase && !reached
              return (
                <Box flexDirection="row" columnGap={1}>
                  <Text
                    color={i < current.phase && !isSkipped ? 'green' : i === current.phase ? 'cyan' : undefined}
                    dimColor={i > current.phase || isSkipped}
                  >
                    {isSkipped ? '–' : i < current.phase ? '✓' : i === current.phase ? '●' : '○'}
                  </Text>
                  <Text bold={i === current.phase} dimColor={i > current.phase || isSkipped}>
                    {`${i} ${name}${isSkipped ? ' · skipped' : ''}`}
                  </Text>
                  {reached && <Text dimColor>{ago(current.phaseAt[i] ?? 0)}</Text>}
                </Box>
              )
            })}
          </Box>,
        )}
        {card(
          'pipeline-gates',
          <Box flexDirection="column" rowGap={1}>
            <Text bold>Gates</Text>
            {gateRow('status', true, null)}
            {gateRow(
              'grill',
              true,
              !isOpen(current.grill) && (
                <Box flexDirection="row" columnGap={1} paddingLeft={2} alignItems="center">
                  <Text dimColor>after you agree with the Alignment Summary:</Text>
                  <Button key="grill-confirm" label="confirm" onPress={() => confirmGrill($, 'confirmed by you')} />
                  <Button key="grill-mechanical" label="mechanical" onPress={() => confirmGrill($, 'mechanical task, grill skipped by you')} />
                </Box>
              ),
            )}
            {gateRow(
              'qc',
              qcHolds(current),
              <Box flexDirection="column" paddingLeft={2}>
                <Text dimColor>{`since the last code change: review ${evidence.review ? '✓' : '○'} · green tests ${evidence.tests ? '✓' : '○'} · judge ${evidence.judge ? '✓' : '○'}`}</Text>
                {current.lastTests !== '' && <Text dimColor>{`last test run: ${current.lastTests}`}</Text>}
                {current.judgeLine !== undefined && <Text dimColor>{`last judge: ${current.judgeLine}`}</Text>}
                <Text dimColor>{roundsLine(current)}</Text>
              </Box>,
            )}
          </Box>,
        )}
        {(current.holdoutRefusals ?? []).length > 0 &&
          card(
            'pipeline-holdout',
            <Box flexDirection="column">
              <Text bold>{`Holdout store: ${current.holdoutRefusalCount ?? 0} calls refused`}</Text>
              {(current.holdoutRefusals ?? []).map(refusal => (
                <Text dimColor>{`${ago(refusal.at)}  ${refusal.what}`}</Text>
              ))}
            </Box>,
          )}
        {current.blocked.length > 0 &&
          card(
            'pipeline-blocked',
            <Box flexDirection="column">
              <Text bold>Blocked</Text>
              {current.blocked.map(block => (
                <Text dimColor>{`${ago(block.at)}  ${block.what}`}</Text>
              ))}
            </Box>,
          )}
      </Box>
    )
  })
}
