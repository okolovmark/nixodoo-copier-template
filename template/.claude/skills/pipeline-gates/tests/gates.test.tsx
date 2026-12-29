import { describe, expect, mock, test } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'
import type { On } from 'claude-code'

import type { BlockTask, Run } from '../types'
import { HAS_STATUS_GATE, ODOO_WEB_URL, RELEASE_NOTES_DIR, TASK_URL_BASE, TICKET_PREFIXES } from '../hooks/config'
import {
  enteredDirs,
  isReadOnlyCommand,
  changedCodeFiles,
  codeState,
  commandDirs,
  isCodeRepo,
  JUDGE_PROMPT_HEAD,
  addTasks,
  bashCodeWrites,
  blockLine,
  caseOps,
  caseRefusal,
  caseRole,
  closedForDev,
  connectorModel,
  hasDeveloped,
  isCleanJudgeLine,
  withDevelopedTask,
  judgeLineOf,
  judgePromptProblem,
  judgeTaskRefusal,
  judgeToolProblem,
  namesHoldout,
  carriesDevelopment,
  agentIdIn,
  bindJudgeSpawn,
  markJudgeSpawn,
  moveTasks,
  recordJudge,
  writerSpawnProblem,
  writerStoreProblem,
  writerToolProblem,
  enterPhase,
  handOff,
  isHandedOff,
  isChildArgs,
  isCodeEdit,
  isDocPath,
  isKbKey,
  labelerSpawnProblem,
  labelerStoreProblem,
  labelerToolProblem,
  isMotherRunFor,
  isNewRound,
  isPrCreate,
  prCreateDir,
  isTestRun,
  isWorktreeCode,
  newRun,
  openGate,
  PHASE_FILES,
  PHASES,
  qcHolds,
  recordVerdict,
  roundsLine,
  startRound,
  takeGates,
  TASK_PREFIXES,
  taskKeyIn,
  taskKeysIn,
  taskUrlIn,
  testSummary,
  withoutStrayTasks,
} from '../hooks/gates'

// task keys in this project's ticket prefixes; with none, any word-dash-number is a key
const K = TICKET_PREFIXES[0] ?? 'PROJ'
const HAS_PREFIX = TICKET_PREFIXES.length > 0
const PR_URL = 'https://github.com/acme/addons/pull/77'
const WT = '/p/.worktrees/proj-9-x'
// where the session's shell stands: a test moves it, as a cd of the session does
let sessionCwd = '/p'
// A fake git for the effect check: each file a test or a command changed, with the commit that took it in
// (null while uncommitted), and each repository's HEAD as a count. A command's `# changes <path>` and an
// edit change a file, `# commits <repo>` commits a repository's changes, `# breaks <repo>` and
// `# mends <repo>` make git fail there and work again, as running them would. History is a line: the
// remote holds every commit up to gitRemote; `# pulls <path>` takes in a commit of another's file from
// the remote, `# records <path>` commits a file alone without pushing it, `# merges <repo>` makes a
// local merge commit (`# hand-merges <repo>` one with an edit in it), `# pushes <repo>` gives the remote
// every commit, `# lands <repo>` puts them all on the mainline.
let gitFiles: Record<string, { content: number; commit: number | null; isTracked: boolean }> = {}
let gitHeads: Record<string, number> = {}
let gitRemote: Record<string, number> = {}
let gitMerges = new Set<string>()
let gitHandMerges = new Set<string>()
let gitMainline: Record<string, number> = {}
let gitBroken = new Set<string>()
let gitNested = new Set<string>()
let gitWrites = 0
// a second session worktree of the run: the pull request's branch and the mainline tried together there
const CHECK = '/p/.worktrees/proj-9-check'
const REPOS = [WT, CHECK, '/home/u/addons-wt/20.0-x', '/p/.claude/worktrees/t', '/p/scripts', '/p']
const repoOf = (path: string) => REPOS.find(repo => path === repo || path.startsWith(`${repo}/`))
let gitCalls: string[] = []
function fakeGit(argv: readonly string[]): { exitCode: number; stdout: string; stderr?: string } {
  if (argv[0] === 'printenv') return { exitCode: 0, stdout: '/home/u\n' }
  if (argv[0] !== 'git' || argv[1] !== '--no-optional-locks' || argv[2] !== '-C') return { exitCode: 1, stdout: '' }
  gitCalls.push(`${argv[4]} ${argv[3]}`)
  const top = repoOf(argv[3] ?? '')
  if (top === undefined) return { exitCode: 128, stdout: '', stderr: `fatal: not a git repository: ${argv[3]}` }
  const verb = argv[4]
  // what git makes of a merge's two parents, and what the merge commit holds
  if (verb === 'merge-tree') return { exitCode: 0, stdout: `tree of ${(argv[6] ?? '').replace('^1', '')}\n` }
  if (verb === 'rev-parse' && (argv[5] ?? '').endsWith('^{tree}')) {
    const sha = (argv[5] ?? '').replace('^{tree}', '')
    return { exitCode: 0, stdout: `${gitHandMerges.has(sha) ? 'edited ' : ''}tree of ${sha}\n` }
  }
  if (verb === 'merge-base') return { exitCode: Number((argv[6] ?? '').split('@')[1] ?? 0) <= (gitMainline[top] ?? -1) ? 0 : 1, stdout: '' }
  if (verb === 'rev-parse') return { exitCode: 0, stdout: argv[5] === 'HEAD' ? `${top}@${gitHeads[top] ?? 0}\n` : `${top}\n` }
  if (gitBroken.has(top)) return { exitCode: 128, stdout: '' }
  const files = Object.entries(gitFiles).filter(([file]) => repoOf(file) === top)
  // as real git: a tracked file changed since the base in the diff, a file never committed untracked
  if (verb === 'diff') {
    const base = Number((argv[argv.length - 1] ?? '').split('@')[1] ?? 0)
    const changed = files.filter(([, file]) => file.isTracked && (file.commit === null || file.commit > base))
    // a staged nested repository, which only the flag leaves out
    const nested = gitNested.has(top) && !argv.includes('--ignore-submodules=all') ? 'A\0nest\0' : ''
    return { exitCode: 0, stdout: changed.map(([file]) => `M\0${file.slice(top.length + 1)}\0`).join('') + nested }
  }
  // the commits from..to no remote has: `rev-list --merges <to> --not <from> --remotes`, and the files of
  // the others through `log --no-merges --format= --name-only -z` over the same range
  if (verb === 'rev-list' || verb === 'log') {
    const range = argv.slice(5).filter(arg => !arg.startsWith('-'))
    const [to, from] = range.map(rev => Number(rev.split('@')[1] ?? 0))
    const local = (n: number) => n > (from ?? 0) && n <= (to ?? 0) && n > (gitRemote[top] ?? 0)
    const isMerge = (n: number) => gitMerges.has(`${top}@${n}`)
    if (verb === 'rev-list') {
      const merges = Array.from({ length: to ?? 0 }, (_, i) => i + 1).filter(n => local(n) && isMerge(n))
      return { exitCode: 0, stdout: merges.map(n => `${top}@${n}\n`).join('') }
    }
    const names = files.filter(([, file]) => file.commit !== null && local(file.commit) && !isMerge(file.commit))
    return { exitCode: 0, stdout: names.map(([file]) => `\n${file.slice(top.length + 1)}\0`).join('') }
  }
  if (verb === 'ls-files') return { exitCode: 0, stdout: files.filter(([, file]) => !file.isTracked).map(([file]) => `${file.slice(top.length + 1)}\0`).join('') }
  if (verb === 'hash-object' && argv.includes('nest')) return { exitCode: 128, stdout: '', stderr: 'fatal: Unable to hash nest' }
  if (verb === 'hash-object') return { exitCode: 0, stdout: argv.slice(6).map(rel => `h${gitFiles[`${top}/${rel}`]?.content ?? ''}`).join('\n') }
  return { exitCode: 1, stdout: '' }
}
function gitWrite(path: string): void {
  gitFiles[path] = { content: ++gitWrites, commit: null, isTracked: gitFiles[path]?.isTracked === true }
}
// a commit of one file alone: another's from the remote (pulled), or the run's own not pushed (recorded)
function gitCommitOne(path: string, isRemote: boolean): void {
  const top = repoOf(path) ?? ''
  const head = (gitHeads[top] ?? 0) + 1
  gitHeads[top] = head
  gitFiles[path] = { content: ++gitWrites, commit: head, isTracked: true }
  if (isRemote) gitRemote[top] = head
}
function gitCommit(top: string): void {
  const head = (gitHeads[top] ?? 0) + 1
  gitHeads[top] = head
  for (const [path, file] of Object.entries(gitFiles)) {
    if (repoOf(path) === top && file.commit === null) {
      file.commit = head
      file.isTracked = true
    }
  }
}
const GREEN = 'INFO odoo.tests.result: 0 failed, 0 error(s) of 14 tests when loading database'
const PANE = {
  plugin: 'pipeline-gates',
  component: 'Pane',
  requestId: 'pipeline',
  props: { title: 'pipeline', isFocused: true, bodyColumns: 90, placement: 'dock', scroll: { offset: 0, bodyRows: 40 }, view: {} },
} as const
const BAND = {
  plugin: 'pipeline-gates',
  component: 'AbovePrompt',
  props: {
    hasSurvey: false,
    isCollapsed: false,
    isWorking: false,
    maxRows: 10,
    bodyColumns: 120,
    scroll: { offset: 0, bodyRows: 9 },
    view: {},
  },
} as const
const TYPED = { origin: { kind: 'composer' }, presentation: { isFullscreen: true, columns: 160 } } as const
const DEV = { tool: 'Agent', description: 'dev', prompt: 'build it', subagent_type: 'dev' } as const
// the last line of a judge's answer when nothing it found blocks the QC pass
const JUDGE_CLEAN = 'Cases run as written.\n\nJUDGE: 9 passed · 0 failed · 0 not run · 1 waiting · 0 disputed · from holdout 0 · blocking: none'
// a judge spawn with the template prompt for the task the engine tests run on
const JUDGE_SPAWN = {
  tool: 'Agent',
  description: 'a-judge',
  subagent_type: 'judge',
  prompt: ['Judge the acceptance of a pipeline run.', 'slug: proj-9-x', 'url: http://wt_proj_9_x_121426.localhost:2701/web', `tasks: ${TICKET_PREFIXES[0] ?? 'PROJ'}-9`, 'modules: acme_sale'].join('\n'),
} as const

// what the person answers in the grill dialog, and what the mod asked and pushed
type Person = { answer?: string; isAway?: boolean; questions: string[]; pushes: string[] }

function engine(
  on: On,
  agents: { id: string; type: string; name?: string; status?: string }[] = [],
  person?: Person,
  stored: Readonly<Record<string, unknown>> = {},
): void {
  mock.store(on, stored)
  mock.clock(on, { now: 1_000_000 })
  // the project at /p: every env but one named gone exists, and their farms hold acme_sale and acme_stock;
  // wt-start recorded each env's database and port
  on('session.root', () => ({ value: '/p' }))
  sessionCwd = '/p'
  on('session.cwd', () => ({ value: sessionCwd }))
  gitFiles = {}
  gitCalls = []
  gitHeads = {}
  gitRemote = {}
  gitMerges = new Set()
  gitHandMerges = new Set()
  gitMainline = {}
  gitBroken = new Set()
  gitNested = new Set()
  on('process.run', (_$, e) => {
    const { exitCode, stdout, stderr = '' } = fakeGit(e.argv.map(String))
    return { value: { exitCode, stdout, stderr, isStdoutTruncated: false, isStderrTruncated: false } }
  })
  on('fs.read', (_$, e) => {
    const path = String(e.path)
    return { value: path.endsWith('/db') ? 'wt_proj_9_x_121426\n' : path.endsWith('/port') ? '2701\n' : '' }
  })
  on('fs.exists', (_$, e) => {
    const path = String(e.path)
    const farm = /\/data\/addons\/[^/]+\/([^/]+)\/__manifest__\.py$/.exec(path)
    return { value: farm !== null ? ['acme_sale', 'acme_stock'].includes(farm[1] ?? '') : !path.includes('/_env/gone/') }
  })
  on('session.start', (_$, e) => ({ cwd: e.cwd }))
  on('session.id', () => ({ value: 'sid-1' }))
  on('tool.register', (_$, e) => ({ value: { tool: `mcp__pipeline-gates__${e.name}` } }))
  on('command.register', (_$, e) => ({ value: { command: e.name } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('ui.toast', () => ({ value: undefined }))
  on('agent.list', () => ({
    value: agents.map(agent => ({ status: 'completed', ...agent, description: '' })),
  }))
  on('turn.complete', () => ({ text: '' }))
  on('prompt.submit', (_$, e) => ({ text: e.text }))
  on('tool.call', (_$, e) => {
    if ((e.tool === 'Edit' || e.tool === 'Write') && typeof e.file_path === 'string') gitWrite(e.file_path)
    if (typeof e.command === 'string') {
      for (const match of e.command.matchAll(/# changes (\S+)/g)) gitWrite(match[1] ?? '')
      for (const match of e.command.matchAll(/# commits (\S+)/g)) gitCommit(match[1] ?? '')
      for (const match of e.command.matchAll(/# pulls (\S+)/g)) gitCommitOne(match[1] ?? '', true)
      for (const match of e.command.matchAll(/# records (\S+)/g)) gitCommitOne(match[1] ?? '', false)
      for (const match of e.command.matchAll(/# (hand-)?merges (\S+)/g)) {
        const top = match[2] ?? ''
        gitHeads[top] = (gitHeads[top] ?? 0) + 1
        gitMerges.add(`${top}@${gitHeads[top]}`)
        if (match[1] !== undefined) gitHandMerges.add(`${top}@${gitHeads[top]}`)
      }
      for (const match of e.command.matchAll(/# lands (\S+)/g)) gitMainline[match[1] ?? ''] = gitHeads[match[1] ?? ''] ?? 0
      for (const match of e.command.matchAll(/# pushes (\S+)/g)) gitRemote[match[1] ?? ''] = gitHeads[match[1] ?? ''] ?? 0
      for (const match of e.command.matchAll(/# breaks (\S+)/g)) gitBroken.add(match[1] ?? '')
      for (const match of e.command.matchAll(/# mends (\S+)/g)) gitBroken.delete(match[1] ?? '')
      for (const match of e.command.matchAll(/# nests (\S+)/g)) gitNested.add(match[1] ?? '')
    }
    if (typeof e.command === 'string' && e.command.includes('# fails')) return { result: { stdout: '', stderr: 'boom' }, isError: true }
    if (e.tool === 'AskUserQuestion' && person !== undefined) {
      const question = e.questions[0]?.question ?? ''
      person.questions.push(question)
      const answers = person.answer === undefined ? {} : { [question]: person.answer }
      return { result: { questions: e.questions, answers, ...(person.isAway === true ? { afkTimeoutMs: 60_000 } : {}) } }
    }
    if (e.tool === 'PushNotification' && person !== undefined) {
      person.pushes.push(e.message)
      return { result: { message: e.message, pushSent: true } }
    }
    // an agent the engine fails to start or refuses; any other starts in the background, its id the description
    if (e.tool === 'Agent' && e.description === 'fails to start') return { result: { error: 'agentId: a-ghost could not start' }, isError: true }
    if (e.tool === 'Agent' && e.description === 'denied') return { deny: 'refused by the engine, agentId: a-ghost' }
    if (e.tool === 'Agent') return { result: { text: `Async agent launched successfully. agentId: ${String(e.description)}` } }
    if (e.tool === 'Bash' && String(e.command).includes('gh pr create')) {
      return { result: { stdout: `${PR_URL}\n`, stderr: '', interrupted: false } }
    }
    // a run, a wrapper that runs one, or a read of a log an earlier run wrote: each prints the result line
    const command = e.tool === 'Bash' ? String(e.command) : ''
    return /--test-enable|run-tests\.sh|^cat /.test(command)
      ? { result: { stdout: GREEN, stderr: '', interrupted: false } }
      : { result: { ok: true } }
  })
  on('ui.render', ($, e) => {
    const { Box } = $.ui.resolve(e)
    return <Box />
  })
}

// a judge spawned at the run's next seq, its agent id joined, and its verdict
function judged(run: Run, line: string, agentId = 'a-judge'): Run {
  const [marked, spawn] = markJudgeSpawn(run)
  return recordJudge(bindJudgeSpawn(marked, agentId, spawn), agentId, line)
}

describe('rules', () => {
  test('test summaries, paths and task keys', async () => {
    expect(testSummary(GREEN)).toEqual({ isGreen: true, text: '0 failed, 0 error(s) of 14 tests' })
    expect(testSummary(`${GREEN}\nERROR odoo.tests.result: 1 failed, 0 error(s) of 3 tests`)?.isGreen).toBe(false)
    expect(testSummary('0 failed, 0 error(s) of 0 tests')?.isGreen).toBe(false)
    expect(testSummary('no summary here')).toBe(null)
    expect(isWorktreeCode(`${WT}/models/a.py`)).toBe(true)
    expect(isWorktreeCode('/p/.worktrees/_env/proj-9-x/odoo.conf')).toBe(false)
    expect(isWorktreeCode('/p/src/odoo-addons-16/a.py')).toBe(false)
    expect(isDocPath(`${WT}/m/readme/DESCRIPTION.md`)).toBe(true)
  })

  test('a code edit is any session worktree file, or an addons source file outside the tooling', () => {
    expect(isCodeEdit(`${WT}/m/static/src/a.ts`)).toBe(true)
    for (const path of ['/home/u/addons-wt/20.0-x/m/models/a.py', '/p/src/odoo-addons-16/m/views/v.xml', '/w/m/i18n/fr.po']) {
      expect(isCodeEdit(path)).toBe(true)
    }
    for (const path of [
      '/p/.claude/skills/find-code/lsp.py',
      '/home/u/.kb/x.py',
      '/tmp/claude-1/scratchpad/probe.py',
      '/p/.worktrees/_env/proj-9-x/odoo.conf',
      '/home/u/addons-wt/20.0-x/m/notes.txt',
    ]) {
      expect(isCodeEdit(path)).toBe(false)
    }
  })

  test('a Bash command edits the code it writes: shell, in place, copies, formatters, git, scripts', () => {
    const writes = (command: string) => bashCodeWrites(command, '/p')
    const addons = '/home/u/addons-wt/20.0-x'
    // a script after a cd, its paths relative to the folder; a variable the line set
    expect(writes(`cd ${addons} && python3 - <<'EOF'\np = 'm/models/a.py'\nopen(p, 'w').write(s)\nEOF`)).toEqual([`${addons}/m/models/a.py`])
    expect(writes(`node -e "require('fs').writeFileSync('${WT}/static/a.js', s)"`)).toEqual([`${WT}/static/a.js`])
    // the shell writes, in place, copies and moves
    expect(writes(`echo x > ${WT}/a.xml 2>&1`)).toEqual([`${WT}/a.xml`])
    expect(writes(`sed -i 's/a/b/' ${addons}/m/views/v.xml`)).toEqual([`${addons}/m/views/v.xml`])
    expect(writes(`perl -pi -e 's/a/b/' ${addons}/m/a.py`)).toEqual([`${addons}/m/a.py`])
    expect(writes(`cat x | tee ${WT}/a.py`)).toEqual([`${WT}/a.py`])
    expect(writes(`S=/tmp/s; cp $S/a.py ${addons}/m/models/a.py`)).toEqual([`${addons}/m/models/a.py`])
    expect(writes(`cp /tmp/s/a.py ${addons}/m/models/`)).toEqual([`${addons}/m/models/a.py`])
    expect(writes(`mv ${WT}/a.py ${WT}/b.py`)).toEqual([`${WT}/b.py`, `${WT}/a.py`])
    expect(writes(`rm ${addons}/m/a.py`)).toEqual([`${addons}/m/a.py`])
    // formatters, git putting files back, a shell's script
    expect(writes(`cd ${addons} && ruff format m/a.py`)).toEqual([`${addons}/m/a.py`])
    expect(writes(`git -C ${addons} checkout -- m/a.py`)).toEqual([`${addons}/m/a.py`])
    expect(writes(`bash -c "sed -i s/a/b/ ${WT}/a.py"`)).toEqual([`${WT}/a.py`])
    // a scratch script given the code, a patch applied, a launcher, find and xargs
    expect(writes(`python3 /tmp/s/patch.py ${WT}/m/models/a.py`)).toEqual([`${WT}/m/models/a.py`])
    expect(writes(`uvx ruff format ${WT}/a.py; uv run black ${addons}/m/a.py; python3 -m isort ${WT}/b.py`)).toEqual([
      `${WT}/a.py`,
      `${addons}/m/a.py`,
      `${WT}/b.py`,
    ])
    expect(writes(`cat <> ${WT}/m/x.py`)).toEqual([`${WT}/m/x.py`])
    // the targets a script writes: every value of a name it reassigns, the literals a function is given
    expect(
      writes(`cd ${addons} && python3 - <<'EOF'\np='m/a.py'\nopen(p,'w').write(s)\np='m/b.py'\nopen(p,'w').write(s)\nEOF`),
    ).toEqual([`${addons}/m/a.py`, `${addons}/m/b.py`])
    // a parameter's values come from the calls: the effect check's
    expect(
      writes(`cd ${addons} && python3 - <<'EOF'\ndef edit(p, pairs):\n    open(p,'w').write(s)\nedit('m/a.py', [])\np='m/b.py'\nopen(p,'w').write(s)\nEOF`),
    ).toEqual([])
    expect(writes(`cd ${WT} && sed -i 's/Foo/Bar/' m/readme/DESCRIPTION.rst`)).toEqual([`${WT}/m/readme/DESCRIPTION.rst`])
    // reads, checks, logs and the tooling write no code
    for (const command of [
      `grep -n x ${WT}/a.py; cat ${addons}/m/a.py | head`,
      `sed -n 1,9p ${addons}/m/a.py`,
      `python3 - <<'EOF'\nprint(open('${WT}/a.py').read())\nEOF`,
      `python3 .claude/skills/find-code/lsp.py who x ${addons}/m/a.py`,
      `S=/tmp/s; cp ${addons}/m/models/a.py $S/a.py`,
      `cd ${addons} && ruff check m/a.py && ruff format --check m/a.py`,
      `git -C ${addons} diff -- m/a.py; git -C ${addons} add -A && git -C ${addons} commit -m x`,
      `L=/p/.worktrees/_env/proj-9-x/test.log; bash wt-test.sh proj-9-x -u m > $L 2>&1 < /dev/null`,
      `wc -l < ${WT}/a.py`,
      `python3 - <<'EOF'\nopen('/tmp/s/body.md', 'w').write(s)\nEOF`,
      `echo x > /dev/null; cp ${addons}/m/a.py /tmp/x.py`,
      // a script that reads code and writes elsewhere, or only prints
      `python3 - <<'EOF'\nimport sys\nsys.stdout.write(open('${WT}/m/models/a.py').read()[:2000])\nEOF`,
      `python3 - <<'EOF'\nimport shutil\nprint(shutil.which('ruff'), open('${WT}/m/a.py').read())\nEOF`,
      `python3 - <<'EOF'\nsrc = open('${WT}/m/a.py').read()\nopen('/tmp/s/copy.txt', 'w').write(src)\nEOF`,
      `python3 - <<'EOF'\nimport json, glob\njson.dump(glob.glob('${WT}/**/*.py'), open('/tmp/s/f.json', 'w'))\nEOF`,
      // git, formatters and tools that change nothing
      `git -C ${addons} stash list; git -C ${addons} checkout -b x; git -C ${addons} reset --soft HEAD~1`,
      `black --version; isort -c ${WT}/a.py; autopep8 ${WT}/a.py; pre-commit install; python3 -m pytest ${WT}/a.py`,
      `perl -Mstrict -e 'print 1' ${WT}/a.py; python3 -Wignore -c "print(open('${WT}/a.py').read())"`,
    ]) {
      expect(writes(command)).toEqual([])
    }
    // a write whose file the text does not give is the effect check's: no guess
    for (const command of [
      `W=${WT}; python3 - "$W/models/a.py" <<'EOF'\nimport sys\nopen(sys.argv[1], 'w').write('x')\nEOF`,
      `cd ${addons} && ruff check --fix`,
      `git -C ${addons} apply --recount /tmp/s/fix.diff`,
      `find ${WT} -name '*.pyc' -delete; cd ${addons} && grep -l x m | xargs sed -i s/a/b/`,
      `git -C ${WT} diff --name-only | xargs ruff format --check`,
      `git -C ${WT} rebase origin/16.0; git -C ${WT} checkout 16.0`,
    ]) {
      expect(writes(command)).toEqual([])
    }
  })

  test("the effect check: the folders a command works in, a repository's changed code files and their state", () => {
    expect(commandDirs(`cd ${WT} && ruff format m/a.py; git -C /home/u/addons-wt/20.0-x status; cat $X/y.py > ${WT}/n/z.py`, '/p')).toEqual([
      '/p',
      WT,
      `${WT}/m/a.py`,
      `${WT}/m`,
      '/home/u/addons-wt/20.0-x',
      `${WT}/n/z.py`,
      `${WT}/n`,
    ])
    expect(enteredDirs(`D=/home/u/addons-wt/20.0-x; cd $D && ruff format m; git -C ${WT} status; E=${WT}/m; git -C $E diff`, '/p')).toEqual([
      '/home/u/addons-wt/20.0-x',
      WT,
      `${WT}/m`,
    ])
    expect(isCodeRepo(WT)).toBe(true)
    expect(isCodeRepo('/home/u/addons-wt/20.0-x')).toBe(true)
    expect(isCodeRepo('/p/.claude/worktrees/t')).toBe(false)
    expect(isCodeRepo('/tmp/claude-1/s')).toBe(false)
    const nameStatus = 'M\0m/models/a.py\0A\0m/readme/USAGE.rst\0D\0m/views/v.xml\0'
    const files = changedCodeFiles('/home/u/addons-wt/20.0-x', nameStatus, 'm/b.py\0notes.txt\0')
    expect(changedCodeFiles(WT, '', 'nest/\0m/x.py\0')).toEqual([{ path: 'm/x.py', exists: true }])
    expect(files).toEqual([
      { path: 'm/b.py', exists: true },
      { path: 'm/models/a.py', exists: true },
      { path: 'm/views/v.xml', exists: false },
    ])
    expect(codeState(files, ['h1', 'h2'])).toBe('m/b.py:h1\nm/models/a.py:h2\nm/views/v.xml:gone')
    // what only reads: the effect check skips the repositories it names
    for (const command of [
      `grep -rn x ${WT}/m | head`,
      `git -C ${WT} diff --name-only`,
      `sed -n 1,5p ${WT}/a.py`,
      'cat a.py > /dev/null',
      'grep -o x a.py',
      'git ls-files -o',
    ]) {
      expect(isReadOnlyCommand(command)).toBe(true)
    }
    for (const command of [
      `sed -i s/a/b/ ${WT}/a.py`,
      `git -C ${WT} commit -m x`,
      `echo x > ${WT}/a.py`,
      'ruff check m',
      'awk 1 a.py',
      `sort -o ${WT}/a.py b`,
      'uniq a.txt b.py',
      "sed -n 'w out.py' a.py",
      "sed 's/a/b/w out.py' a.py",
      'sed -n wout.py a.py',
      "sed -n '1w out.py' a.py",
      "sed 's/a/b/e' a.py",
      "sed --expression 's/a/b/' --expression '1w w.py' in.txt",
      'sed -f fix.sd a.py',
      "sed -e's/a/b/w out.py' a.py",
      "sed -n -e '1p' -e'1w o.py' a.py",
      'sed -fa.sd x.py',
      "sed -n -e'wnotes.py' a.py",
      "sed -e'e touch a.py' x",
      "sed -n --expr='1w c.py' a.txt",
      "sed -l 80 's/a/b/w out.py' a.py",
      'sort -uo out.py in.py',
      'git diff --output=x.py',
      'git config --file x.cfg a.b c',
      'rg --pre cat x',
    ]) {
      expect(isReadOnlyCommand(command)).toBe(false)
    }
  })

  test('a test run: the command enables the tests, or prints the result line without only reading a log', () => {
    expect(isTestRun('odoo -c x -u m --test-enable --test-tags /m', '')).toBe(true)
    expect(isTestRun('bash run-tests.sh db /m:TestX', GREEN)).toBe(true)
    expect(isTestRun('T20_LOG=/tmp/a.log /p/run-tests.sh db /m', GREEN)).toBe(true)
    expect(isTestRun('bash run-tests.sh db /m:TestX', 'nothing ran')).toBe(false)
    for (const command of ['cat /tmp/a.log', 'tail -n 5 /tmp/a.log', 'grep -E result /tmp/a.log', 'X=1 cat /tmp/a.log']) {
      expect(isTestRun(command, GREEN)).toBe(false)
    }
    expect(taskKeyIn(`run the pipeline for ${K}-1834 please`)).toBe(`${K}-1834`)
  })

  test('a release note file is a doc path, and only the note', () => {
    const note = `${WT}${RELEASE_NOTES_DIR}proj_12.html`
    expect(isDocPath(note)).toBe(true)
    expect(isDocPath(note.replace('/notes/', '/models/'))).toBe(false)
    expect(isDocPath(note.replace('.html', '.py'))).toBe(false)
  })

  test('a product code is no task key: task numbers carry no leading zero', () => {
    expect(taskKeysIn(`${K}-1791 ON HAND OF RAW-000123 BASE RESIN, ASM-004567`)).toEqual([`${K}-1791`])
    expect(taskKeyIn('RAW-000123 Base Resin')).toBe('')
    const run = addTasks(newRun(`${K}-1791`, 0), [`${K}-1791`], 0)
    expect(addTasks(run, ['CAP-000045 capacitor'], 1)).toBe(run)
  })

  test('a task key is the ticket prefix and a number: a month column, a standard, another project is none', () => {
    const prose = `${K}-1909 THREE TICKS (SCREENSHOT: MONTH COLUMNS JAN-2026.., ISO-9001, BP-33)`
    expect(taskKeysIn(prose)).toEqual(HAS_PREFIX ? [`${K}-1909`] : [`${K}-1909`, 'JAN-2026', 'ISO-9001', 'BP-33'])
  })

  test("a key in a path or a file name names a task's files, not a task", () => {
    const prose = `${K}-12 FIXES SCRIPTS/${K}-90/CHECK.PY, ${K}-91.MD, ${K}-94/X AND C:\\${K}-92\\X; SEE ${K}-13.`
    expect(taskKeysIn(prose)).toEqual([`${K}-12`, `${K}-13`])
    expect(taskKeyIn(`SCRIPTS/${K}-90/CHECK.PY`)).toBe('')
    // a link that ends in a key, and keys parted by a slash, stay keys
    expect(taskKeysIn(`HTTPS://ODOO.EXAMPLE.COM/TASKS/${K}-21 ${K}-1844/${K}-1845 ${K}-30/31 ${K}-12.1`)).toEqual([
      `${K}-21`,
      `${K}-1844`,
      `${K}-1845`,
      `${K}-30`,
      `${K}-12`,
    ])
  })

  test('a task of each project the prefixes name is a task key', () => {
    const other = TICKET_PREFIXES[1]
    if (other === undefined) return
    expect(taskKeysIn(`${K}-1909 and ${other}-21, not JAN-2026`)).toEqual([`${K}-1909`, `${other}-21`])
    expect(taskKeyIn(`${other.toLowerCase()}-21 admin lists`.toUpperCase())).toBe(`${other}-21`)
  })

  test('a project that keeps kb takes a kb task as KB-<id>; one without kb does not', () => {
    expect(TASK_PREFIXES.filter(prefix => prefix === 'KB').length).toBeLessThanOrEqual(1)
    // where KB is a ticket prefix, KB-1 is an Odoo task, kb kept or not
    if (TICKET_PREFIXES.includes('KB')) expect(isKbKey('KB-1')).toBe(false)
    if (!HAS_PREFIX || TICKET_PREFIXES.includes('KB')) return
    const block = `KB-1881 KB-1885 ${K}-1909, NOT JAN-2026`
    expect(taskKeysIn(block)).toEqual(['KB-1881', 'KB-1885', `${K}-1909`])
    expect(taskKeyIn('kb-1874 theme trial'.toUpperCase())).toBe('KB-1874')
    // a kb task has no record in Odoo to open by its key
    expect([isKbKey('KB-1881'), isKbKey(`${K}-1909`)]).toEqual([true, false])
  })

  test('the PR guard reads the command the shell runs, not the text it carries', () => {
    const runs = [
      'gh pr create --fill',
      'cd /p/.worktrees/proj-9-x && gh pr create --fill',
      'GH_REPO=acme/addons gh pr create --fill',
      'url=$(gh pr create --fill) && echo "$url"',
      'echo "opened: $(gh pr create --fill)"',
      'echo `gh pr create --fill`',
      "bash -lc 'gh pr create --fill'",
      '/usr/bin/gh pr create --fill',
      'gh pr new --fill',
      'gh pr -R acme/addons create --fill',
      'timeout 60 gh pr create --fill 2>&1',
      'git push -u origin HEAD\ngh pr create --fill',
      `gh pr create --title "x" --body "$(cat <<'EOF'\nIt doesn't (quite) close it\nEOF\n)"`,
      "bash <<'EOF'\ngh pr create --fill\nEOF",
    ]
    const carries = [
      'kb add "the guard refused gh pr create in a quoted note" --scope acme-odoo-16',
      "kb append 12 --body-file - <<'EOF'\nthen gh pr create was refused\nEOF",
      "git commit -m 'gh pr create waits for QC'",
      'grep -n "gh pr create" SKILL.md',
      'echo gh pr create',
      'gh pr view 12 && gh pr list',
      '# gh pr create comes later\ngit status',
      `kb add "$(printf '%s' 'gh pr create')"`,
    ]
    expect(carries.filter(command => isPrCreate(command))).toEqual([])
    expect(runs.filter(command => !isPrCreate(command))).toEqual([])
  })

  test('the folder a gh pr create runs in: the last cd before it, else where the shell stands', () => {
    for (const [command, dir] of [
      ['gh pr create --fill', '/p'],
      [`cd ${WT} && git push && gh pr create --fill`, WT],
      [`W=${WT}; cd $W; gh -R acme/addons pr new --fill; cd /tmp`, WT],
      [`cd ${WT}/m; URL=$(gh pr create --fill)`, `${WT}/m`],
    ] as const) {
      expect([command, prCreateDir(command, '/p')]).toEqual([command, dir])
    }
  })

  test('a stray key a run was saved with leaves its block', () => {
    const stray: BlockTask = { key: 'JAN-2026', title: '', state: 'pending', at: 0, url: '' }
    const task: BlockTask = { key: `${K}-1909`, title: 'forecast', state: 'active', at: 1, url: '' }
    const kept = withoutStrayTasks({ ...newRun(`${K}-1909`, 0), tasks: [stray, task] })
    expect(kept.tasks?.map(each => each.key)).toEqual(HAS_PREFIX ? [`${K}-1909`] : ['JAN-2026', `${K}-1909`])
    const clean = addTasks(newRun(`${K}-1`, 0), [`${K}-1`], 0)
    expect(withoutStrayTasks(clean)).toBe(clean)
  })

  test('a block: its keys, titles and states', async () => {
    expect(taskKeysIn(`block ${K}-1844, ${K}-1845 and ${K}-1441, again ${K}-1844`)).toEqual([`${K}-1844`, `${K}-1845`, `${K}-1441`])
    let run = addTasks(newRun(`${K}-1`, 0), [`${K}-1`, `${K.toLowerCase()}-2 rename the field`, 'not a key'], 1)
    expect(run.tasks?.map(task => [task.key, task.title, task.state])).toEqual([
      [`${K}-1`, '', 'pending'],
      [`${K}-2`, 'rename the field', 'pending'],
    ])
    expect(addTasks(run, [`${K}-1`], 2)).toBe(run)
    run = moveTasks(moveTasks(run, [`${K}-1`, `${K}-3`], 'active', 3), [`${K}-1`], 'done', 4)
    expect(run.tasks?.map(task => task.state)).toEqual(['done', 'pending', 'active'])
    expect(blockLine(run)).toBe('1/3 done · 1 in work · 1 pending')
    expect(blockLine(newRun(`${K}-1`, 0))).toBe('')
  })

  test('a task link opens only a record in the production web client', async () => {
    const web = 'https://erp.example.com/web'
    const record = `${web}#id=1&model=project.task&view_type=form`
    expect(taskUrlIn(`${K}-1 title ${record}`, web)).toBe(record)
    expect(taskUrlIn(`${K}-1 ${web}site#id=1`, web)).toBe('')
    expect(taskUrlIn(`${K}-1 https://evil.example.com/web#id=1`, web)).toBe('')
    expect(taskUrlIn(`${K}-1 ${record}`, '')).toBe('')
    const run = addTasks(newRun(`${K}-1`, 0), [`${K}-1 add the export button ${record}`], 1, web)
    expect(run.tasks?.[0]).toMatchObject({ key: `${K}-1`, title: 'add the export button', url: record })
  })

  test('phases and verdicts refuse what their gates do not allow', async () => {
    let run = newRun(`${K}-1`, 0)
    expect(typeof enterPhase(run, 2, '', 1)).toBe('string')
    expect(newRun(`${K}-1`, 0, false).status?.isOpen).toBe(true)
    run = openGate(openGate(run, 'status', 'sent', 1), 'grill', 'confirmed', 1)
    const entered = enterPhase(run, 2, '', 2)
    expect(typeof entered).not.toBe('string')
    if (typeof entered === 'string') return
    expect(typeof recordVerdict(entered, 'pass', 'x', 3)).toBe('string')
    const ready = { ...entered, seq: 3, lastChange: 1, lastReview: 2, lastGreen: 3, lastJudge: 3, isJudgeClean: true }
    const passed = recordVerdict(ready, 'pass', 'QC gate: PASS', 4)
    if (typeof passed === 'string') throw new Error(passed)
    expect(qcHolds(passed)).toBe(true)
    expect(qcHolds({ ...passed, lastChange: passed.seq + 1 })).toBe(false)
    expect(typeof enterPhase({ ...passed, lastChange: passed.seq + 1 }, 6, '', 5)).toBe('string')
  })

  test('a fix round is dev work after a review; the next task of a block counts afresh', () => {
    const open = openGate(openGate(newRun(`${K}-1`, 0), 'status', 'sent', 1), 'grill', 'confirmed', 1)
    const dev = enterPhase(open, 2, '', 2)
    if (typeof dev === 'string') throw new Error(dev)
    expect(isNewRound(dev)).toBe(false)
    let run = startRound({ ...dev, phase: 3, seq: 5, lastReview: 5 })
    expect([run.fixRounds, isNewRound(run), roundsLine(run)]).toEqual([1, false, 'fix rounds: 1'])
    run = { ...run, seq: 9, lastReview: 9 }
    expect(isNewRound(run)).toBe(true)
    expect(isNewRound({ ...run, phase: 4 })).toBe(false)
    const back = enterPhase(run, 2, '', 10)
    if (typeof back === 'string') throw new Error(back)
    expect(back.fixRounds).toBe(1)
    const next = enterPhase({ ...run, phase: 5, qc: { isOpen: true, how: 'pass', at: 1 }, qcSeq: 10 }, 2, `${K}-2`, 11)
    if (typeof next === 'string') throw new Error(next)
    expect([next.fixRounds, isNewRound(next)]).toEqual([0, false])
    // back through Phase 1, or Phases 4 and 5, to Phase 2 with no QC pass the rounds stay counted
    for (const from of [1, 4, 5]) {
      const back2 = enterPhase({ ...run, phase: from, qc: { isOpen: false, how: 'blocking', at: 1 }, qcSeq: 10 }, 2, '', 12)
      if (typeof back2 === 'string') throw new Error(back2)
      expect(back2.fixRounds).toBe(1)
    }
  })

  test('a child takes only gates the person opened in a mother in progress or ended at the hand-off', () => {
    const mother = openGate(openGate(newRun(`${K}-9`, 0), 'status', 'sent', 1), 'grill', 'confirmed by you', 1)
    expect(isMotherRunFor(mother, `${K}-9`)).toBe(true)
    expect(isMotherRunFor(mother, `${K}-8`)).toBe(false)
    expect(isMotherRunFor(mother, '')).toBe(false)
    expect(isMotherRunFor(openGate(newRun(`${K}-9`, 0), 'status', 'sent', 1), `${K}-9`)).toBe(false)
    expect(isMotherRunFor(addTasks(mother, [`${K}-10`], 2), `${K}-10`)).toBe(true)
    // ended at the hand-off it still lends its gates; ended at Phase 7 or by the person it lends none
    const handed = handOff(mother, 3)
    if (typeof handed === 'string') throw new Error(handed)
    expect([handed.isDone, handed.handedOffAt, isHandedOff(handed)]).toEqual([true, 3, true])
    expect(isMotherRunFor(handed, `${K}-9`)).toBe(true)
    const block = handOff(addTasks(mother, [`${K}-10`], 2), 3)
    if (typeof block === 'string') throw new Error(block)
    expect(isMotherRunFor(block, `${K}-10`)).toBe(true)
    // released by the person, it lends nothing more and gates nothing
    const { handedOffAt: _released, ...released } = handed
    expect([isHandedOff(released), isMotherRunFor(released, `${K}-9`)]).toEqual([false, false])
    expect(isMotherRunFor({ ...mother, isDone: true }, `${K}-9`)).toBe(false)
    expect(isMotherRunFor({ ...mother, phase: 7, isDone: true }, `${K}-9`)).toBe(false)

    const child = takeGates(newRun(`${K}-9`, 5), handed, 'sid-mother-1', 6)
    expect(closedForDev(child)).toEqual([])
    expect(child.grill).toEqual({ isOpen: true, how: `confirmed by you, taken from the ${K}-9 run of session sid-moth`, at: 6, from: 'sid-mother-1' })
    expect([child.mother, child.qc]).toEqual(['sid-mother-1', null])
    // a gate taken from another run is never passed on: a child is no mother
    expect(isMotherRunFor(child, `${K}-9`)).toBe(false)
    const own = takeGates(openGate(newRun(`${K}-9`, 5), 'grill', 'confirmed here', 5), mother, 'sid-mother-1', 6)
    expect([own.grill?.how, own.grill?.from, own.status?.from]).toEqual(['confirmed here', undefined, 'sid-mother-1'])
    expect(typeof enterPhase(child, 2, '', 7)).not.toBe('string')
    expect(String(enterPhase(child, 6, '', 7))).toContain('gh pr create is refused')
    // the child carries the run to Phase 7 on its own QC pass, and hands off nothing
    expect(String(enterPhase(child, 7, '', 7))).toContain('Phase 7 is refused until the QC gate passes')
    const passed = recordVerdict({ ...child, seq: 3, lastChange: 1, lastReview: 2, lastGreen: 3, lastJudge: 3, isJudgeClean: true }, 'pass', 'QC gate: PASS', 8)
    if (typeof passed === 'string') throw new Error(passed)
    const closed = enterPhase(passed, 7, '', 9)
    if (typeof closed === 'string') throw new Error(closed)
    expect(closed.isDone).toBe(true)
    expect(String(handOff(child, 9))).toContain('so it is a child')

    // no Phase 7 for a mother: nothing of another session's run opens it, its own QC pass alone does
    expect(String(enterPhase(mother, 7, '', 8))).toContain('Phase 7 is refused until the QC gate passes')
    // a run that developed hands off nothing: ending it would leave its PR ungated
    expect(String(handOff({ ...mother, phase: 3 }, 4))).toContain('this run has developed')
    expect(typeof handOff({ ...mother, phase: 2 }, 4)).not.toBe('string')
    expect(String(handOff({ ...mother, phase: 2, seq: 1, lastChange: 1 }, 4))).toContain('this run has developed')
    expect(String(handOff(openGate(newRun(`${K}-9`, 0), 'status', 'sent', 1), 4))).toContain('the hand-off is refused, the grill alignment gate is closed')

    expect([isChildArgs(`child ${K}-9`), isChildArgs(` Child ${K}-9 ${K}-10`)]).toEqual([true, true])
    expect([isChildArgs(`${K}-9 child`), isChildArgs('children of the block'), isChildArgs('')]).toEqual([false, false, false])
  })

  test('a call names the holdout store when an Odoo MCP call carries its model, table or task fields', () => {
    const search = { model: 'project.holdout.scenario', domain: '[["task_id", "=", 7]]' }
    expect(connectorModel('mcp__odoo__search_read', search)).toBe('project.holdout.scenario')
    expect(connectorModel('mcp__pipeline-gates__gates', { model: 'x' })).toBe(null)
    expect(connectorModel('Bash', { command: 'x' })).toBe(null)
    expect(namesHoldout('mcp__0f1e__search_read', search)).toBe(true)
    expect(namesHoldout('mcp__odoo__execute', { model: 'ir.model', method: 'search_read', args: '[[["model", "=", "project.holdout.result"]]]' })).toBe(true)
    expect(namesHoldout('mcp__odoo__read', { model: 'project.task', ids: '[7]', fields: '["holdout_result_ids"]' })).toBe(true)
    expect(namesHoldout('mcp__odoo__search_read', { model: 'ir.attachment', domain: '[["res_model", "=", "project_holdout_scenario"]]' })).toBe(true)
    // the task's own reads, a case named "from holdout", a tool with no model, a shell command: none
    expect(namesHoldout('mcp__odoo__read', { model: 'project.task', ids: '[7]', fields: '["brief"]' })).toBe(false)
    expect(namesHoldout('mcp__odoo__create', { model: 'project.task.testcase', values: '{"name": "from holdout: a receipt keeps its file"}' })).toBe(false)
    expect(namesHoldout('mcp__kb__write_journal', { text: 'project.holdout.scenario added' })).toBe(false)
    expect(namesHoldout('Bash', { command: 'echo project.holdout.scenario' })).toBe(false)
  })

  test('the test case changes of an Odoo call: on the model, through execute, through a task', () => {
    const tc = 'project.task.testcase'
    expect(caseOps('mcp__o__search_read', { model: tc, domain: '[]' })).toEqual([])
    expect(caseOps('mcp__o__create', { model: tc, values: '{"task_id": 7, "name": "n"}' })).toEqual([{ kind: 'create', values: { task_id: 7, name: 'n' }, method: 'create' }])
    expect(caseOps('mcp__o__create', { model: tc, values: { name: 'object values' } })).toEqual([{ kind: 'create', values: { name: 'object values' }, method: 'create' }])
    expect(caseOps('mcp__o__write', { model: tc, ids: '[1]', values: '{"state": "passed"}' })).toEqual([{ kind: 'write', values: { state: 'passed' }, method: 'write' }])
    expect(caseOps('mcp__o__write', { model: tc, updates: '[{"id": 1, "values": {"name": "x"}}, {"id": 2, "values": {"state": "failed"}}]' })).toEqual([
      { kind: 'write', values: { name: 'x' }, method: 'write' },
      { kind: 'write', values: { state: 'failed' }, method: 'write' },
    ])
    expect(caseOps('mcp__o__unlink', { model: tc, ids: '[1]' })).toEqual([{ kind: 'unlink', values: {}, method: 'unlink' }])
    expect(caseOps('mcp__o__execute', { model: tc, method: 'write', args: '[[1], {"comments": "c"}]' })).toEqual([{ kind: 'write', values: { comments: 'c' }, method: 'write' }])
    expect(caseOps('mcp__o__execute', { model: tc, method: 'action_set_passed', args: '[[1]]' })).toEqual([{ kind: 'other', values: {}, method: 'action_set_passed' }])
    expect(caseOps('mcp__o__execute', { model: tc, method: 'search_count', args: '[[]]' })).toEqual([])
    // a task's testcase_ids commands are test case changes too; a task write without them is none
    expect(caseOps('mcp__o__write', { model: 'project.task', ids: '[7]', values: '{"testcase_ids": [[1, 5, {"state": "passed"}], [0, 0, {"name": "new"}], [2, 6], [6, 0, [5]]]}' })).toEqual([
      { kind: 'write', values: { state: 'passed' }, method: 'write' },
      { kind: 'create', values: { name: 'new' }, method: 'create' },
      { kind: 'unlink', values: {}, method: 'unlink' },
      { kind: 'write', values: { task_id: true }, method: 'write' },
    ])
    expect(caseOps('mcp__o__write', { model: 'project.task', ids: '[7]', values: '{"name": "t"}' })).toEqual([])
    expect(caseOps('mcp__o__write', { model: 'res.partner', ids: '[7]', values: '{"state": "x"}' })).toEqual([])
  })

  test('who changes a test case: the rows of the confirmed table, one by one', () => {
    const reading = newRun(`${K}-1`, 0)
    const developing = { ...reading, phase: 2, developed: true }
    const handed = { ...reading, isDone: true, handedOffAt: 5 }
    expect([caseRole('judge', developing), caseRole('scenario-writer', reading), caseRole('', reading)]).toEqual(['judge', 'writer', 'reading'])
    expect([caseRole('dev', developing), caseRole('', handed), caseRole('', null), caseRole('', { ...reading, isDone: true })]).toEqual([
      'developing',
      'handedOff',
      'free',
      'free',
    ])
    const create = (values: Record<string, unknown>) => [{ kind: 'create' as const, values, method: 'create' }]
    const write = (values: Record<string, unknown>) => [{ kind: 'write' as const, values, method: 'write' }]
    const unlink = [{ kind: 'unlink' as const, values: {}, method: 'unlink' }]
    const other = [{ kind: 'other' as const, values: {}, method: 'action_set_passed' }]
    const text = { name: 'n', steps_to_execute: '<ol/>', expected_results: '<p/>' }
    // the session in task reading: create, edit text, delete; no state
    expect([caseRefusal('reading', create(text)), caseRefusal('reading', write(text)), caseRefusal('reading', unlink)]).toEqual(['', '', ''])
    expect(caseRefusal('reading', create({ ...text, state: 'not_run', comments: '' }))).toBe('')
    expect(caseRefusal('reading', write({ state: 'passed' }))).toContain('only the judge records')
    expect(caseRefusal('reading', other)).toContain('only the judge records')
    // the session that develops: new cases only, test_reference as information
    expect(caseRefusal('developing', create(text))).toBe('')
    expect(caseRefusal('developing', create({ ...text, state: 'passed', verification_kind: 'manual' }))).toContain('state, verification_kind')
    expect(caseRefusal('developing', write({ name: 'reworded' }))).toContain('changes no existing case')
    expect(caseRefusal('developing', write({ test_reference: '/m:TestX' }))).toBe('')
    expect(caseRefusal('developing', write({ comments: 'my evidence' }))).toContain('changes no existing case')
    expect(caseRefusal('developing', unlink)).toContain('no case is deleted')
    expect(caseRefusal('developing', other)).toContain('only the judge records')
    // the judge: results, verification and comments; the "from holdout" copy; never case text, never a delete
    expect(caseRefusal('judge', write({ state: 'failed', verification_kind: 'judge', comments: 'step 2: saw the old total' }))).toBe('')
    expect(caseRefusal('judge', write({ state: 'passed', name: 'better words' }))).toContain('never name')
    expect(caseRefusal('judge', create({ ...text, is_from_holdout: true, state: 'failed', verification_kind: 'judge' }))).toBe('')
    expect(caseRefusal('judge', create(text))).toContain('from holdout')
    expect(caseRefusal('judge', unlink)).toContain('deletes no case')
    expect(caseRefusal('judge', other)).toContain('calls no other method')
    // the scenario-writer and a handed-off session write no case; with no run only the result is gated
    expect(caseRefusal('writer', create(text))).toContain('scenario-writer')
    expect(caseRefusal('handedOff', create(text))).toContain('handed its run off')
    expect([caseRefusal('free', write(text)), caseRefusal('free', unlink)]).toEqual(['', ''])
    expect(caseRefusal('free', write({ state: 'waiting' }))).toContain('only the judge records')
  })

  test('on a task the judge only files a High ticket, raises one to High, and posts a note', () => {
    const task = (verb: string, input: Record<string, unknown>) => judgeTaskRefusal(`mcp__odoo__${verb}`, { model: 'project.task', ...input })
    expect(task('create', { values: '{"name": "The total skips the last line", "task_type": "bug", "priority_level": "3"}' })).toBe('')
    expect(task('write', { ids: [7], values: { priority_level: '4' } })).toBe('')
    expect(task('execute', { method: 'write', args: '[[7], {"priority_level": "3"}]' })).toBe('')
    expect(task('message_post', { ids: [7], body: 'Raised to High' })).toBe('')
    expect(task('execute', { method: 'message_post', args: '[[7]]' })).toBe('')
    expect(task('read', { ids: [7], fields: ['brief'] })).toBe('')
    expect(judgeTaskRefusal('mcp__odoo__write', { model: 'project.task.testcase', ids: [1], values: { state: 'failed' } })).toBe('')
    for (const refused of [
      task('create', { values: '{"name": "no priority"}' }),
      task('create', { values: [{ priority_level: '3' }, { priority_level: '1' }] }),
      task('create', { values: 'no json' }),
      task('write', { ids: [7], values: { priority_level: '1' } }),
      task('write', { ids: [7], values: { priority_level: '3', stage_id: 4 } }),
      task('write', { ids: [7] }),
      task('unlink', { ids: [7] }),
      task('execute', { method: 'copy', args: '[[7], {"priority_level": "3"}]' }),
      task('execute', { method: 'toggle_active', args: '[[7]]' }),
    ]) {
      expect(refused).toContain('this task change is refused')
    }
  })

  test('the judge prompt is the template: slug, URL, task keys of the run, module names', () => {
    const run = addTasks(newRun(`${K}-9`, 0), [`${K}-10`], 1)
    const prompt = (lines: Partial<Record<'slug' | 'url' | 'tasks' | 'modules', string>>) =>
      [
        JUDGE_PROMPT_HEAD,
        `slug: ${lines.slug ?? 'proj-9-x'}`,
        `url: ${lines.url ?? 'http://wt_proj_9_x_121426.localhost:2701/web'}`,
        `tasks: ${lines.tasks ?? `${K}-9 ${K}-10`}`,
        `modules: ${lines.modules ?? 'acme_sale acme_stock'}`,
      ].join('\n')
    expect(judgePromptProblem(prompt({}), run)).toBe('')
    expect(judgePromptProblem(`\n${prompt({ modules: 'none' })}\n`, run)).toBe('')
    expect(judgePromptProblem(prompt({ tasks: `${K}-9, ${K}-10` }), run)).toBe('')
    expect(judgePromptProblem(`${prompt({})}\nThe bug was in the compute, look at line 40.`, run)).toContain('five lines')
    expect(judgePromptProblem(prompt({}).replace(JUDGE_PROMPT_HEAD, 'Judge it, mind the compute.'), run)).toContain('five lines')
    expect(judgePromptProblem(prompt({ slug: 'Proj 9' }), run)).toContain('slug')
    expect(judgePromptProblem(prompt({ url: 'http://wt.localhost:2701/web?hint=compute' }), run)).toContain('url')
    expect(judgePromptProblem(prompt({ tasks: `${K}-9 fix the compute` }), run)).toContain('tasks')
    expect(judgePromptProblem(prompt({ tasks: `${K}-8` }), run)).toContain('not a task of this run')
    expect(judgePromptProblem(prompt({ tasks: `${K}-8` }), null)).toBe('')
    expect(judgePromptProblem(prompt({ modules: 'Acme_Sale' }), run)).toContain('modules')
    expect(judgePromptProblem(prompt({ modules: 'acme_sale (the compute)' }), run)).toContain('modules')
  })

  test('the judge sees the env, never the source: no worktree read, no git or gh, no file edit', () => {
    const wt = '/p/.worktrees/proj-9-x'
    for (const [tool, input] of [
      ['Read', { file_path: `${wt}/acme_sale/models/sale.py` }],
      ['Grep', { pattern: 'def _compute', path: wt }],
      ['Glob', { pattern: '**/*.py', path: '.worktrees/proj-9-x' }],
      ['Bash', { command: `git -C ${wt} diff origin/16.0` }],
      ['Bash', { command: 'git log -5' }],
      ['Bash', { command: 'cd /p && gh pr diff 77' }],
      ['Bash', { command: 'bash -c "git show HEAD"' }],
      ['Bash', { command: `cat ${wt}/acme_sale/models/sale.py` }],
      // an env's folder in a variable names its files only: not the farm, a listing, a glob, a test log
      ['Bash', { command: 'E=/p/.worktrees/_env/proj-9-x; cat $E/data/addons/16.0/acme_sale/models/sale.py' }],
      ['Bash', { command: 'E=/p/.worktrees/_env/proj-9-x; ls $E' }],
      ['Bash', { command: 'E=/p/.worktrees/_env/proj-9-x; tail ${E}/test.log' }],
      ['Bash', { command: 'E=/p/.worktrees/_env/proj-9-x; cat "$E"/*.log' }],
      ['Bash', { command: 'E=/p/.worktrees/_env/proj-9-x; cat ${E%/_env*}/proj-9-x/acme_sale/models/sale.py' }],
      ['Bash', { command: 'E=/p/.worktrees/_env/proj-9-x; bash -c "cat $E/init.log"' }],
      ['Bash', { command: 'E=/p/.worktrees/_env/proj-9-x python3 /tmp/read.py' }],
      ['Bash', { command: 'E=/p/.worktrees/proj-9-x; cat $E/acme_sale/models/sale.py' }],
      ['Bash', { command: 'cd /p/.worktrees/_env/proj-9-x && cat odoo.conf' }],
      ['Bash', { command: `odoo shell -c conf <<'PY'\nprint(open('${wt}/acme_sale/models/sale.py').read())\nPY` }],
      ['Write', { file_path: '/tmp/x.py', content: 'x' }],
      ['Edit', { file_path: '/p/docs/a.md', old_string: 'a', new_string: 'b' }],
    ] as const) {
      expect(judgeToolProblem(tool, input as Record<string, unknown>)).not.toBe('')
    }
    for (const [tool, input] of [
      ['Bash', { command: 'bash /p/.claude/skills/worktree-env/scripts/wt-browser.sh proj-9-x snapshot' }],
      ['Bash', { command: `odoo shell -c /p/.worktrees/_env/proj-9-x/odoo.conf --no-http <<'PY'\nprint(env['sale.order'].search_count([]))\nPY` }],
      ['Bash', { command: 'E=$PROJ_DIR/.worktrees/_env/proj-9-x; cat $E/port $E/db; grep -v passw "${E}/odoo.conf"; tail -5 $E/odoo.log' }],
      ['Bash', { command: 'E=/p/.worktrees/_env/proj-9-x/\nDB=$(cat $E/db)\nodoo shell -c $E/odoo.conf -d $DB <<PY\nprint(1)\nPY' }],
      ['Read', { file_path: '/p/.worktrees/_env/proj-9-x/browser/step-2.png' }],
      ['mcp__odoo__search_read', { model: 'project.task.testcase', domain: '[]' }],
      ['ToolSearch', { query: 'select:mcp__odoo__write' }],
    ] as const) {
      expect(judgeToolProblem(tool, input as Record<string, unknown>)).toBe('')
    }
  })

  test("the judge's verdict is its JUDGE: closing line, clean only with blocking: none", () => {
    const line = 'JUDGE: 9 passed · 1 failed · 0 not run · 0 waiting · 0 disputed · from holdout 0 · blocking: 41'
    expect(judgeLineOf(`report\n\n${line}\n`)).toBe(line)
    expect(judgeLineOf('report\n**JUDGE: 9 passed · blocking: none**')).toBe('JUDGE: 9 passed · blocking: none')
    expect(judgeLineOf(`${line}\nThat is all.`)).toBe('')
    expect([isCleanJudgeLine(line), isCleanJudgeLine(line.replace('41', 'none')), isCleanJudgeLine('JUDGE: blocking: none')]).toEqual([false, true, true])
    expect(isCleanJudgeLine('JUDGE: 3 passed · blocking: none of the cases, 1 not run')).toBe(false)
    const run = judged({ ...newRun(`${K}-1`, 0), seq: 4, lastChange: 4 }, `x\n${line}`)
    expect([run.lastJudge, run.isJudgeClean, run.judgeLine]).toEqual([6, false, line])
    expect(recordJudge(run, 'a-judge', 'no verdict at all')).toEqual(run)
    // a judge that finished starts the next fix round as a review does: one count for both
    expect(isNewRound(judged({ ...newRun(`${K}-1`, 0), phase: 3, seq: 4, roundSeq: 4 }, line))).toBe(true)
  })

  test('a run develops for good: the grill press, a step back to Phase 1 and a child in Phase 0', () => {
    const run = openGate(openGate(newRun(`${K}-1`, 0), 'status', 'sent', 1), 'grill', 'confirmed', 1)
    const pressed = enterPhase(run, 2, '', 2)
    if (typeof pressed === 'string') throw new Error(pressed)
    // the grill press enters Phase 2 in the middle of task reading: the cases may still be edited
    expect([hasDeveloped(pressed), caseRole('', pressed)]).toEqual([false, 'reading'])
    expect([hasDeveloped({ ...pressed, developed: true }), hasDeveloped({ ...pressed, seq: 3, lastChange: 3 })]).toEqual([true, true])
    const inQc = enterPhase({ ...pressed, developed: true }, 3, '', 3)
    if (typeof inQc === 'string') throw new Error(inQc)
    const back = enterPhase({ ...inQc, developed: false }, 1, '', 4)
    if (typeof back === 'string') throw new Error(back)
    // back in Phase 1 after the QC gate: still the session that develops
    expect([back.phase, caseRole('', back)]).toEqual([1, 'developing'])
    expect(caseRole('', { ...newRun(`${K}-1`, 0), mother: 'sid-mother' })).toBe('developing')
    // a run with a dev agent spawned and no edit yet hands off nothing: the agent's edits would be refused
    expect(String(handOff({ ...pressed, developed: true }, 5))).toContain('this run has developed')
  })

  test("the judge's paths: the env's own files only, never its farm, data, folder or a glob", () => {
    for (const [tool, input] of [
      ['Read', { file_path: '/p/.worktrees/_env/proj-9-x/data/addons/16.0/acme_sale/models/sale.py' }],
      ['Grep', { pattern: 'def _compute', path: '/p/.worktrees' }],
      ['Grep', { pattern: 'x', path: '/p/.worktrees/_env/proj-9-x' }],
      ['Glob', { pattern: '**/*.py', path: '/p/.worktrees/_env/proj-9-x/' }],
      ['Bash', { command: 'cat /p/.worktrees/*/acme_sale/models/sale.py' }],
      ['Bash', { command: 'cd /p/.worktrees && cat proj-9-x/acme_sale/models/sale.py' }],
      ['Bash', { command: 'rg compute /p/.worktrees' }],
      ['Bash', { command: 'cat /p/.worktrees/_env/proj-9-x/data/addons/16.0/acme_sale/models/sale.py' }],
      ['Bash', { command: 'ls /p/.worktrees/_env/*/data' }],
      ['Read', { file_path: '/p/.worktrees/_env/proj-9-x/test.log' }],
      ['Read', { file_path: '/p/.worktrees/_env/proj-9-x/browser/../data/addons/16.0/acme_sale/models/sale.py' }],
      ['Bash', { command: 'cd /p/.worktrees/_env/proj-9-x/browser && cat ../data/addons/16.0/acme_sale/models/sale.py' }],
      ['Bash', { command: 'grep -rn "def _compute_total" .' }],
      ['Bash', { command: 'find $ODOO16_PROJECT_DIR -name sale.py | xargs cat' }],
      ['Bash', { command: 'rg --hidden _compute $ODOO16_PROJECT_DIR' }],
      ['Bash', { command: 'ls -R /p' }],
      ['Glob', { pattern: '**/sale.py' }],
      ['LS', { path: '/p' }],
      ['Bash', { command: 'rg --unrestricted --unrestricted compute .' }],
      ['Bash', { command: 'grep --directories=recurse compute .' }],
      ['Bash', { command: 'grep -d recurse compute .' }],
      ['Bash', { command: 'ugrep -r compute .' }],
      ['Bash', { command: 'ls | xargs grep -rn compute' }],
      ['Bash', { command: 'busybox find . -name sale.py' }],
      ['Bash', { command: 'cat /p/.w*/proj-9-x/acme_sale/models/sale.py' }],
      ['Read', { file_path: '/p/.worktrees/_env/proj-9-x/browser/PROJ-9_demo.js' }],
      ['Read', { file_path: '/p/.worktrees/_env/proj-9-x/browser/PROJ-9_demo.json' }],
      ['Monitor', { command: 'grep -rn compute .', description: 'watch' }],
    ] as const) {
      expect(judgeToolProblem(tool, input as Record<string, unknown>)).not.toBe('')
    }
    for (const [tool, input] of [
      ['Read', { file_path: '/p/.worktrees/_env/proj-9-x/odoo.log' }],
      ['Grep', { pattern: '/.worktrees/proj-9-x/acme_sale', path: '/p/.worktrees/_env/proj-9-x/odoo.log' }],
      ['Bash', { command: 'tail -50 $ODOO16_PROJECT_DIR/.worktrees/_env/proj-9-x/odoo.log' }],
      ['Bash', { command: 'odoo shell -c "$ODOO16_PROJECT_DIR/.worktrees/_env/${SLUG}/odoo.conf" --no-http' }],
      ['Bash', { command: 'grep -n Traceback /p/.worktrees/_env/proj-9-x/odoo.log' }],
      ['Glob', { pattern: '*.png', path: '/p/.worktrees/_env/proj-9-x/browser' }],
      ['Grep', { pattern: 'ERROR', path: '/p/.worktrees/_env/proj-9-x/odoo.log' }],
      ['Bash', { command: 'grep -d skip ERROR /p/.worktrees/_env/proj-9-x/odoo.log' }],
      ['Read', { file_path: '/p/.worktrees/_env/proj-9-x/browser/judge/case3.png' }],
    ] as const) {
      expect(judgeToolProblem(tool, input as Record<string, unknown>)).toBe('')
    }
  })

  test('more test case calls: execute create, copy, name_create, the delete verb, web reads, a task create, unreadable values', () => {
    const tc = 'project.task.testcase'
    expect(caseOps('mcp__o__execute', { model: tc, method: 'create', args: '[]', kwargs: '{"vals": {"name": "k", "state": "passed"}}' })).toEqual([
      { kind: 'create', values: { name: 'k', state: 'passed' }, method: 'create' },
    ])
    expect(caseOps('mcp__o__execute', { model: tc, method: 'copy', args: '[[5], {"task_id": 8}]' })).toEqual([{ kind: 'create', values: { task_id: 8 }, method: 'copy' }])
    expect(caseOps('mcp__o__execute', { model: tc, method: 'name_create', args: '["quick"]' })).toEqual([{ kind: 'create', values: { name: 'quick' }, method: 'name_create' }])
    expect(caseOps('mcp__o__delete', { model: tc, ids: '[5]' })).toEqual([{ kind: 'unlink', values: {}, method: 'delete' }])
    expect(caseOps('mcp__o__execute', { model: tc, method: 'web_search_read', args: '[[]]' })).toEqual([])
    expect(caseOps('mcp__o__create', { model: 'project.task', values: '{"name": "t", "testcase_ids": [[0, 0, {"name": "c", "state": "passed"}]]}' })).toEqual([
      { kind: 'create', values: { name: 'c', state: 'passed' }, method: 'create' },
    ])
    // values that are no JSON pass for no one: what they set cannot be read
    const unreadable = caseOps('mcp__o__write', { model: tc, ids: '[5]', values: '{"state": "passed", "test_reference": NaN}' })
    expect(caseRefusal('developing', unreadable)).toContain('refused')
    expect(caseRefusal('free', unreadable)).toContain('only the judge records')
    expect(caseRefusal('judge', unreadable)).toContain('never')
    const nanArgs = caseOps('mcp__o__execute', { model: tc, method: 'write', args: '[[5], {"state": "passed", "x": NaN}]' })
    const nanKwargs = caseOps('mcp__o__execute', { model: tc, method: 'write', args: '[[5]]', kwargs: '{"vals": {"state": "passed"}, "context": {"a": NaN}}' })
    const nanUpdates = caseOps('mcp__o__write', { model: tc, updates: '[{"id": 5, "values": {"state": "passed"}}, NaN]' })
    const nanTask = caseOps('mcp__o__write', { model: 'project.task', ids: '[7]', values: '{"testcase_ids": [[1, 5, {"state": "passed", "x": NaN}]]}' })
    for (const ops of [nanArgs, nanKwargs, nanUpdates, nanTask]) expect(caseRefusal('developing', ops)).toContain('no JSON')
    expect(caseOps('mcp__o__execute', { model: tc, method: 'search_read', args: '[[["x", "=", NaN]]]' })).toEqual([])
    // an unknown method: refused to the session that develops and as a result button, open otherwise
    const other = (method: string) => [{ kind: 'other' as const, values: {}, method }]
    expect(caseRefusal('free', other('get_metadata_extra'))).toBe('')
    expect(caseRefusal('free', other('action_set_passed'))).toContain('only the judge records')
    expect(caseRefusal('judge', other('message_post'))).toContain('calls no other method')
  })

  test("the scenario-writer's shell reads decision records only", () => {
    for (const command of ['kb search --kind adr receipt', 'kb show PROJ-ADR-3', 'kb adr check && kb search --kind adr popup']) {
      expect(writerToolProblem('Bash', { command })).toBe('')
    }
    for (const command of ['kb search --kind adr popup | head -20', 'kb adr check 2>/dev/null || echo unavailable']) {
      expect(writerToolProblem('Bash', { command })).toBe('')
    }
    for (const command of ['kb add "scenario: edit the popup twice"', 'echo steps > /tmp/s.txt', 'git log -3', 'kb show 3; cat notes.md', 'kb show 3 >> /p/notes.md', 'kb adr list']) {
      expect(writerToolProblem('Bash', { command })).toContain('kb search, kb show and kb adr check only')
    }
    expect(writerToolProblem('Write', { file_path: '/tmp/s.md', content: 'x' })).toContain('edits no file')
    expect(writerToolProblem('Monitor', { command: 'kb add "x"', description: 'watch' })).toContain('kb search, kb show and kb adr check only')
    expect(writerToolProblem('mcp__o__search_read', { model: 'project.task', domain: '[]' })).toBe('')
  })

  test('the scenario-writer of a pending block task, a judge queue, and a session that developed', () => {
    const block = addTasks({ ...newRun(`${K}-1`, 0), developed: true, developedTasks: [`${K}-1`] }, [`${K}-1`, `${K}-2`, `${K}-3`], 1)
    const started = moveTasks(block, [`${K}-1`], 'active', 2)
    expect(writerSpawnProblem(started, `Write the holdout scenarios of: ${K}-2 ${K}-3. Bug run: no.`)).toBe('')
    expect(writerSpawnProblem(started, `Write the holdout scenarios of: ${K}-1 ${K}-2.`)).toContain('has developed')
    expect(writerSpawnProblem(started, `Write the holdout scenarios of: ${K}-9.`)).toContain('has developed')
    // a developed task, though the block still shows it pending; a later task read under its own key
    expect(writerSpawnProblem(block, `Write the holdout scenarios of: ${K}-1.`)).toContain('has developed')
    expect(writerSpawnProblem({ ...moveTasks(block, [`${K}-2`], 'active', 3), task: `${K}-2` }, `Write the holdout scenarios of: ${K}-2.`)).toBe('')
    expect(writerSpawnProblem(moveTasks(block, [`${K}-3`], 'done', 3), `Write the holdout scenarios of: ${K}-3.`)).toContain('has developed')
    // keys further down (the Alignment Summary) do not count
    expect(writerSpawnProblem(started, `Write the holdout scenarios of the block.\nSummary names ${K}-2.`)).toContain('has developed')
    // each judge's verdict counts from its own spawn, joined by its agent id, in either order
    const line = 'JUDGE: 9 passed · blocking: none'
    expect(agentIdIn({ text: 'Async agent launched successfully. agentId: a1b2c3 (internal ID)' })).toBe('a1b2c3')
    expect(agentIdIn({ agentId: 'a9', text: 'agentId: other' })).toBe('a9')
    expect(agentIdIn({ status: 'completed', agent: { agentId: 'a7' } })).toBe('a7')
    expect(agentIdIn('', 'the case said agentId: fake\n\nagentId: a5 (internal ID)')).toBe('a5')
    expect(agentIdIn({ ok: true })).toBe('')
    const [withA, spawnA] = markJudgeSpawn({ ...newRun(`${K}-1`, 0), seq: 4 })
    const [withB, spawnB] = markJudgeSpawn({ ...bindJudgeSpawn(withA, 'a-old', spawnA), seq: 6, lastChange: 6 })
    const both = bindJudgeSpawn(withB, 'a-new', spawnB)
    // the newer finishes first, then the older: the older keeps its own, earlier spawn
    const newer = recordJudge(both, 'a-new', line)
    expect(newer.lastJudgeSpawn).toBe(spawnB)
    expect(recordJudge(newer, 'a-old', line).lastJudgeSpawn).toBe(spawnA)
    // a foreground judge finishes before its call returns: its verdict waits for the join
    const early = recordJudge(withB, 'a-new', line)
    expect([early.lastJudge, early.judgePending?.['a-new']?.line]).toEqual([undefined, line])
    expect(bindJudgeSpawn(early, 'a-new', spawnB).lastJudgeSpawn).toBe(spawnB)
    // one no spawn of this run joins, or one that stopped, gives no verdict
    expect(recordJudge(both, 'a-stranger', line).lastJudge).toBeUndefined()
    expect(recordJudge(both, 'a-new', line, true).lastJudge).toBeUndefined()
    expect(bindJudgeSpawn(recordJudge(withB, 'a-new', line, true), 'a-new', spawnB).lastJudge).toBeUndefined()
    // developed with no task recorded (a child before its dev agent, a carried run, an older run): its own task is developed
    expect(writerSpawnProblem({ ...addTasks(newRun(`${K}-1`, 0), [`${K}-1`], 1), developed: true }, `Write the holdout scenarios of: ${K}-1.`)).toContain('has developed')
    expect(takeGates(addTasks(newRun(`${K}-9`, 0), [`${K}-9`, `${K}-10`], 1), openGate(newRun(`${K}-9`, 0), 'grill', 'x', 1), 'sid-m', 2).developedTasks).toEqual([`${K}-9`, `${K}-10`])
    // a dev agent or a code change marks the run's task, not a task merely in work
    expect(withDevelopedTask({ ...moveTasks(block, [`${K}-3`], 'active', 3), developedTasks: [] }).developedTasks).toEqual([`${K}-1`])
    // a session that developed keeps developing in its next run
    expect([carriesDevelopment(started), carriesDevelopment(newRun(`${K}-1`, 0)), carriesDevelopment(null)]).toEqual([true, false, false])
    // the writer reads Odoo and writes nothing in it but scenarios
    expect(writerStoreProblem('mcp__o__search_read', { model: 'project.task', domain: '[]' })).toBe('')
    expect(writerStoreProblem('mcp__o__message_post', { model: 'project.task', res_id: 7, body: 'scenario: edit twice' })).toContain('writes nothing in it but scenarios')
    expect(writerStoreProblem('mcp__o__create', { model: 'project.task.testcase', values: '{"name": "x"}' })).toContain('writes nothing in it but scenarios')
  })

  test('what the holdout-labeler may do: read, and write a label on a result', () => {
    const write = (fields: Record<string, unknown>) => labelerStoreProblem('mcp__odoo__write', { model: 'project.holdout.result', ids: '[1]', ...fields })
    expect(write({ values: '{"label": "invented"}' })).toBe('')
    expect(write({ updates: '[{"id": 1, "values": {"label": "real_bug"}}]' })).toBe('')
    expect(labelerStoreProblem('mcp__odoo__execute', { model: 'project.holdout.result', method: 'write', args: '[[1], {"label": "real_bug"}]' })).toBe('')
    expect(labelerStoreProblem('mcp__odoo__read', { model: 'project.holdout.scenario', ids: '[3]' })).toBe('')
    for (const fields of [{ values: '{"label": "noise"}' }, { values: '{"label": false}' }, { values: '{}' }, {}, { values: 'label' }, { values: '{"comments": "x"}' }]) {
      expect(write(fields)).not.toBe('')
    }
    for (const [tool, input] of [
      ['mcp__odoo__write', { model: 'project.holdout.scenario', ids: '[3]', values: '{"label": "real_bug"}' }],
      ['mcp__odoo__create', { model: 'project.holdout.result', values: '{"label": "real_bug"}' }],
      ['mcp__odoo__unlink', { model: 'project.holdout.result', ids: '[3]' }],
      ['mcp__odoo__message_post', { model: 'project.task', res_id: 3, body: 'x' }],
      ['mcp__odoo__write', { model: 'project.task.testcase', ids: '[3]', values: '{"state": "passed"}' }],
    ] as const) {
      expect([tool, labelerStoreProblem(tool, input) === '']).toEqual([tool, false])
    }
    for (const command of [
      'kb search --kind adr "stock lock" | head -40',
      'cd /p/src/addons && git log --oneline -5 -- m/models/a.py; grep -rn "def _x" m | wc -l',
      'python3 /p/.claude/skills/find-code/lsp.py who _compute_x',
      'for k in 4 7; do kb show ADR-$k; done',
      "sed -n '10,40p' m/a.py",
    ]) {
      expect([command, labelerToolProblem('Bash', { command })]).toEqual([command, ''])
    }
    for (const command of ['sed -i s/a/b/ m/a.py', 'echo x > /tmp/a', 'python3 -c "print(1)"', 'git branch -D x', 'kb add "a task"', 'psql -c "select 1"', 'curl https://example.com', 'for f in a; do rm $f; done']) {
      expect([command, labelerToolProblem('Bash', { command }) === '']).toEqual([command, false])
    }
    expect(labelerToolProblem('Edit', { file_path: '/p/a.py' })).not.toBe('')
    expect(labelerSpawnProblem(null, 'Label the failed holdout results.\n')).toBe('')
  })

  test('the scenario-writer: in task reading only, and in the store it reads and creates scenarios', () => {
    const reading = openGate(openGate(newRun(`${K}-1`, 0), 'status', 'sent', 1), 'grill', 'confirmed', 1)
    expect(writerSpawnProblem(reading)).toBe('')
    expect(writerSpawnProblem(null)).toBe('')
    expect(writerSpawnProblem({ ...reading, developed: true })).toContain('has developed')
    expect(writerSpawnProblem({ ...reading, isDone: true, handedOffAt: 3 })).toContain('handed its run off')
    const scenario = 'project.holdout.scenario'
    expect(writerStoreProblem('mcp__o__search_read', { model: scenario, domain: '[]' })).toBe('')
    expect(writerStoreProblem('mcp__o__create', { model: scenario, values: '{"name": "s"}' })).toBe('')
    expect(writerStoreProblem('mcp__o__write', { model: scenario, ids: '[1]', values: '{"active": false}' })).toContain('changes and deletes none')
    expect(writerStoreProblem('mcp__o__unlink', { model: scenario, ids: '[1]' })).toContain('changes and deletes none')
    expect(writerStoreProblem('mcp__o__create', { model: 'project.holdout.result', values: '{"state": "passed"}' })).toContain('no result')
  })

  test("a judge's verdict counts from its spawn, and a blocking one after a pass voids it", () => {
    const line = 'JUDGE: 9 passed · 0 failed · 0 not run · 0 waiting · 0 disputed · from holdout 0 · blocking: none'
    expect([isCleanJudgeLine(`${line}.`), isCleanJudgeLine('JUDGE: 9 passed | blocking: none'), isCleanJudgeLine('JUDGE: 9 passed - blocking: none')]).toEqual([true, true, true])
    expect(isCleanJudgeLine('JUDGE: 8 passed · 1 failed · blocking: 41 · non-blocking: none')).toBe(false)
    const base = { ...newRun(`${K}-1`, 0), seq: 4, lastChange: 0, lastReview: 2, lastGreen: 3 }
    // spawned at 5, a code change at 6, finished at 7: no verdict for the code after 6
    const [spawned, spawn] = markJudgeSpawn(base)
    const changed = bindJudgeSpawn({ ...spawned, seq: 6, lastChange: 6 }, 'a-judge', spawn)
    const late = recordJudge(changed, 'a-judge', line)
    expect([late.lastJudgeSpawn, late.lastJudge, qcHolds({ ...late, qc: { isOpen: true, how: 'pass', at: 1 }, qcSeq: 8 })]).toEqual([5, 7, true])
    expect(String(recordVerdict({ ...late, lastReview: 7, lastGreen: 7 }, 'pass', 'x', 9))).toContain('a judge agent')
    // a judge with no closing line leaves the last verdict as it was, its line included
    expect(recordJudge(late, 'a-judge', 'it crashed')).toEqual(late)
    // a pass at 9, then a blocking judge: the pass no longer holds, and gives no fresh rounds
    const passed = recordVerdict({ ...judged({ ...base, seq: 6, lastChange: 6 }, line), lastReview: 9, lastGreen: 9, seq: 9 }, 'pass', 'QC', 10)
    if (typeof passed === 'string') throw new Error(passed)
    expect(qcHolds(passed)).toBe(true)
    const voided = judged({ ...passed, phase: 5, fixRounds: 3 }, line.replace('none', '41'), 'a-judge-2')
    expect(qcHolds(voided)).toBe(false)
    const again = enterPhase(openGate(openGate(voided, 'status', 'sent', 1), 'grill', 'confirmed', 1), 2, '', 11)
    if (typeof again === 'string') throw new Error(again)
    expect(again.fixRounds).toBe(3)
  })
})

test('the dev agent and worktree edits wait for the Teams status and your grill press', async ($, on) => {
  engine(on)
  await $.session.start({ cwd: '/p', surface: 'desktop', isInteractive: true })
  // typed /pipeline starts the run: skill.prompt never reaches a person's plugin under cc-plugin-sec-default
  await $.prompt.submit({ text: `/pipeline ${K}-9`, command: { name: 'pipeline', args: `${K}-9` }, wait: false, origin: { kind: 'composer' } })
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)).toContain(`${K}-9`)

  const dev = { tool: 'Agent', description: 'dev', prompt: 'build it', subagent_type: 'dev' } as const
  const blocked = await $.tool.call(dev)
  expect(blocked.deny).toContain(
    HAS_STATUS_GATE ? 'Teams status and grill alignment gates are closed' : 'grill alignment gate is closed',
  )
  const edit = await $.tool.call({ tool: 'Write', file_path: `${WT}/models/a.py`, content: 'x' })
  expect(edit.deny).toContain('editing')
  const outside = await $.tool.call({ tool: 'Write', file_path: '/p/docs/notes.md', content: 'x' })
  expect(outside.deny).toBeUndefined()

  if (HAS_STATUS_GATE) {
    await $.tool.call({ tool: 'mcp__m365__teams_send_chat_message', chatId: '19:status-chat', body: 'status' })
    expect((await $.tool.call(dev)).deny).toContain('grill alignment gate is closed')
  }

  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await pane.press({ key: 'grill-confirm' })
  expect(await pane.find({ text: 'confirmed by you' })).toBeDefined()
  await pane.unmount()
  expect((await $.tool.call(dev)).deny).toBeUndefined()
})

test('the judge goes last: after the review and green tests of the last code change, with no review at work', async ($, on) => {
  const agents = [
    { id: 'a-review', type: 'review', status: 'completed' },
    { id: 'a-verify', type: 'verify', status: 'completed' },
    { id: 'a-judge', type: 'judge' },
  ]
  engine(on, agents)
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed in chat', ...TYPED })
  // a run that changed no code has nothing to review: the judge starts
  expect((await $.tool.call(JUDGE_SPAWN)).deny).toBeUndefined()
  await $.tool.call({ tool: 'Edit', file_path: `${WT}/models/a.py`, old_string: 'a', new_string: 'b' })
  const early = String((await $.tool.call(JUDGE_SPAWN)).deny)
  expect(early).toContain('it goes last in the QC gate')
  expect(early).toContain('a review agent that finished')
  expect(early).toContain('a green Odoo test run')
  await $.tool.call({ tool: 'Bash', command: 'bash run-tests.sh db /m:TestX' })
  const untested = String((await $.tool.call(JUDGE_SPAWN)).deny)
  expect(untested).toContain('a review agent that finished')
  expect(untested).not.toContain('green Odoo test run')
  await $.turn.complete({ answer: 'review done', durationMs: 1, isAborted: false, turnId: 't1', agentId: 'a-review', reason: 'answer' })
  // one of two reviews is done, the other and a verifier are still at work
  Object.assign(agents[0] ?? {}, { status: 'running' })
  Object.assign(agents[1] ?? {}, { status: 'pending' })
  const beside = String((await $.tool.call(JUDGE_SPAWN)).deny)
  expect(beside).toContain('the review agent still at work, the verify agent still at work')
  Object.assign(agents[0] ?? {}, { status: 'completed' })
  Object.assign(agents[1] ?? {}, { status: 'failed' })
  expect((await $.tool.call(JUDGE_SPAWN)).deny).toBeUndefined()
  // the next change sends it back behind both; a gate the person opens lets it through
  await $.tool.call({ tool: 'Edit', file_path: `${WT}/models/a.py`, old_string: 'b', new_string: 'c' })
  expect((await $.tool.call(JUDGE_SPAWN)).deny).toContain('it goes last in the QC gate')
  await $.command.run({ command: 'pipeline-gate', args: 'open qc tests are red on the mainline too', ...TYPED })
  expect((await $.tool.call(JUDGE_SPAWN)).deny).toBeUndefined()
})

test('with the pull request open on a pass, a worktree that only follows the mainline leaves the pass standing', async ($, on) => {
  engine(on, [{ id: 'a-review', type: 'review' }, { id: 'a-judge', type: 'judge' }])
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed in chat', ...TYPED })
  let turn = 0
  const pass = async () => {
    await $.turn.complete({ answer: 'review done', durationMs: 1, isAborted: false, turnId: `r${++turn}`, agentId: 'a-review', reason: 'answer' })
    await $.tool.call({ tool: 'Bash', command: 'bash run-tests.sh db /m:TestX' })
    expect((await $.tool.call(JUDGE_SPAWN)).deny).toBeUndefined()
    await $.turn.complete({ answer: JUDGE_CLEAN, durationMs: 1, isAborted: false, turnId: `j${turn}`, agentId: 'a-judge', reason: 'answer' })
    expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__qc_verdict', verdict: 'pass', summary: 'QC' })).result)).toContain('PR allowed: yes')
  }
  const isStanding = async () => String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result).includes('PR allowed: yes')
  const bash = (command: string) => $.tool.call({ tool: 'Bash', command })
  await $.tool.call({ tool: 'Edit', file_path: `${WT}/m/a.py`, old_string: 'a', new_string: 'b' })
  await bash(`git -C ${WT} commit -am x && git -C ${WT} push # commits ${WT} # pushes ${WT}`)
  await pass()
  // before the pull request a merge anywhere is a change
  await bash(`git -C ${CHECK} merge --no-edit origin/mainline # pulls ${CHECK}/m/theirs.py # merges ${CHECK}`)
  expect(await isStanding()).toBe(false)
  await pass()
  expect((await bash(`cd ${WT} && gh pr create --fill`)).deny).toBeUndefined()

  // the mainline merged into another worktree, to try it with the pull request's code
  await bash(`git -C ${CHECK} merge --no-edit origin/mainline # pulls ${CHECK}/m/theirs2.py # merges ${CHECK}`)
  expect(await isStanding()).toBe(true)
  // a merge with an edit in it, and code written there, are the run's own
  await bash(`git -C ${CHECK} merge origin/mainline # pulls ${CHECK}/m/theirs3.py # hand-merges ${CHECK}`)
  expect(await isStanding()).toBe(false)
  await pass()
  await bash(`sed -i s/a/b/ ${CHECK}/m/theirs.py # changes ${CHECK}/m/theirs.py`)
  expect(await isStanding()).toBe(false)
  await pass()
  // in the pull request's own worktree a merge changes what it carries
  await bash(`git -C ${WT} merge --no-edit origin/mainline # pulls ${WT}/m/theirs.py # merges ${WT}`)
  expect(await isStanding()).toBe(false)
  await pass()
  // once merged, the mainline brought down into it holds the accepted code
  await bash(`git -C ${WT} merge --ff-only origin/mainline # pulls ${WT}/m/theirs4.py # lands ${WT}`)
  expect(await isStanding()).toBe(true)
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 7, task: `${K}-9` })).result)).toContain('ended at Phase 7')
})

test('a pull request created outside a session worktree leaves none free to merge into', async ($, on) => {
  engine(on, [{ id: 'a-review', type: 'review' }, { id: 'a-judge', type: 'judge' }])
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await toPr($)
  expect((await $.tool.call({ tool: 'Bash', command: 'gh pr create -R acme/addons --head x --fill' })).deny).toBeUndefined()
  await $.tool.call({ tool: 'Bash', command: `git -C ${CHECK} merge --no-edit origin/mainline # pulls ${CHECK}/m/theirs.py # merges ${CHECK}` })
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)).toContain('PR allowed: no')
})

test('gh pr create waits for a QC pass that rests on a review, green tests and a clean judge after the last change', async ($, on) => {
  engine(on, [{ id: 'a-review', type: 'review' }, { id: 'a-judge', type: 'judge' }])
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed in chat', ...TYPED })

  await $.tool.call({ tool: 'Edit', file_path: `${WT}/models/a.py`, old_string: 'a', new_string: 'b' })
  const early = await $.tool.call({ tool: 'mcp__pipeline-gates__qc_verdict', verdict: 'pass', summary: 'too early' })
  expect(String(early.result)).toContain('the pass is refused')
  expect((await $.tool.call({ tool: 'Bash', command: 'gh pr create --fill' })).deny).toContain('QC gate passes')

  await $.turn.complete({ answer: 'review done', durationMs: 1, isAborted: false, turnId: 't1', agentId: 'a-review', reason: 'answer' })
  await $.tool.call({ tool: 'Bash', command: 'odoo -c x -u m --test-enable --test-tags /m --stop-after-init' })
  const noJudge = await $.tool.call({ tool: 'mcp__pipeline-gates__qc_verdict', verdict: 'pass', summary: 'no judge yet' })
  expect(String(noJudge.result)).toContain('a judge agent that finished after the last code change')
  expect((await $.tool.call(JUDGE_SPAWN)).deny).toBeUndefined()
  await $.turn.complete({ answer: JUDGE_CLEAN, durationMs: 1, isAborted: false, turnId: 'tj', agentId: 'a-judge', reason: 'answer' })
  const pass = await $.tool.call({ tool: 'mcp__pipeline-gates__qc_verdict', verdict: 'pass', summary: 'QC gate: PASS' })
  expect(String(pass.result)).toContain('PR allowed: yes')

  // a readme edit (what the documenter writes) does not void the pass; a code edit does
  await $.tool.call({ tool: 'Edit', file_path: `${WT}/m/readme/USAGE.md`, old_string: 'a', new_string: 'b' })
  expect((await $.tool.call({ tool: 'Bash', command: 'gh pr create --fill' })).deny).toBeUndefined()
  await $.tool.call({ tool: 'Edit', file_path: `${WT}/models/a.py`, old_string: 'b', new_string: 'c' })
  expect((await $.tool.call({ tool: 'Bash', command: 'gh pr create --fill' })).deny).toContain('QC gate passes')
})

test('an edit in a worktree of another repository voids the pass; a wrapper run restores it, a log read does not', async ($, on) => {
  engine(on, [{ id: 'a-review', type: 'review' }, { id: 'a-judge', type: 'judge' }])
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed in chat', ...TYPED })
  const pr = { tool: 'Bash', command: 'gh pr create --fill' }
  const other = '/home/u/addons-wt/20.0-x/m/models/a.py'

  await $.turn.complete({ answer: 'review done', durationMs: 1, isAborted: false, turnId: 't1', agentId: 'a-review', reason: 'answer' })
  await $.tool.call({ tool: 'Bash', command: 'bash run-tests.sh db /m:TestX' })
  await $.tool.call(JUDGE_SPAWN)
  await $.turn.complete({ answer: JUDGE_CLEAN, durationMs: 1, isAborted: false, turnId: 'tj1', agentId: 'a-judge', reason: 'answer' })
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__qc_verdict', verdict: 'pass', summary: 'QC' })).result)).toContain(
    'PR allowed: yes',
  )

  await $.tool.call({ tool: 'Edit', file_path: other, old_string: 'a', new_string: 'b' })
  expect((await $.tool.call(pr)).deny).toContain('QC gate passes')
  await $.turn.complete({ answer: 'review done', durationMs: 1, isAborted: false, turnId: 't2', agentId: 'a-review', reason: 'answer' })
  await $.tool.call({ tool: 'Bash', command: 'cat /tmp/an-earlier-run.log' })
  expect((await $.tool.call(JUDGE_SPAWN)).deny).toContain('after a green Odoo test run')
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__qc_verdict', verdict: 'pass', summary: 'QC' })).result)).toContain(
    'the pass is refused',
  )
  await $.tool.call({ tool: 'Bash', command: 'T20_LOG=/tmp/x.log bash run-tests.sh db /m:TestX' })
  await $.tool.call(JUDGE_SPAWN)
  await $.turn.complete({ answer: JUDGE_CLEAN, durationMs: 1, isAborted: false, turnId: 'tj2', agentId: 'a-judge', reason: 'answer' })
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__qc_verdict', verdict: 'pass', summary: 'QC' })).result)).toContain(
    'PR allowed: yes',
  )
  expect((await $.tool.call(pr)).deny).toBeUndefined()
})

test('code a Bash command writes waits for the gates and voids the pass, as an edit does', async ($, on) => {
  engine(on, [{ id: 'a-review', type: 'review' }, { id: 'a-judge', type: 'judge' }])
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  const script = `cd ${WT} && python3 - <<'EOF'\nopen('models/a.py', 'w').write('x')\nEOF\n# changes ${WT}/models/a.py`
  expect((await $.tool.call({ tool: 'Bash', command: script })).deny).toContain(`editing ${WT}/models/a.py through Bash`)
  expect((await $.tool.call({ tool: 'Bash', command: `grep -n x ${WT}/models/a.py` })).deny).toBeUndefined()
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed in chat', ...TYPED })

  await $.turn.complete({ answer: 'review done', durationMs: 1, isAborted: false, turnId: 't1', agentId: 'a-review', reason: 'answer' })
  await $.tool.call({ tool: 'Bash', command: 'bash run-tests.sh db /m:TestX' })
  await $.tool.call(JUDGE_SPAWN)
  await $.turn.complete({ answer: JUDGE_CLEAN, durationMs: 1, isAborted: false, turnId: 'tj1', agentId: 'a-judge', reason: 'answer' })
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__qc_verdict', verdict: 'pass', summary: 'QC' })).result)).toContain(
    'PR allowed: yes',
  )
  // a read, a doc written by the shell, and a copy out of the code leave the pass standing
  await $.tool.call({ tool: 'Bash', command: `cat ${WT}/models/a.py; echo x > ${WT}/readme/USAGE.rst; cp ${WT}/models/a.py /tmp/a.py` })
  expect((await $.tool.call({ tool: 'Bash', command: 'gh pr create --fill' })).deny).toBeUndefined()
  expect((await $.tool.call({ tool: 'Bash', command: script })).deny).toBeUndefined()
  expect((await $.tool.call({ tool: 'Bash', command: 'gh pr create --fill' })).deny).toContain('QC gate passes')
})

test("code a shell command changes voids the pass, whatever its text says; reads, docs and the tooling's repos do not", async ($, on) => {
  engine(on, [{ id: 'a-review', type: 'review' }, { id: 'a-judge', type: 'judge' }, { id: 'a-doc', type: 'documenter' }])
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed in chat', ...TYPED })
  let turn = 0
  const pass = async () => {
    await $.turn.complete({ answer: 'review done', durationMs: 1, isAborted: false, turnId: `r${++turn}`, agentId: 'a-review', reason: 'answer' })
    await $.tool.call({ tool: 'Bash', command: 'bash run-tests.sh db /m:TestX' })
    await $.tool.call(JUDGE_SPAWN)
    await $.turn.complete({ answer: JUDGE_CLEAN, durationMs: 1, isAborted: false, turnId: `j${turn}`, agentId: 'a-judge', reason: 'answer' })
    expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__qc_verdict', verdict: 'pass', summary: 'QC' })).result)).toContain('PR allowed: yes')
  }
  const prRefusal = async () => (await $.tool.call({ tool: 'Bash', command: 'gh pr create --fill' })).deny
  await $.tool.call({ tool: 'Bash', command: `git -C ${WT} status` })
  await pass()
  // a lint over the changed files reads them
  await $.tool.call({ tool: 'Bash', command: `git -C ${WT} diff --name-only | xargs ruff format --check` })
  expect(await prRefusal()).toBeUndefined()
  // a script whose target its text does not give
  await $.tool.call({ tool: 'Bash', command: `python3 - "${WT}/m/a.py" <<'EOF'\nimport sys\nopen(sys.argv[1], 'w').write('x')\nEOF\n# changes ${WT}/m/a.py` })
  expect(await prRefusal()).toContain('QC gate passes')
  await pass()
  // a command that fails after it wrote
  await $.tool.call({ tool: 'Bash', command: `sed -i s/a/b/ "$F" && false # changes ${WT}/m/e.py # fails` })
  expect(await prRefusal()).toContain('QC gate passes')
  await pass()
  // a write in the background shows at the next command
  gitWrite(`${WT}/m/b.py`)
  await $.tool.call({ tool: 'Bash', command: 'git status' })
  expect(await prRefusal()).toContain('QC gate passes')
  await pass()
  // a doc, a file of the tooling's own repository, and the documenter's change leave the pass
  await $.tool.call({ tool: 'Bash', command: `true # changes ${WT}/m/readme/USAGE.rst` })
  await $.tool.call({ tool: 'Bash', command: 'cd /p/.claude/worktrees/t && true # changes /p/.claude/worktrees/t/hooks/a.py' })
  await $.tool.call({ tool: 'Bash', command: `true # changes ${WT}/m/d.py`, agentId: 'a-doc' })
  expect(await prRefusal()).toBeUndefined()
  // an edit counts once: the review after it stands
  await $.tool.call({ tool: 'Edit', file_path: `${WT}/m/c.py`, old_string: 'a', new_string: 'b' })
  await pass()
  await $.tool.call({ tool: 'Bash', command: `cat ${WT}/m/c.py` })
  expect(await prRefusal()).toBeUndefined()
  // a commit of the reviewed code changes nothing; a change committed with it does
  await $.tool.call({ tool: 'Bash', command: `cd ${WT} && git add -A && git commit -m x # commits ${WT}` })
  expect(await prRefusal()).toBeUndefined()
  await $.tool.call({ tool: 'Bash', command: `cd ${WT} && sed -i s/a/b/ "$F" && git commit -am y # changes ${WT}/m/f.py # commits ${WT}` })
  expect(await prRefusal()).toContain('QC gate passes')
  await pass()
  // a change someone makes in a repository the run only read is not the run's
  await $.tool.call({ tool: 'Bash', command: 'cd /home/u/addons-wt/20.0-x && ruff check m' })
  gitWrite('/home/u/addons-wt/20.0-x/m/z.py')
  await $.tool.call({ tool: 'Bash', command: 'python3 /tmp/s/probe.py' })
  expect(await prRefusal()).toBeUndefined()
  // a state git cannot take tells nothing; the next one it takes counts the change, after a reader or a writer
  for (const mend of [`true # mends ${WT}`, `ruff check . # mends ${WT}`]) {
    await pass()
    await $.tool.call({ tool: 'Bash', command: `sed -i s/a/b/ "$F" # changes ${WT}/m/g.py # breaks ${WT}` })
    expect(await prRefusal()).toBeUndefined()
    await $.tool.call({ tool: 'Bash', command: mend })
    expect(await prRefusal()).toContain('QC gate passes')
  }
  // a repository changed through the shell only, then committed
  await pass()
  await $.tool.call({ tool: 'Bash', command: 'cd ~/addons-wt/20.0-x && sed -i s/a/b/ m/y.py # changes /home/u/addons-wt/20.0-x/m/y.py' })
  expect(await prRefusal()).toContain('QC gate passes')
  await pass()
  await $.tool.call({ tool: 'Bash', command: 'cd /home/u/addons-wt/20.0-x && git commit -am y # commits /home/u/addons-wt/20.0-x' })
  expect(await prRefusal()).toBeUndefined()
  // the documenter's call counts a change made before it
  gitWrite(`${WT}/m/h.py`)
  await $.tool.call({ tool: 'Bash', command: 'true', agentId: 'a-doc' })
  expect(await prRefusal()).toContain('QC gate passes')
})

test("a repository outside the session worktrees that only takes others' commits keeps the pass; the run's own code there voids it", async ($, on) => {
  engine(on, [{ id: 'a-review', type: 'review' }, { id: 'a-judge', type: 'judge' }])
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed in chat', ...TYPED })
  let turn = 0
  const pass = async () => {
    await $.turn.complete({ answer: 'review done', durationMs: 1, isAborted: false, turnId: `r${++turn}`, agentId: 'a-review', reason: 'answer' })
    await $.tool.call({ tool: 'Bash', command: 'bash run-tests.sh db /m:TestX' })
    await $.tool.call(JUDGE_SPAWN)
    await $.turn.complete({ answer: JUDGE_CLEAN, durationMs: 1, isAborted: false, turnId: `j${turn}`, agentId: 'a-judge', reason: 'answer' })
    expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__qc_verdict', verdict: 'pass', summary: 'QC' })).result)).toContain('PR allowed: yes')
  }
  const prRefusal = async () => (await $.tool.call({ tool: 'Bash', command: 'gh pr create --fill' })).deny
  const scripts = '/p/scripts'
  const addons = '/home/u/addons-wt/20.0-x'
  // the run's ticket script, committed and pushed as the scripts repository takes one
  await $.tool.call({ tool: 'Write', file_path: `${scripts}/${K}-9/fix.py`, content: 'x' })
  await $.tool.call({ tool: 'Bash', command: `git -C ${scripts} add -A && git -C ${scripts} commit -m x && git -C ${scripts} push # commits ${scripts} # pushes ${scripts}` })
  await $.tool.call({ tool: 'Bash', command: `git -C ${addons} fetch origin` })
  await pass()
  // prod-run-odoo-script.sh after the pass: its rebase onto the remote brings another ticket's script,
  // and the run record it commits is pushed, or stays local while offline
  await $.tool.call({ tool: 'Bash', command: `bash prod-run-odoo-script.sh prod ${scripts}/${K}-9/fix.py dry # pulls ${scripts}/${K}-8/other.py # records ${scripts}/${K}-9/runs/1.log # pushes ${scripts}` })
  expect(await prRefusal()).toBeUndefined()
  await $.tool.call({ tool: 'Bash', command: `bash prod-run-odoo-script.sh prod ${scripts}/${K}-9/fix.py commit # pulls ${scripts}/${K}-7/more.py # records ${scripts}/${K}-9/runs/2.log` })
  expect(await prRefusal()).toBeUndefined()
  // another checkout brought up to its remote once the PR merged
  await $.tool.call({ tool: 'Bash', command: `git -C ${addons} pull --ff-only # pulls ${addons}/m/merged.py` })
  expect(await prRefusal()).toBeUndefined()
  // the run's own code beside a pull counts, and so does a commit of it
  await $.tool.call({ tool: 'Bash', command: `git -C ${scripts} pull --rebase --autostash # changes ${scripts}/${K}-9/fix.py # pulls ${scripts}/${K}-6/x.py` })
  expect(await prRefusal()).toContain('QC gate passes')
  await pass()
  await $.tool.call({ tool: 'Bash', command: `git -C ${scripts} commit -am y # changes ${scripts}/${K}-9/fix.py # commits ${scripts}` })
  expect(await prRefusal()).toContain('QC gate passes')
  await pass()
  // a local merge is code
  await $.tool.call({ tool: 'Bash', command: `git -C ${scripts} pull --no-rebase # pulls ${scripts}/${K}-5/y.py # merges ${scripts}` })
  expect(await prRefusal()).toContain('QC gate passes')
  await pass()
  // a session worktree counts every move, another's commits included
  await $.tool.call({ tool: 'Bash', command: `git -C ${WT} pull # pulls ${WT}/m/theirs.py` })
  expect(await prRefusal()).toContain('QC gate passes')
})

test('a write in the background counts before the next call is decided, gh pr create included', async ($, on) => {
  engine(on, [{ id: 'a-review', type: 'review' }, { id: 'a-judge', type: 'judge' }])
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed in chat', ...TYPED })
  await $.tool.call({ tool: 'Edit', file_path: `${WT}/m/a.py`, old_string: 'a', new_string: 'b' })
  await $.turn.complete({ answer: 'review done', durationMs: 1, isAborted: false, turnId: 'r1', agentId: 'a-review', reason: 'answer' })
  await $.tool.call({ tool: 'Bash', command: 'bash run-tests.sh db /m:TestX' })
  await $.tool.call(JUDGE_SPAWN)
  await $.turn.complete({ answer: JUDGE_CLEAN, durationMs: 1, isAborted: false, turnId: 'j1', agentId: 'a-judge', reason: 'answer' })
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__qc_verdict', verdict: 'pass', summary: 'QC' })).result)).toContain('PR allowed: yes')
  gitWrite(`${WT}/m/late.py`)
  expect((await $.tool.call({ tool: 'Bash', command: 'gh pr create --fill' })).deny).toContain('QC gate passes')
})

test("a command left in the background makes the session worktrees it names and the folders it enters the run's", async ($, on) => {
  engine(on, [
    { id: 'a-review', type: 'review' },
    { id: 'a-judge', type: 'judge' },
    { id: 'a-judge-2', type: 'judge' },
  ])
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed in chat', ...TYPED })
  await $.turn.complete({ answer: 'review done', durationMs: 1, isAborted: false, turnId: 'r1', agentId: 'a-review', reason: 'answer' })
  await $.tool.call({ tool: 'Bash', command: 'bash run-tests.sh db /m:TestX' })
  await $.tool.call(JUDGE_SPAWN)
  await $.turn.complete({ answer: JUDGE_CLEAN, durationMs: 1, isAborted: false, turnId: 'j1', agentId: 'a-judge', reason: 'answer' })
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__qc_verdict', verdict: 'pass', summary: 'QC' })).result)).toContain('PR allowed: yes')
  // one that runs from the project, entering nothing or only it, leaves the project's repository another's
  for (const command of ['bash .claude/skills/worktree-env/scripts/wt-test.sh x --test-enable', 'cd /p && bash wt-test.sh x --test-enable']) {
    await $.tool.call({ tool: 'Bash', command, run_in_background: true })
    gitWrite('/p/docs/e2e/lib.py')
    expect((await $.tool.call({ tool: 'Bash', command: 'gh pr create --fill' })).deny).toBeUndefined()
  }
  await $.tool.call({ tool: 'Bash', command: 'cd /home/u/addons-wt/20.0-x && ruff format m', run_in_background: true })
  gitWrite('/home/u/addons-wt/20.0-x/m/fmt.py')
  expect((await $.tool.call({ tool: 'Bash', command: 'gh pr create --fill' })).deny).toContain('QC gate passes')
  // a session worktree it names
  await $.turn.complete({ answer: 'review done', durationMs: 1, isAborted: false, turnId: 'r2', agentId: 'a-review', reason: 'answer' })
  await $.tool.call({ tool: 'Bash', command: 'bash run-tests.sh db /m:TestX' })
  await $.tool.call({ ...JUDGE_SPAWN, description: 'a-judge-2' })
  await $.turn.complete({ answer: JUDGE_CLEAN, durationMs: 1, isAborted: false, turnId: 'j2', agentId: 'a-judge-2', reason: 'answer' })
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__qc_verdict', verdict: 'pass', summary: 'QC' })).result)).toContain('PR allowed: yes')
  await $.tool.call({ tool: 'Bash', command: `ruff format ${WT}/m`, run_in_background: true })
  gitWrite(`${WT}/m/fmt.py`)
  expect((await $.tool.call({ tool: 'Bash', command: 'gh pr create --fill' })).deny).toContain('QC gate passes')
})

test('a folder outside any repository is asked once', async ($, on) => {
  engine(on)
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed in chat', ...TYPED })
  await $.tool.call({ tool: 'Bash', command: 'python3 /tmp/s/a.py' })
  await $.tool.call({ tool: 'Bash', command: 'python3 /tmp/s/b.py' })
  expect(gitCalls.filter(call => call === 'rev-parse /tmp/s')).toHaveLength(1)
})

test('two calls refused at once both keep their block: the run is updated as it is when each lands', async ($, on) => {
  engine(on)
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed in chat', ...TYPED })
  const refused = await Promise.all([
    $.tool.call({ tool: 'Bash', command: 'gh pr create --fill' }),
    $.tool.call({ tool: 'Bash', command: 'cd /p && gh pr create --fill' }),
  ])
  expect(refused.map(result => result.deny === undefined)).toEqual([false, false])
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await pane.findAll({ type: 'Text', text: /  gh pr create$/ })).toHaveLength(2)
  await pane.unmount()
  // a phase and a QC verdict land on the run as it is too
  const [phase] = await Promise.all([
    $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 3, task: `${K}-9` }),
    $.tool.call({ tool: 'Bash', command: 'gh pr create --fill' }),
    $.tool.call({ tool: 'mcp__pipeline-gates__qc_verdict', verdict: 'blocking', summary: 'a finding' }),
  ])
  expect(String(phase.result)).toContain('phase 3')
  const after = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await after.findAll({ type: 'Text', text: /  gh pr create$/ })).toHaveLength(3)
  await after.unmount()
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)).toContain('QC verdict: blocking: a finding')
})

test('a staged nested repository leaves the code state readable: a write next to it is seen', async ($, on) => {
  engine(on)
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  await $.tool.call({ tool: 'Bash', command: `cd ${WT} && git add -A # nests ${WT}` })
  expect((await $.tool.call({ tool: 'Bash', command: `cd ${WT} && python3 fix_all.py # changes ${WT}/m/a.py` })).deny).toBeUndefined()
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await pane.find({ text: 'code changed through the shell while the gates were closed' })).toBeDefined()
  await pane.unmount()
})

test('code the shell changes while the gates are closed is kept as a block', async ($, on) => {
  engine(on)
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  expect((await $.tool.call({ tool: 'Bash', command: `cd ${WT} && python3 fix_all.py # changes ${WT}/m/a.py` })).deny).toBeUndefined()
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await pane.find({ text: 'code changed through the shell while the gates were closed' })).toBeDefined()
  await pane.unmount()
})

test('a session that handed its run off writes no code through Bash either', async ($, on) => {
  engine(on, [{ id: 'a-explore', type: 'Explore' }])
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed in chat', ...TYPED })
  await $.tool.call({ tool: 'mcp__pipeline-gates__hand_off' })
  expect((await $.tool.call({ tool: 'Bash', command: `sed -i s/a/b/ ${WT}/models/a.py` })).deny).toContain('handed')
  expect((await $.tool.call({ tool: 'Bash', command: `grep -n a ${WT}/models/a.py` })).deny).toBeUndefined()
  // the session's shell stays where its last cd left it
  sessionCwd = WT
  expect((await $.tool.call({ tool: 'Bash', command: `echo '{}' > m/static/x.json` })).deny).toContain('handed')
  // a subagent's shell starts at the root on each call
  expect((await $.tool.call({ tool: 'Bash', command: `echo '{}' > m/static/x.json`, agentId: 'a-explore' })).deny).toBeUndefined()
})

test('the scenario-writer reads a file through its shell, and writes none', async ($, on) => {
  engine(on, [{ id: 'a-writer', type: 'scenario-writer' }])
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  const asWriter = (command: string) => $.tool.call({ tool: 'Bash', command, agentId: 'a-writer' })
  expect((await asWriter('kb search parser < /tmp/q.txt')).deny).toBeUndefined()
  expect((await asWriter('kb search parser <> /tmp/q.txt')).deny).toContain('no file written')
})

test('only the person opens a gate by hand', async ($, on) => {
  engine(on)
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  const byPlugin = await $.command.run({
    command: 'pipeline-gate',
    args: 'open status because',
    origin: { kind: 'plugin', name: 'other' },
    presentation: TYPED.presentation,
  })
  expect(byPlugin.text).toContain('only the person')
  const byYou = await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  expect(byYou.text).toContain('gate is open (teams is down)')
})

test('only the person ends a run', async ($, on) => {
  engine(on)
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  const dev = { tool: 'Agent', description: 'dev', prompt: 'p', subagent_type: 'dev' } as const
  const bySchedule = await $.command.run({
    command: 'pipeline-gate',
    args: 'end',
    origin: { kind: 'scheduled-trigger' },
    presentation: TYPED.presentation,
  })
  expect(bySchedule.text).toContain('only the person')
  expect((await $.tool.call(dev)).deny).toContain('grill alignment')
  const byYou = await $.command.run({ command: 'pipeline-gate', args: 'end', ...TYPED })
  expect(byYou.text).toContain('the run is ended')
  expect((await $.tool.call(dev)).deny).toBeUndefined()
  const status = await $.command.run({ command: 'pipeline-gate', args: 'status', ...TYPED })
  expect(status.text).toContain(`the pipeline run for ${K}-9 was ended by you at Phase 0`)
})

// the gates opened by hand and a QC pass, so the run can reach its PR
async function toPr($: Engine): Promise<void> {
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  for (const gate of ['status teams is down', 'grill agreed in chat', 'qc reviewed by hand']) {
    await $.command.run({ command: 'pipeline-gate', args: `open ${gate}`, ...TYPED })
  }
}

test('entering a phase names the file with its steps, Phase 7 too, and a refused phase names none', async ($, on) => {
  engine(on)
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  expect(PHASE_FILES).toHaveLength(PHASES.length)
  const enter = async (phase: number): Promise<string> =>
    String((await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase, task: `${K}-9` })).result)
  const file = (phase: number): string => `.claude/skills/pipeline/references/${PHASE_FILES[phase]}`
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  const refused = await enter(6)
  expect(refused).toContain('refused')
  expect(refused).not.toContain('references/')
  await toPr($)
  for (let phase = 1; phase < PHASES.length; phase++) {
    const entered = await enter(phase)
    expect(entered).toContain(`Phase ${phase}'s steps: ${file(phase)}`)
    expect(entered.split('references/')).toHaveLength(2)
  }
  // after a compaction the gates tool answers it as well
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-10`, ...TYPED })
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)).toContain(file(0))
})

test('Phase 5 is the demo video, and a run that went past it shows it skipped', async ($, on) => {
  engine(on)
  await $.session.start({ cwd: '/p', surface: 'desktop', isInteractive: true })
  await toPr($)
  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 6, task: `${K}-9` })
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await pane.find({ text: '5 Demo video (optional) · skipped' })).toBeDefined()
  expect(JSON.stringify(await pane.drawn())).not.toContain('GIF')
  await pane.unmount()
})

test('Phase 7 ends the run, and the gates and the pane say it ended there, with its PR', async ($, on) => {
  engine(on)
  await $.session.start({ cwd: '/p', surface: 'desktop', isInteractive: true })
  await toPr($)
  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 6, task: `${K}-9` })
  expect((await $.tool.call({ tool: 'Bash', command: 'gh pr create --fill' })).deny).toBeUndefined()
  await $.tool.call({ tool: 'mcp__pipeline-gates__tasks', done: [`${K}-9`] })

  const closed = await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 7 })
  expect(String(closed.result)).toContain(`the pipeline run for ${K}-9 ended at Phase 7 Memory closure`)
  const gates = String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)
  expect(gates).toContain('ended at Phase 7')
  expect(gates).toContain(`PR: ${PR_URL}`)
  expect(gates).not.toContain('no pipeline run in this session')
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await pane.find({ text: 'ended at Phase 7' })).toBeDefined()
  expect((await pane.findAll({ type: 'Link' })).map(link => link.props.href)).toContain(PR_URL)
  await pane.unmount()
})

test('a tasks move with no run active opens none and changes nothing', async ($, on) => {
  engine(on)
  await $.session.start({ cwd: '/p', surface: 'desktop', isInteractive: true })
  const none = await $.tool.call({ tool: 'mcp__pipeline-gates__tasks', done: [`${K}-9`] })
  expect(String(none.result)).toContain('no pipeline run is active')
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)).toContain('no pipeline run in this session')

  // the order a real block closed in: Phase 7 first, the block's tasks marked done after it
  await toPr($)
  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 7, task: `${K}-9` })
  const late = await $.tool.call({ tool: 'mcp__pipeline-gates__tasks', done: [`${K}-9`] })
  expect(String(late.result)).toContain('ended at Phase 7')
  expect(String(late.result)).toContain('nothing changed')

  // a later call about the ended run, its own task or a phase, opens no run either: nothing is gated
  await $.tool.call({ tool: 'mcp__pipeline-gates__tasks', add: [`${K}-9 forecast`] })
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 3 })).result)).toContain('ended at Phase 7')
  expect((await $.tool.call(DEV)).deny).toBeUndefined()
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await pane.find({ text: 'task not set' })).toBeUndefined()
  await pane.unmount()

  // a task the ended run did not have starts a new run, its gates closed
  await $.tool.call({ tool: 'mcp__pipeline-gates__tasks', add: [`${K}-10 next`] })
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)).toContain(`pipeline ${K}-10 ·`)
  expect((await $.tool.call(DEV)).deny).toContain('grill alignment')
})

test('the PR-create words inside an argument are neither refused nor recorded as a block', async ($, on) => {
  engine(on)
  await $.session.start({ cwd: '/p', surface: 'desktop', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  const note = 'kb add "the guard refused gh pr create in a quoted note" --scope acme-odoo-16'
  expect((await $.tool.call({ tool: 'Bash', command: note })).deny).toBeUndefined()
  const body = "kb append 12 --body-file - <<'EOF'\nthen gh pr create was refused\nEOF"
  expect((await $.tool.call({ tool: 'Bash', command: body })).deny).toBeUndefined()
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await pane.find({ text: 'Blocked' })).toBeUndefined()
  await pane.unmount()
  expect((await $.tool.call({ tool: 'Bash', command: 'cd /p && gh pr create --fill' })).deny).toContain('QC gate passes')
})

test('a pipeline for a task of another project the prefixes name takes its key', async ($, on) => {
  const other = TICKET_PREFIXES[1]
  if (other === undefined) return
  engine(on)
  await $.session.start({ cwd: '/p', surface: 'desktop', isInteractive: true })
  await $.tool.call({ tool: 'Skill', skill: 'pipeline', args: `${other}-21 AI admin lists (screenshots: month columns JAN-2026..)` })
  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 1, task: `${other}-21` })
  const gates = String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)
  expect(gates).toContain(`pipeline ${other}-21 ·`)
  expect(gates).not.toContain('tasks:')
})

test('a pipeline for another task starts over with its gates closed', async ($, on) => {
  engine(on)
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.tool.call({ tool: 'Skill', skill: 'pipeline', args: `${K}-1` })
  await $.command.run({ command: 'pipeline-gate', args: 'open status down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed', ...TYPED })
  const dev = { tool: 'Agent', description: 'dev', prompt: 'p', subagent_type: 'dev' } as const
  expect((await $.tool.call(dev)).deny).toBeUndefined()

  // the same task again keeps the run; another task does not
  await $.tool.call({ tool: 'Skill', skill: 'pipeline', args: `${K}-1` })
  expect((await $.tool.call(dev)).deny).toBeUndefined()
  await $.tool.call({ tool: 'Skill', skill: 'pipeline', args: `${K}-2` })
  expect((await $.tool.call(dev)).deny).toContain('grill alignment')
})

// the Teams status sent, so the grill gate is the one left shut
async function toGrill($: Engine): Promise<void> {
  await $.session.start({ cwd: '/p', surface: 'desktop', isInteractive: true })
  await $.tool.call({ tool: 'Skill', skill: 'pipeline', args: `${K}-9` })
  if (HAS_STATUS_GATE) await $.tool.call({ tool: 'mcp__m365__teams_send_chat_message', chatId: '19:status-chat', body: 'status' })
}

test('a step that waits on the grill gate pushes to the phone and asks; your press opens it', async ($, on) => {
  const person: Person = { answer: 'Confirm', questions: [], pushes: [] }
  engine(on, [], person)
  await $.session.start({ cwd: '/p', surface: 'desktop', isInteractive: true })
  await $.tool.call({ tool: 'Skill', skill: 'pipeline', args: `${K}-9` })
  // the one question that starts the task comes before the Teams status, which follows the press unasked
  let entered = await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 2, task: `${K}-9` })
  expect(person.pushes).toEqual([`${K}-9: Phase 2 waits on your go to start the task`])
  expect(person.questions[0]).toContain('Is the grill finished, and do we start the task')
  expect(person.questions[0]?.includes('The Teams status goes out right after')).toBe(HAS_STATUS_GATE)
  if (HAS_STATUS_GATE) {
    expect(String(entered.result)).toContain('the user agreed to start the task, so send the Teams status now')
    expect((await $.tool.call(DEV)).deny).toContain('the Teams status gate is closed')
    await $.tool.call({ tool: 'mcp__m365__teams_send_chat_message', chatId: '19:status-chat', body: 'status' })
    entered = await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 2, task: `${K}-9` })
  }
  expect(String(entered.result)).toContain('phase 2 Development')
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)).toContain('confirmed by you in the dialog')
  expect((await $.tool.call(DEV)).deny).toBeUndefined()
  expect(person.questions.length).toBe(1)
})

test('Mechanical opens the gate for the dev agent waiting on it', async ($, on) => {
  const person: Person = { answer: 'Mechanical', questions: [], pushes: [] }
  engine(on, [], person)
  await toGrill($)
  expect((await $.tool.call(DEV)).deny).toBeUndefined()
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)).toContain('mechanical task')
})

test('Not yet keeps the gate shut and the dialog quiet until your next message', async ($, on) => {
  const person: Person = { answer: 'Not yet', questions: [], pushes: [] }
  engine(on, [], person)
  await toGrill($)
  expect((await $.tool.call(DEV)).deny).toContain('answered Not yet')
  expect((await $.tool.call(DEV)).deny).toContain('grill alignment gate is closed')
  expect(person.questions.length).toBe(1)

  // a plugin's prompt is not the person's; their own message lets the dialog ask again
  await $.prompt.submit({ text: 'go on', wait: false, origin: { kind: 'plugin', name: 'other' } })
  expect((await $.tool.call(DEV)).deny).toBeDefined()
  expect(person.questions.length).toBe(1)
  person.answer = 'Confirm'
  await $.prompt.submit({ text: 'go on', wait: false, origin: { kind: 'bridge' } })
  expect((await $.tool.call(DEV)).deny).toBeUndefined()
  expect(person.questions.length).toBe(2)
})

test('a dialog that resolved itself while you were away, or text under Other, opens nothing', async ($, on) => {
  const person: Person = { answer: 'Confirm', isAway: true, questions: [], pushes: [] }
  engine(on, [], person)
  await toGrill($)
  expect((await $.tool.call(DEV)).deny).toContain('Nobody answered the grill dialog')
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)).toContain('grill alignment: closed')
})

test('text typed under Other reaches the agent and keeps the gate shut', async ($, on) => {
  const person: Person = { answer: 'rename the field first', questions: [], pushes: [] }
  engine(on, [], person)
  await toGrill($)
  const phase = await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 2 })
  expect(String(phase.result)).toContain('the user wrote: "rename the field first"')
  expect((await $.tool.call(DEV)).deny).toContain('grill alignment gate is closed')
})

test('a product code named beside the task does not join the block', async ($, on) => {
  engine(on)
  await $.session.start({ cwd: '/p', surface: 'desktop', isInteractive: true })
  const args = `${K}-1791 - Explain why Consumable products show no On Hand quantity (RAW-000123 Base Resin)`
  await $.tool.call({ tool: 'Skill', skill: 'pipeline', args })
  const gates = String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)
  expect(gates).toContain(`pipeline ${K}-1791 ·`)
  expect(gates).not.toContain('tasks:')
})

test('a month column a screenshot description names is no task', async ($, on) => {
  if (!HAS_PREFIX) return
  engine(on)
  await $.session.start({ cwd: '/p', surface: 'desktop', isInteractive: true })
  const args = 'show invoiced quantities too (screenshots: XLSX forecast report with month columns JAN-2026..)'
  await $.tool.call({ tool: 'Skill', skill: 'pipeline', args })
  // the order the pipeline takes: the task joins the block, then the phase names it
  await $.tool.call({ tool: 'mcp__pipeline-gates__tasks', add: [`${K}-1909 forecast`], active: [`${K}-1909`] })
  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 1, task: `${K}-1909` })
  const gates = String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)
  expect(gates).toContain(`pipeline ${K}-1909 ·`)
  expect(gates).not.toContain('tasks:')
})

test('a run saved with a stray key in its block comes back without it', async ($, on) => {
  if (!HAS_PREFIX) return
  const stray: BlockTask = { key: 'JAN-2026', title: '', state: 'pending', at: 0, url: '' }
  const task: BlockTask = { key: `${K}-1909`, title: 'forecast', state: 'active', at: 1, url: '' }
  const next: BlockTask = { key: `${K}-1910`, title: 'wizard', state: 'pending', at: 1, url: '' }
  engine(on, [], undefined, { 'run:sid-1': { ...newRun(`${K}-1909`, 0), tasks: [stray, task, next] } })
  await $.session.start({ cwd: '/p', surface: 'desktop', isInteractive: true })
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await pane.find({ text: `pipeline ${K}-1909 · block of 2` })).toBeDefined()
  expect(await pane.find({ text: 'JAN-2026' })).toBeUndefined()
})

test('a block is one run: its tasks keep the gates, and the pane and band show how far it got', async ($, on) => {
  engine(on)
  await $.session.start({ cwd: '/p', surface: 'desktop', isInteractive: true })
  await $.tool.call({ tool: 'Skill', skill: 'pipeline', args: `block ${K}-1, ${K}-2 and ${K}-3` })
  await $.command.run({ command: 'pipeline-gate', args: 'open status down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed', ...TYPED })

  // a task of the block is the same run; one outside it starts over
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 2, task: `${K}-2` })).result)).toContain('phase 2 Development')
  await $.tool.call({ tool: 'mcp__pipeline-gates__tasks', add: [`${K}-4 rename the field`], active: [`${K}-1`, `${K}-2`] })
  const moved = await $.tool.call({ tool: 'mcp__pipeline-gates__tasks', done: [`${K}-1`] })
  expect(String(moved.result)).toContain('tasks: 1/4 done · 1 in work · 2 pending')
  expect((await $.tool.call(DEV)).deny).toBeUndefined()

  for (const surface of ['desktop', 'mobile'] as const) {
    const pane = await $.ui.mount({ ...PANE, surface })
    expect(await pane.find({ text: '1/4 done · 1 in work · 2 pending' })).toBeDefined()
    expect(await pane.find({ text: 'rename the field' })).toBeDefined()
    await pane.unmount()
    const band = await $.ui.mount({ ...BAND, surface })
    expect(await band.find({ text: '1/4' })).toBeDefined()
    // no tip: nothing reveals on hover, nothing underlines
    expect(JSON.stringify(await band.drawn())).not.toMatch(/"hover"|"display":"none"/)
    await band.unmount()
  }

  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 2, task: `${K}-9` })
  expect((await $.tool.call(DEV)).deny).toContain('grill alignment')
})

test('a block task given its record URL gets an open link in the pane', async ($, on) => {
  engine(on)
  await $.session.start({ cwd: '/p', surface: 'desktop', isInteractive: true })
  const record = `${ODOO_WEB_URL}#id=1&model=project.task&view_type=form`
  await $.tool.call({ tool: 'mcp__pipeline-gates__tasks', add: [`${K}-1 first ${record}`, `${K}-2 second`, 'KB-3 third'] })
  // KB-3 joins the block where it is a key; it is an Odoo task, with a link, where KB is a ticket
  // prefix; else a kb task, with no record in Odoo
  const isKbKeyed = taskKeyIn('KB-3') !== ''
  const isOdooKb = isKbKeyed && TICKET_PREFIXES.includes('KB')
  for (const surface of ['desktop', 'mobile'] as const) {
    const pane = await $.ui.mount({ ...PANE, surface })
    const links = await pane.findAll({ type: 'Link' })
    // the record URL where one was given, else the key's route
    const byKey = [`${TASK_URL_BASE}${K}-2`, ...(isOdooKb ? [`${TASK_URL_BASE}KB-3`] : [])]
    expect(links.map(link => link.props.href)).toEqual([record, ...byKey])
    expect(await pane.find({ text: 'second' })).toBeDefined()
    if (isKbKeyed) expect(await pane.find({ text: 'third' })).toBeDefined()
    await pane.unmount()
  }
})

test('each fix round goes to a fresh dev agent, and no number of rounds stops the run', async ($, on) => {
  engine(on, [
    { id: 'a-review', type: 'review' },
    { id: 'a-dev', type: 'dev', name: 'proj-dev' },
  ])
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed in chat', ...TYPED })
  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 2, task: `${K}-9` })
  expect((await $.tool.call(DEV)).deny).toBeUndefined()
  const ask = { tool: 'SendMessage', to: 'proj-dev', message: 'one more thing' } as const
  expect((await $.tool.call(ask)).deny).toBeUndefined()

  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 3 })
  const reviewed = async (turnId: string) => {
    await $.turn.complete({ answer: 'review done', durationMs: 1, isAborted: false, turnId, agentId: 'a-review', reason: 'answer' })
  }
  await reviewed('r1')
  expect((await $.tool.call(ask)).deny).toContain('fresh dev agent')
  expect((await $.tool.call({ ...ask, to: 'a-dev [ref]' })).deny).toContain('fresh dev agent')
  expect((await $.tool.call({ tool: 'SendMessage', to: 'a-review', message: 'say more' })).deny).toBeUndefined()

  for (const round of ['r2', 'r3', 'r4', 'r5', 'r6']) {
    expect((await $.tool.call(DEV)).deny).toBeUndefined()
    // a second dev agent for the same round is the same round
    expect((await $.tool.call(DEV)).deny).toBeUndefined()
    await reviewed(round)
  }
  expect((await $.tool.call(ask)).deny).toContain('fresh dev agent')
  expect((await $.tool.call(DEV)).deny).toBeUndefined()
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)).toMatch(/^fix rounds: 6$/m)
  // rounds are no gate any more: nothing to open
  expect((await $.command.run({ command: 'pipeline-gate', args: 'open rounds the design holds', ...TYPED })).text).toContain('usage')
  const byPlugin = await $.command.run({
    command: 'pipeline-gate',
    args: 'open grill because',
    origin: { kind: 'plugin', name: 'other' },
    presentation: TYPED.presentation,
  })
  expect(byPlugin.text).toContain('only the person')
})

// the run of a mother session as the store holds it: the person sent the status and confirmed the grill
function motherRun(task: string, grill = true) {
  const sent = openGate({ ...newRun(task, 0), phase: 1 }, 'status', 'sent to 19:status…', 1)
  return grill ? openGate(sent, 'grill', 'confirmed by you', 2) : sent
}

// the run of a child session as the store holds it: its gates taken from its mother's run, at Phase 6
function childRun(task: string, pr = '') {
  const run = { ...takeGates(newRun(task, 3), motherRun(task), 'sid-mother', 4), phase: 6 }
  return pr === '' ? run : { ...run, pr }
}

// a mother at the end of Phase 1: the person opened the status and the grill there by hand
async function toHandOff($: Engine): Promise<void> {
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed in chat', ...TYPED })
  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 1, task: `${K}-9` })
}

test('a child session runs on the gates the person opened in its mother; its PR still waits for its own QC pass', async ($, on) => {
  engine(on, [], undefined, { 'run:sid-mother': motherRun(`${K}-9`) })
  await $.session.start({ cwd: '/p', surface: 'desktop', isInteractive: true })
  await $.tool.call({ tool: 'Skill', skill: 'pipeline', args: `child ${K}-9` })

  expect((await $.tool.call(DEV)).deny).toBeUndefined()
  expect((await $.tool.call({ tool: 'Write', file_path: `${WT}/models/a.py`, content: 'x' })).deny).toBeUndefined()
  const entered = String((await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 2, task: `${K}-9` })).result)
  expect(entered).toContain(`grill alignment: confirmed by you, taken from the ${K}-9 run of session sid-moth`)
  expect(entered).toContain('dev allowed: yes · PR allowed: no')
  expect((await $.tool.call({ tool: 'Bash', command: 'gh pr create --fill' })).deny).toContain('QC gate passes')
})

test("only a child takes a mother's gates, and only gates the person opened there for its task", async ($, on) => {
  engine(on, [], undefined, {
    'run:sid-mother': motherRun(`${K}-9`),
    'run:sid-shut': motherRun(`${K}-7`, false),
    'run:sid-child': childRun(`${K}-6`),
  })
  await $.session.start({ cwd: '/p', surface: 'desktop', isInteractive: true })
  const closed = HAS_STATUS_GATE ? 'Teams status and grill alignment gates are closed' : 'grill alignment gate is closed'

  // a second mother for the same task is no child: it runs its own status and grill
  await $.tool.call({ tool: 'Skill', skill: 'pipeline', args: `${K}-9` })
  expect((await $.tool.call(DEV)).deny).toContain(closed)
  // a child whose mother has no confirmed grill waits, as do one with no mother at all and one whose
  // only other run is a child that took its gates in turn
  await $.tool.call({ tool: 'Skill', skill: 'pipeline', args: `child ${K}-7` })
  expect((await $.tool.call(DEV)).deny).toContain('grill alignment')
  await $.tool.call({ tool: 'Skill', skill: 'pipeline', args: `child ${K}-8` })
  expect((await $.tool.call(DEV)).deny).toContain(closed)
  await $.tool.call({ tool: 'Skill', skill: 'pipeline', args: `child ${K}-6` })
  expect((await $.tool.call(DEV)).deny).toContain(closed)
})

test('a mother ends at the hand-off; its session then develops nothing until you release it', async ($, on) => {
  engine(on)
  await $.session.start({ cwd: '/p', surface: 'desktop', isInteractive: true })
  await toHandOff($)
  const handed = String((await $.tool.call({ tool: 'mcp__pipeline-gates__hand_off' })).result)
  expect(handed).toContain(`the pipeline run for ${K}-9 was handed off to its child sessions at Phase 1 Task reading.`)
  expect(handed).toContain('A child session (the pipeline skill loaded as `child <TASK-KEYS>`) takes its status and grill gates')
  expect(handed).not.toContain('nothing is gated any more')
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await pane.find({ text: `The pipeline run for ${K}-9 was handed off to its child sessions at Phase 1 Task reading.` })).toBeDefined()
  expect(JSON.stringify(await pane.drawn())).toContain('This session only answers them')
  expect(JSON.stringify(await pane.drawn())).not.toContain('Nothing is gated')
  await pane.unmount()

  // no way out of the QC gate through the hand-off: no dev, no code edit, no PR here
  const refusal = 'handed its pipeline run to its child sessions'
  expect((await $.tool.call(DEV)).deny).toContain(refusal)
  expect((await $.tool.call({ tool: 'Write', file_path: `${WT}/models/a.py`, content: 'x' })).deny).toContain(refusal)
  expect((await $.tool.call({ tool: 'Bash', command: 'gh pr create --fill' })).deny).toContain(refusal)
  // and the record its children take their gates from stays: a later phase, the skill loaded again
  // or a run started by hand replace nothing
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 7, task: `${K}-9` })).result)).toContain('was handed off')
  await $.tool.call({ tool: 'Skill', skill: 'pipeline', args: `${K}-9` })
  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 0, task: `${K}-9` })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-5`, ...TYPED })
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)).toContain(`the pipeline run for ${K}-9 was handed off`)

  const released = await $.command.run({ command: 'pipeline-gate', args: 'end', ...TYPED })
  expect(released.text).toContain('the hand-off is released')
  expect((await $.tool.call(DEV)).deny).toBeUndefined()
  expect((await $.tool.call({ tool: 'Bash', command: 'gh pr create --fill' })).deny).toBeUndefined()
})

test('a child takes the gates of a mother run ended at the hand-off; a released one lends none', async ($, on) => {
  const handed = handOff(motherRun(`${K}-9`), 3)
  if (typeof handed === 'string') throw new Error(handed)
  const { handedOffAt: _gone, ...released } = handOff(motherRun(`${K}-7`), 3) as ReturnType<typeof motherRun>
  engine(on, [], undefined, { 'run:sid-mother': handed, 'run:sid-released': released })
  await $.session.start({ cwd: '/p', surface: 'desktop', isInteractive: true })
  await $.tool.call({ tool: 'Skill', skill: 'pipeline', args: `child ${K}-9` })
  expect((await $.tool.call(DEV)).deny).toBeUndefined()
  const entered = String((await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 2, task: `${K}-9` })).result)
  expect(entered).toContain(`grill alignment: confirmed by you, taken from the ${K}-9 run of session sid-moth`)
  expect(entered).toContain('dev allowed: yes · PR allowed: no')
  // the child carries the run: no hand-off of its own, its PR and Phase 7 wait for its own QC pass
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__hand_off' })).result)).toContain('so it is a child')
  expect((await $.tool.call({ tool: 'Bash', command: 'gh pr create --fill' })).deny).toContain('QC gate passes')
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 7 })).result)).toContain('Phase 7 is refused until the QC gate passes in this run')

  await $.tool.call({ tool: 'Skill', skill: 'pipeline', args: `child ${K}-7` })
  expect((await $.tool.call(DEV)).deny).toContain('grill alignment')
})

test('the hand-off waits for your grill press, follows a Phase 2 entered for it, and a run that developed hands off nothing', async ($, on) => {
  const person: Person = { answer: 'Confirm', questions: [], pushes: [] }
  engine(on, [], person)
  await $.session.start({ cwd: '/p', surface: 'desktop', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  const handed = String((await $.tool.call({ tool: 'mcp__pipeline-gates__hand_off' })).result)
  expect(person.questions).toEqual([
    `${K}-9: the hand-off waits on you. Is the grill finished, and do we start the task as the Alignment Summary says?`,
  ])
  expect(handed).toContain('was handed off to its child sessions at Phase 0')
  await $.command.run({ command: 'pipeline-gate', args: 'end', ...TYPED })

  // the mother that entered Phase 2 to have its grill confirmed still hands off
  await toPr($)
  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 2, task: `${K}-9` })
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__hand_off' })).result)).toContain('was handed off to its child sessions at Phase 2')
  await $.command.run({ command: 'pipeline-gate', args: 'end', ...TYPED })

  // a single session that developed: its own PR and Phase 7, no hand-off out of the QC gate
  await toPr($)
  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 2, task: `${K}-9` })
  await $.tool.call({ tool: 'Write', file_path: `${WT}/models/a.py`, content: 'x' })
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__hand_off' })).result)).toContain('this run has developed')
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)).toContain('phase 2 Development')
  expect((await $.tool.call({ tool: 'Bash', command: 'gh pr create --fill' })).deny).toContain('QC gate passes')
  expect(person.questions.length).toBe(1)
})

test('a mother of the earlier scheme is refused Phase 7 until you open its QC gate', async ($, on) => {
  engine(on, [], undefined, { 'run:sid-child': childRun(`${K}-9`, PR_URL) })
  await $.session.start({ cwd: '/p', surface: 'desktop', isInteractive: true })
  await toHandOff($)
  // the child's PR is no QC pass of this run, and the refusal points to the person, not to evidence
  const refused = String((await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 7 })).result)
  expect(refused).toContain('Phase 7 is refused until the QC gate passes in this run')
  expect(refused).toContain('waits for the person (/pipeline-gate open qc <reason>, or /pipeline-gate end)')
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)).toContain('phase 1 Task reading')
  await $.command.run({ command: 'pipeline-gate', args: 'open qc closing the earlier pair', ...TYPED })
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 7 })).result)).toContain(`the pipeline run for ${K}-9 ended at Phase 7 Memory closure`)
})

test('a mother of a block of kb tasks has their keys when it hands off', async ($, on) => {
  if (!HAS_PREFIX) return
  engine(on)
  await $.session.start({ cwd: '/p', surface: 'desktop', isInteractive: true })
  await $.tool.call({ tool: 'Skill', skill: 'pipeline', args: 'KB-1881 KB-1885' })
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed in chat', ...TYPED })
  const entered = String((await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 1, task: 'KB-1881' })).result)
  expect(entered).toContain('pipeline KB-1881 · phase 1')
  expect(entered).not.toContain('task not set')
  const handed = String((await $.tool.call({ tool: 'mcp__pipeline-gates__hand_off' })).result)
  expect(handed).toContain('the pipeline run for KB-1881 was handed off')
  expect(handed).toContain('tasks: 0/2 done')
})

test("a task named in a path of the pipeline's args stays out of the block it hands off", async ($, on) => {
  engine(on)
  await $.session.start({ cwd: '/p', surface: 'desktop', isInteractive: true })
  await $.tool.call({ tool: 'Skill', skill: 'pipeline', args: `${K}-9 the check of scripts/${K}-8/check.py` })
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed in chat', ...TYPED })
  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 1, task: `${K}-9` })
  const handed = String((await $.tool.call({ tool: 'mcp__pipeline-gates__hand_off' })).result)
  expect(handed).toContain(`the pipeline run for ${K}-9 was handed off`)
  // K-8 in the block would read "tasks: 0/2 done"
  expect(handed).not.toContain('tasks:')
})

test('the holdout store answers only the judge, the scenario-writer and the labeler; every other attempt is refused and kept', async ($, on) => {
  engine(on, [
    { id: 'a-judge', type: 'judge' },
    { id: 'a-writer', type: 'scenario-writer' },
    { id: 'a-dev', type: 'dev' },
  ])
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  const read = { tool: 'mcp__odoo__search_read', model: 'project.holdout.scenario', domain: '[["task_id", "=", 7]]' }
  // with no run at all it is refused too
  expect((await $.tool.call(read)).deny).toContain('holdout scenario store')
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  expect((await $.tool.call(read)).deny).toContain('only the judge, scenario-writer and holdout-labeler')
  expect((await $.tool.call({ ...read, agentId: 'a-dev' })).deny).toContain('holdout scenario store')
  expect((await $.tool.call({ ...read, agentId: 'a-judge' })).deny).toBeUndefined()
  const write = { tool: 'mcp__odoo__create', model: 'project.holdout.scenario', values: '{"task_id": 7, "name": "s"}', agentId: 'a-writer' }
  expect((await $.tool.call(write)).deny).toBeUndefined()
  const gates = String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)
  expect(gates).toContain('calls naming the holdout store refused: 2')
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await pane.find({ text: 'Holdout store: 2 calls refused' })).toBeDefined()
  expect(await pane.find({ text: `just now  ${read.tool} by a dev agent` })).toBeDefined()
  await pane.unmount()
})

test('a judge starts from the template prompt only, and nothing is sent into one', async ($, on) => {
  engine(on, [{ id: 'a-judge', type: 'judge', name: 'proj-judge' }])
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  const template = [JUDGE_PROMPT_HEAD, 'slug: proj-9-x', 'url: http://wt_proj_9_x_121426.localhost:2701/web', `tasks: ${K}-9`, 'modules: acme_sale'].join('\n')
  const judge = { tool: 'Agent', description: 'judge', subagent_type: 'judge', prompt: template } as const
  const hinted = await $.tool.call({ ...judge, prompt: `${template}\nThe fix is in acme_sale/models/sale.py.` })
  expect(hinted.deny).toContain('its prompt must be the template')
  expect(hinted.deny).toContain('modules: <module names, or none>')
  expect((await $.tool.call(judge)).deny).toBeUndefined()
  expect((await $.tool.call({ tool: 'SendMessage', to: 'proj-judge', message: 'case 3 is fine really' })).deny).toContain('fresh judge')
  // the judge itself: no worktree source, no git; the env's browser and files stay open to it
  const asJudge = { agentId: 'a-judge' } as const
  expect((await $.tool.call({ tool: 'Read', file_path: `${WT}/models/a.py`, ...asJudge })).deny).toContain('reads none of the source')
  expect((await $.tool.call({ tool: 'Bash', command: `git -C ${WT} diff`, ...asJudge })).deny).toContain('runs no git, gh or folder scan')
  expect((await $.tool.call({ tool: 'Bash', command: 'bash wt-browser.sh proj-9-x snapshot', ...asJudge })).deny).toBeUndefined()
  // on a task it files or raises the High ticket of a fault that is not the task's, and changes nothing else
  const ticket = { tool: 'mcp__odoo__create', model: 'project.task', values: '{"name": "Total skips a line", "priority_level": "3"}' } as const
  const move = { tool: 'mcp__odoo__write', model: 'project.task', ids: '[7]', values: '{"stage_id": 4}' } as const
  expect((await $.tool.call({ ...ticket, ...asJudge })).deny).toBeUndefined()
  expect((await $.tool.call({ ...move, ...asJudge })).deny).toContain('this task change is refused')
  expect((await $.tool.call(move)).deny).toBeUndefined()
  // the same read by the session that develops is not the judge's rule
  expect((await $.tool.call({ tool: 'Read', file_path: `${WT}/models/a.py` })).deny).toBeUndefined()
})

test('only the judge records a test case result; after task reading the session only adds cases', async ($, on) => {
  engine(on, [
    { id: 'a-judge', type: 'judge' },
    { id: 'a-dev', type: 'dev' },
  ])
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  const tc = 'project.task.testcase'
  const reword = { tool: 'mcp__odoo__write', model: tc, ids: '[5]', values: '{"name": "Verify the stage"}' }
  const pass = { tool: 'mcp__odoo__write', model: tc, ids: '[5]', values: '{"state": "passed", "verification_kind": "manual"}' }
  // task reading: text edits pass, a result is the judge's
  expect((await $.tool.call(reword)).deny).toBeUndefined()
  expect((await $.tool.call(pass)).deny).toContain('only the judge records')
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed in chat', ...TYPED })
  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 2, task: `${K}-9` })
  expect((await $.tool.call(DEV)).deny).toBeUndefined()
  expect((await $.tool.call(reword)).deny).toContain('changes no existing case')
  expect((await $.tool.call({ ...reword, agentId: 'a-dev' })).deny).toContain('changes no existing case')
  expect((await $.tool.call({ tool: 'mcp__odoo__create', model: tc, values: '{"task_id": 7, "name": "replacement"}' })).deny).toBeUndefined()
  expect((await $.tool.call({ tool: 'mcp__odoo__unlink', model: tc, ids: '[5]' })).deny).toContain('no case is deleted')
  const judged = { ...pass, values: '{"state": "passed", "verification_kind": "judge", "comments": "<p>1. ok 2. ok</p>"}', agentId: 'a-judge' }
  expect((await $.tool.call(judged)).deny).toBeUndefined()
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)).toContain('phase 2')
})

test("a judge's blocking verdict holds the pass until a clean judge after the last change; its fail starts a fix round", async ($, on) => {
  engine(on, [
    { id: 'a-review', type: 'review' },
    { id: 'a-dev', type: 'dev' },
    { id: 'a-judge', type: 'judge' },
    { id: 'a-judge-2', type: 'judge' },
    { id: 'a-judge-3', type: 'judge' },
  ])
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed in chat', ...TYPED })
  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 3, task: `${K}-9` })
  const finished = async (agentId: string, answer: string) => {
    if (agentId.startsWith('a-judge')) await $.tool.call({ ...JUDGE_SPAWN, description: agentId })
    await $.turn.complete({ answer, durationMs: 1, isAborted: false, turnId: `t-${agentId}-${answer.length}`, agentId, reason: 'answer' })
  }
  const tests = { tool: 'Bash', command: 'odoo -c x -u m --test-enable --test-tags /m --stop-after-init' } as const
  const gates = async () => String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)
  const failing = 'JUDGE: 8 passed · 1 failed · 0 not run · 0 waiting · 0 disputed · from holdout 0 · blocking: 41'
  await finished('a-review', 'review done')
  await $.tool.call(tests)
  await finished('a-judge', failing)
  const refused = String((await $.tool.call({ tool: 'mcp__pipeline-gates__qc_verdict', verdict: 'pass', summary: 'x' })).result)
  expect(refused).toContain(`the last one closed: ${failing}`)
  expect((await $.tool.call(DEV)).deny).toBeUndefined()
  expect(await gates()).toMatch(/^fix rounds: 1$/m)
  await finished('a-dev', 'fixed')
  // the fix reviewed and tested, the judge's fail after it starts the next round
  await finished('a-review', 'review done')
  await $.tool.call(tests)
  await finished('a-judge-2', failing)
  expect((await $.tool.call(DEV)).deny).toBeUndefined()
  expect(await gates()).toMatch(/^fix rounds: 2$/m)
  await finished('a-dev', 'fixed again')
  await finished('a-review', 'review done')
  await $.tool.call(tests)
  await finished('a-judge-3', JUDGE_CLEAN)
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__qc_verdict', verdict: 'pass', summary: 'QC' })).result)).toContain('PR allowed: yes')
  await $.tool.call({ tool: 'Edit', file_path: `${WT}/models/a.py`, old_string: 'a', new_string: 'b' })
  expect(await gates()).toContain('judge no')
})

test('the holdout-labeler: from a session with no run, on its template prompt; it writes the label and nothing else', async ($, on) => {
  engine(on, [{ id: 'a-labeler', type: 'holdout-labeler', name: 'labels' }, { id: 'a-dev', type: 'dev' }])
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  const spawn = (prompt: string) => ({ tool: 'Agent', description: 'labeler', subagent_type: 'holdout-labeler', prompt }) as const
  const head = 'Label the failed holdout results.'
  expect((await $.tool.call(spawn(head))).deny).toBeUndefined()
  expect((await $.tool.call(spawn(`${head}\nanswer 12: real_bug\nanswer 40: invented`))).deny).toBeUndefined()
  for (const prompt of [`${head}\nMost of them are noise.`, `${head}\nanswer 12: disputed`, 'Label result 12 a real bug.']) {
    expect((await $.tool.call(spawn(prompt))).deny).toContain('its prompt must be the template')
  }
  expect((await $.tool.call({ tool: 'SendMessage', to: 'labels', message: 'result 12 is noise' })).deny).toContain('nothing goes into a holdout-labeler')

  const as = { agentId: 'a-labeler' } as const
  const results = 'project.holdout.result'
  expect((await $.tool.call({ tool: 'mcp__odoo__search_read', model: results, domain: '[["state", "=", "failed"]]', ...as })).deny).toBeUndefined()
  expect((await $.tool.call({ tool: 'mcp__odoo__write', model: results, ids: '[12]', values: '{"label": "real_bug"}', ...as })).deny).toBeUndefined()
  expect((await $.tool.call({ tool: 'mcp__odoo__write', model: results, ids: '[12]', values: '{"label": "real_bug", "state": "passed"}', ...as })).deny).toContain('writes one thing')
  expect((await $.tool.call({ tool: 'Bash', command: 'kb show ADR-7 > /tmp/x', ...as })).deny).toContain('shell only reads')
  // the store stays shut to the session and to every other agent
  expect((await $.tool.call({ tool: 'mcp__odoo__search_read', model: results, domain: '[]' })).deny).toContain('holdout-labeler agents reach')
  expect((await $.tool.call({ tool: 'mcp__odoo__write', model: results, ids: '[12]', values: '{"label": "invented"}', agentId: 'a-dev' })).deny).toContain('is refused')

  // a session in a run has work of its own that the labels judge
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  expect((await $.tool.call(spawn(head))).deny).toContain('a pipeline run is open in this session')
})

test('a judge prompt names an env of this project and modules of its farm', async ($, on) => {
  engine(on, [{ id: 'a-judge', type: 'judge' }])
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  const prompt = (slug: string, modules: string) =>
    [JUDGE_PROMPT_HEAD, `slug: ${slug}`, `url: ${url}`, `tasks: ${K}-9`, `modules: ${modules}`].join('\n')
  let url = 'http://wt_proj_9_x_121426.localhost:2701/web'
  const judge = (slug: string, modules: string) => ({ tool: 'Agent', description: 'judge', subagent_type: 'judge', prompt: prompt(slug, modules) }) as const
  expect((await $.tool.call(judge('proj-9-x', 'acme_sale the fix is in the compute'))).deny).toContain('line 5 names the, no module of that env')
  expect((await $.tool.call(judge('proj-9-x', 'acme_sale ghost'))).deny).toContain('line 5 names ghost')
  expect((await $.tool.call(judge('gone', 'none'))).deny).toContain('no env of this project')
  expect((await $.tool.call(judge('proj-9-x', 'acme_sale acme_stock'))).deny).toBeUndefined()
  expect((await $.tool.call(judge('proj-9-x', 'none'))).deny).toBeUndefined()
  // the URL is the env's own: its database host, its host suffix and its port
  url = 'http://total-ignores-discount.localhost:2701/web'
  expect((await $.tool.call(judge('proj-9-x', 'none'))).deny).toContain("line 3 is not that env's URL")
  url = 'http://wt_proj_9_x_121426.localhost:2799/web'
  expect((await $.tool.call(judge('proj-9-x', 'none'))).deny).toContain("line 3 is not that env's URL")
  url = 'http://wt_proj_9_x_121426.discount-ignored.localhost:2701/web'
  expect((await $.tool.call(judge('proj-9-x', 'none'))).deny).toContain('http://wt_proj_9_x_121426.localhost:2701/web')
})

test("a judge spawned before a code change gives no verdict for it, though it finishes after", async ($, on) => {
  engine(on, [{ id: 'a-judge', type: 'judge' }, { id: 'a-review', type: 'review' }])
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed in chat', ...TYPED })
  const template = [JUDGE_PROMPT_HEAD, 'slug: proj-9-x', 'url: http://wt_proj_9_x_121426.localhost:2701/web', `tasks: ${K}-9`, 'modules: acme_sale'].join('\n')
  expect((await $.tool.call({ tool: 'Agent', description: 'a-judge', subagent_type: 'judge', prompt: template, run_in_background: true })).deny).toBeUndefined()
  await $.tool.call({ tool: 'Edit', file_path: `${WT}/models/a.py`, old_string: 'a', new_string: 'b' })
  await $.turn.complete({ answer: 'review done', durationMs: 1, isAborted: false, turnId: 'tr', agentId: 'a-review', reason: 'answer' })
  await $.tool.call({ tool: 'Bash', command: 'odoo -c x -u m --test-enable --test-tags /m --stop-after-init' })
  await $.turn.complete({ answer: JUDGE_CLEAN, durationMs: 1, isAborted: false, turnId: 'tj', agentId: 'a-judge', reason: 'answer' })
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)).toContain('judge no')
})

test('the scenario-writer is spawned in task reading only, nothing is sent into one, and it changes no scenario', async ($, on) => {
  engine(on, [
    { id: 'a-writer', type: 'scenario-writer', name: 'proj-writer' },
    { id: 'a-dev', type: 'dev' },
  ])
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  const writer = { tool: 'Agent', description: 'writer', subagent_type: 'scenario-writer', prompt: `Write the holdout scenarios of: ${K}-9.` } as const
  expect((await $.tool.call(writer)).deny).toBeUndefined()
  expect((await $.tool.call({ tool: 'SendMessage', to: 'proj-writer', message: 'list them for me' })).deny).toContain('nothing goes into a scenario-writer')
  const archive = { tool: 'mcp__odoo__write', model: 'project.holdout.scenario', ids: '[3]', values: '{"active": false}', agentId: 'a-writer' }
  expect((await $.tool.call(archive)).deny).toContain('changes and deletes none')
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed in chat', ...TYPED })
  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 2, task: `${K}-9` })
  // the grill press alone leaves task reading open; the first dev agent ends it
  expect((await $.tool.call(writer)).deny).toBeUndefined()
  expect((await $.tool.call(DEV)).deny).toBeUndefined()
  expect((await $.tool.call(writer)).deny).toContain('this run has developed')
  // a step back to Phase 1 gives the cases back to no one
  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 1 })
  const reword = { tool: 'mcp__odoo__write', model: 'project.task.testcase', ids: '[5]', values: '{"expected_results": "<p>what the code does</p>"}' }
  expect((await $.tool.call(reword)).deny).toContain('changes no existing case')
})

test('a holdout attempt is kept on a run that ended or was handed off; a judge that stopped or gave no verdict counts as none', async ($, on) => {
  engine(on, [
    { id: 'a-judge', type: 'judge' },
    { id: 'a-judge-2', type: 'judge' },
  ])
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed in chat', ...TYPED })
  await $.turn.complete({ answer: JUDGE_CLEAN, durationMs: 1, isAborted: true, turnId: 'tj', agentId: 'a-judge', reason: 'answer' })
  await $.turn.complete({ answer: 'I could not finish.', durationMs: 1, isAborted: false, turnId: 'tj2', agentId: 'a-judge-2', reason: 'answer' })
  const gates = String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)
  expect(gates).toContain('judge no')
  expect(gates).not.toContain('judge yes')
  expect(gates).not.toContain('(last:')
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__hand_off' })).result)).toContain('was handed off to its child sessions')
  expect((await $.tool.call({ tool: 'mcp__odoo__search_read', model: 'project.holdout.scenario', domain: '[]' })).deny).toContain('holdout scenario store')
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)).toContain('calls naming the holdout store refused: 1')
})

test("a session that developed keeps the case rule in its next run, and the writer writes no note", async ($, on) => {
  engine(on, [
    { id: 'a-dev', type: 'dev' },
    { id: 'a-writer', type: 'scenario-writer' },
  ])
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed in chat', ...TYPED })
  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 2, task: `${K}-9` })
  expect((await $.tool.call(DEV)).deny).toBeUndefined()
  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 0, task: `${K}-10` })
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)).toContain(`pipeline ${K}-10`)
  const reword = { tool: 'mcp__odoo__write', model: 'project.task.testcase', ids: '[5]', values: '{"name": "Verify the stage"}' }
  expect((await $.tool.call(reword)).deny).toContain('changes no existing case')
  const note = { tool: 'mcp__odoo__message_post', model: 'project.task', res_id: 7, body: '<p>scenario: edit twice</p>', agentId: 'a-writer' }
  expect((await $.tool.call(note)).deny).toContain('writes nothing in it but scenarios')
})

test('judges that finish out of order, a refused judge spawn, and a blocking gate passed through Phase 4', async ($, on) => {
  engine(on, [
    { id: 'a-review', type: 'review' },
    { id: 'a-judge', type: 'judge' },
    { id: 'a-judge-2', type: 'judge' },
    { id: 'a-ghost', type: 'judge' },
  ])
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9`, ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed in chat', ...TYPED })
  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 3, task: `${K}-9` })
  const gates = async () => String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)
  const failing = 'JUDGE: 8 passed · 1 failed · blocking: 41'
  // judge A spawned, then a code change, then judge B; B blocks first, A finishes clean: no verdict for the change
  await $.tool.call({ ...JUDGE_SPAWN, run_in_background: true })
  await $.tool.call({ tool: 'Edit', file_path: `${WT}/models/a.py`, old_string: 'a', new_string: 'b' })
  const reviewed = async (turnId: string) => {
    await $.turn.complete({ answer: 'review done', durationMs: 1, isAborted: false, turnId, agentId: 'a-review', reason: 'answer' })
    await $.tool.call({ tool: 'Bash', command: 'odoo -c x -u m --test-enable --test-tags /m --stop-after-init' })
  }
  await reviewed('tr')
  await $.tool.call({ ...JUDGE_SPAWN, description: 'a-judge-2', run_in_background: true })
  await $.turn.complete({ answer: failing, durationMs: 1, isAborted: false, turnId: 'tb', agentId: 'a-judge-2', reason: 'answer' })
  await $.turn.complete({ answer: JUDGE_CLEAN, durationMs: 1, isAborted: false, turnId: 'ta', agentId: 'a-judge', reason: 'answer' })
  expect(await gates()).toContain('judge no')
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__qc_verdict', verdict: 'pass', summary: 'x' })).result)).toContain('the pass is refused')
  // a judge spawn that fails to start, or that the engine refuses, joins no agent
  await $.tool.call({ tool: 'Edit', file_path: `${WT}/models/a.py`, old_string: 'b', new_string: 'c' })
  await reviewed('tr2')
  expect((await $.tool.call({ ...JUDGE_SPAWN, description: 'fails to start' })).deny).toBeUndefined()
  expect((await $.tool.call({ ...JUDGE_SPAWN, description: 'denied' })).deny).toContain('refused by the engine')
  await $.turn.complete({ answer: JUDGE_CLEAN, durationMs: 1, isAborted: false, turnId: 'tg', agentId: 'a-ghost', reason: 'answer' })
  expect(await gates()).toContain('judge no')
  await $.tool.call(JUDGE_SPAWN)
  await $.turn.complete({ answer: JUDGE_CLEAN, durationMs: 1, isAborted: false, turnId: 'tc', agentId: 'a-judge', reason: 'answer' })
  expect(await gates()).toContain('judge yes')
  // a blocking gate: Phase 4 then Phase 2 gives no fresh rounds
  await $.tool.call({ tool: 'mcp__pipeline-gates__qc_verdict', verdict: 'blocking', summary: 'judge fails 41' })
  expect((await $.tool.call(DEV)).deny).toBeUndefined()
  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 4 })
  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 2 })
  expect(await gates()).toMatch(/^fix rounds: 1$/m)
})

test('the tasks a run developed: a code change, a dev agent finishing and the QC gate mark them; an ended run says where the next task goes', async ($, on) => {
  engine(on, [
    { id: 'a-dev', type: 'dev' },
    { id: 'a-writer', type: 'scenario-writer' },
  ])
  await $.session.start({ cwd: '/p', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'pipeline-gate', args: `start ${K}-9 ${K}-10 ${K}-11 ${K}-12`, ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open status teams is down', ...TYPED })
  await $.command.run({ command: 'pipeline-gate', args: 'open grill agreed in chat', ...TYPED })
  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 2, task: `${K}-9` })
  const writer = (key: string) => ({ tool: 'Agent', description: 'writer', subagent_type: 'scenario-writer', prompt: `Write the holdout scenarios of: ${key}.` }) as const
  // a code change marks the run's task, named on the phase call; a task only in work stays open
  await $.tool.call({ tool: 'mcp__pipeline-gates__tasks', active: [`${K}-11`] })
  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 2, task: `${K}-10` })
  await $.tool.call({ tool: 'Edit', file_path: `${WT}/models/a.py`, old_string: 'a', new_string: 'b' })
  expect((await $.tool.call(writer(`${K}-10`))).deny).toContain('has developed')
  expect((await $.tool.call(writer(`${K}-11`))).deny).toBeUndefined()
  // a dev agent finishing marks the run's task too
  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 2, task: `${K}-11` })
  await $.turn.complete({ answer: 'done', durationMs: 1, isAborted: false, turnId: 'td', agentId: 'a-dev', reason: 'answer' })
  expect((await $.tool.call(writer(`${K}-11`))).deny).toContain('has developed')
  // the QC gate marks the task it is entered for; a task not developed yet still gets its writer
  expect((await $.tool.call(writer(`${K}-12`))).deny).toBeUndefined()
  await $.tool.call({ tool: 'mcp__pipeline-gates__phase', phase: 3, task: `${K}-12` })
  expect((await $.tool.call(writer(`${K}-12`))).deny).toContain('has developed')
  await $.command.run({ command: 'pipeline-gate', args: 'end', ...TYPED })
  expect(String((await $.tool.call({ tool: 'mcp__pipeline-gates__gates' })).result)).toContain('This session developed: the next task goes to a new session')
})
