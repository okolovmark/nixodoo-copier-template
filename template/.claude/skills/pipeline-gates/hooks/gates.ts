import type { BlockTask, Gate, GateName, Run, TaskState } from '../types'
import { RELEASE_NOTES_DIR, TICKET_PREFIXES } from './config'

export const PHASES = [
  'Memory bootstrap',
  'Task reading',
  'Development',
  'QC gate',
  'Documentation',
  'Demo video (optional)',
  'Pull request',
  'Memory closure',
] as const

// where the pipeline skill keeps each phase's steps, in the order of PHASES
export const PHASE_FILES = [
  'phase-0-memory.md',
  'phase-1-task.md',
  'phase-2-development.md',
  'phase-3-qc-gate.md',
  'phase-4-documentation.md',
  'phase-5-demo.md',
  'phase-6-pull-request.md',
  'phase-7-closure.md',
] as const

export function phaseFileLine(phase: number): string {
  return `Phase ${phase}'s steps: .claude/skills/pipeline/references/${PHASE_FILES[phase]} (read it before the first one, and again after a compaction)`
}

export const GATE_LABELS: Record<GateName, string> = {
  status: 'Teams status',
  grill: 'grill alignment',
  qc: 'QC verdict',
}

// the grill dialog, the one question that starts a task: a press on its first two options opens the
// gate, as the pane's buttons do
export const ASK_CONFIRM = 'Confirm'
export const ASK_MECHANICAL = 'Mechanical'
export const ASK_NOT_YET = 'Not yet'
export const ASK_HEADER = 'Grill gate'
const ASK_START = 'Is the grill finished, and do we start the task as the Alignment Summary says?'
const ASK_STATUS = 'The Teams status goes out right after, with no other question.'

const FILE_TOOLS = new Set(['Edit', 'Write', 'MultiEdit', 'NotebookEdit'])
const WORKTREE = /\/\.worktrees\/(?!_env\/)[A-Za-z0-9][A-Za-z0-9._-]*\//
// what the documenter writes: never a code change, so it never voids a QC pass
const DOC_PATH = /\/readme\/|\/README\.(?:rst|md)$|\/static\/description\/|\.puml$/
const TEST_SUMMARY = /(\d+) failed, (\d+) error\(s\) of (\d+) tests/g
// an addons source file edited outside .worktrees/ (a worktree of another repository, the main checkout)
const SOURCE_FILE = /\.(?:py|js|xml|csv|scss|css|sql|po)$/
const TOOLING_PATH = /\/\.claude\/|\/\.kb\/|\/\.git\/|^\/tmp\/|\/\.worktrees\/_env\//
// a command that only reads an earlier run's log: its result line is no new run
const RESULT_LINE = /odoo\.tests\.result: \d+ failed, \d+ error\(s\) of \d+ tests/
const LOG_READER = /^(?:cat|tail|head|less|more|grep|egrep|fgrep|rg|sed|awk|cut|sort|uniq|wc|jq)\b/
const ENV_PREFIX = /^(?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)+/
const PR_CREATE = /\bgh\s+pr\s+create\b/
const PR_URL = /https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/pull\/\d+/
// A task key is one of the ticket prefixes and a number, so prose naming a month column (JAN-2026),
// a standard (ISO-9001) or a project the prefixes do not name stays out of the block; without a
// prefix, any word-dash-number. Task keys number a project's tasks from an unpadded sequence, so a
// key's number never starts with 0: product codes are zero-padded (RAW-000123, ASM-004567). Every
// project keeps kb and takes a kb task as KB-<its id>, unless KB is one of its ticket prefixes. A key
// followed by a file extension or a path separator names a task's files (scripts/KB-1890/check.py,
// KB-1890.md), not a task, so it is none; a separator before another key or number (KB-1/KB-2,
// KB-1/2) still parts two keys, and a key that ends a link (/tasks/KB-1) is one.
const ARE_KB_KEYS_KB_TASKS = !TICKET_PREFIXES.includes('KB')
export const TASK_PREFIXES: readonly string[] =
  TICKET_PREFIXES.length > 0 && ARE_KB_KEYS_KB_TASKS ? [...TICKET_PREFIXES, 'KB'] : TICKET_PREFIXES
const KEY_PREFIX =
  TASK_PREFIXES.length === 0
    ? '[A-Z][A-Z0-9]{1,9}'
    : `(?:${TASK_PREFIXES.map(prefix => prefix.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})`
const TASK_KEY = new RegExp(
  `\\b${KEY_PREFIX}-[1-9]\\d*\\b(?!\\.[A-Za-z]|[/\\\\](?!(?:${KEY_PREFIX}-)?[1-9]\\d*\\b))`,
)

// a kb task has no record in Odoo: its key opens nothing at TASK_URL_BASE
export function isKbKey(key: string): boolean {
  return ARE_KB_KEYS_KB_TASKS && key.startsWith('KB-')
}

export function newRun(task: string, now: number, hasStatusGate = true): Run {
  return {
    task,
    startedAt: now,
    phase: 0,
    phaseAt: PHASES.map((_, i) => (i === 0 ? now : 0)),
    status: hasStatusGate ? null : { isOpen: true, how: 'no Teams status flow in this project', at: now },
    grill: null,
    qc: null,
    qcSeq: 0,
    seq: 0,
    lastChange: 0,
    lastReview: 0,
    lastGreen: 0,
    lastTests: '',
    blocked: [],
    isAskMuted: false,
    isDone: false,
  }
}

export function isActive(run: Run | null): run is Run {
  return run !== null && !run.isDone
}

export function filePathOf(tool: string, input: Record<string, unknown>): string | null {
  if (!FILE_TOOLS.has(tool)) return null
  const path = typeof input.file_path === 'string' ? input.file_path : input.notebook_path
  return typeof path === 'string' ? path : null
}

export function isWorktreeCode(path: string): boolean {
  return WORKTREE.test(path)
}

// a code change: any file of a session worktree, or an addons source file anywhere but the tooling's own paths
export function isCodeEdit(path: string): boolean {
  return isWorktreeCode(path) || (SOURCE_FILE.test(path) && !TOOLING_PATH.test(path))
}

// an Odoo test run: the command enables the tests, or a wrapper's output carries the result line
export function isTestRun(command: string, output: string): boolean {
  if (command.includes('--test-enable')) return true
  return RESULT_LINE.test(output) && !LOG_READER.test(command.trim().replace(ENV_PREFIX, ''))
}

export function isDocPath(path: string): boolean {
  return DOC_PATH.test(path) || isReleaseNotePath(path)
}

// a task's release note: text for the users, written after the QC pass
export function isReleaseNotePath(path: string): boolean {
  return path.includes(RELEASE_NOTES_DIR) && path.endsWith('.html')
}

// One simple command of a shell line: its words with the quotes taken off, and the here-documents fed
// to it. REDIRECT stands before a redirection's target, which is no word of the command.
type ShellCommand = { words: string[]; heredocs: string[] }
const REDIRECT = '\u0000>'
// before the source of an input redirection, which is read, not written
const READ_REDIRECT = '\u0000<'
const isRedirect = (word: string | undefined): boolean => word === REDIRECT || word === READ_REDIRECT
const ASSIGNMENT = /^[A-Za-z_][A-Za-z0-9_]*\+?=/
// what may stand before the program a simple command runs
const RESERVED = new Set(['!', '{', 'if', 'then', 'elif', 'else', 'while', 'until', 'do'])
// programs that run the program after them, past their own options and a count or a duration
const WRAPPERS = new Set(['builtin', 'command', 'env', 'exec', 'nice', 'nohup', 'sudo', 'time', 'timeout'])
const SHELLS = new Set(['bash', 'dash', 'ksh', 'sh', 'zsh'])

// Splits a shell line the way the shell does, far enough to tell which programs it runs: quotes and
// here-documents are text, $( ) and backticks are commands of their own. Nested, the scan stops at
// the `)` that closes its $( ), and `end` is where it stopped.
function scanShell(src: string, start = 0, isNested = false): { commands: ShellCommand[]; end: number } {
  const commands: ShellCommand[] = []
  const pending: { delimiter: string; stripsTabs: boolean; command: ShellCommand }[] = []
  let current: ShellCommand = { words: [], heredocs: [] }
  let word: string | null = null
  let depth = 0
  const endWord = () => {
    if (word !== null) current.words.push(word)
    word = null
  }
  const endCommand = () => {
    endWord()
    if (current.words.length > 0) commands.push(current)
    current = { words: [], heredocs: [] }
  }
  // a substitution's commands are the line's commands too; its text stays in the word
  const substitute = (from: number): number => {
    const inner = scanShell(src, from + 2, true)
    commands.push(...inner.commands)
    word = (word ?? '') + src.slice(from, inner.end + 1)
    return inner.end + 1
  }
  const backticks = (from: number): number => {
    let close = from + 1
    while (close < src.length && src.charAt(close) !== '`') close += src.charAt(close) === '\\' ? 2 : 1
    commands.push(...scanShell(src.slice(from + 1, close)).commands)
    word = (word ?? '') + src.slice(from, close + 1)
    return close + 1
  }
  // <<DELIM, <<-DELIM, <<'DELIM': the body starts on the next line
  const heredoc = (from: number): number => {
    let at = from + 2
    const stripsTabs = src.charAt(at) === '-'
    if (stripsTabs) at++
    while (src.charAt(at) === ' ' || src.charAt(at) === '\t') at++
    let delimiter = ''
    while (at < src.length && !/[\s;&|<>()]/.test(src.charAt(at))) {
      const c = src.charAt(at)
      if (c === "'" || c === '"') {
        const close = src.indexOf(c, at + 1)
        const stop = close === -1 ? src.length : close
        delimiter += src.slice(at + 1, stop)
        at = stop + 1
      } else {
        delimiter += c === '\\' ? src.charAt(at + 1) : c
        at += c === '\\' ? 2 : 1
      }
    }
    pending.push({ delimiter, stripsTabs, command: current })
    return at
  }
  // the bodies of the here-documents the line just ended opened, each up to its delimiter line
  const readHeredocs = (from: number): number => {
    let at = from
    for (const doc of pending) {
      const lines: string[] = []
      while (at < src.length) {
        const newline = src.indexOf('\n', at)
        const stop = newline === -1 ? src.length : newline
        const line = doc.stripsTabs ? src.slice(at, stop).replace(/^\t+/, '') : src.slice(at, stop)
        at = stop + 1
        if (line === doc.delimiter) break
        lines.push(line)
      }
      doc.command.heredocs.push(lines.join('\n'))
    }
    pending.length = 0
    return at
  }

  let i = start
  while (i < src.length) {
    const c = src.charAt(i)
    const next = src.charAt(i + 1)
    if (c === '\\') {
      // an escaped character is text; an escaped newline joins the lines
      if (next !== '\n') word = (word ?? '') + next
      i += 2
    } else if (c === "'") {
      const close = src.indexOf("'", i + 1)
      const stop = close === -1 ? src.length : close
      word = (word ?? '') + src.slice(i + 1, stop)
      i = stop + 1
    } else if (c === '"') {
      word = word ?? ''
      i++
      while (i < src.length && src.charAt(i) !== '"') {
        const d = src.charAt(i)
        if (d === '\\' && i + 1 < src.length && '$`"\\\n'.includes(src.charAt(i + 1))) {
          if (src.charAt(i + 1) !== '\n') word += src.charAt(i + 1)
          i += 2
        } else if (d === '$' && src.charAt(i + 1) === '(') i = substitute(i)
        else if (d === '`') i = backticks(i)
        else {
          word += d
          i++
        }
      }
      i++
    } else if (c === '`') i = backticks(i)
    else if (c === '$' && next === '(') i = substitute(i)
    else if (c === '#' && word === null) {
      const newline = src.indexOf('\n', i)
      i = newline === -1 ? src.length : newline
    } else if (c === ' ' || c === '\t') {
      endWord()
      i++
    } else if (c === '\n') {
      endCommand()
      i = readHeredocs(i + 1)
    } else if (c === '(') {
      endCommand()
      depth++
      i++
    } else if (c === ')') {
      endCommand()
      if (depth === 0 && isNested) return { commands, end: i }
      depth = Math.max(0, depth - 1)
      i++
    } else if (c === ';' || c === '|' || (c === '&' && next !== '>')) {
      endCommand()
      i++
    } else if (c === '<' && next === '<' && src.charAt(i + 2) !== '<') {
      endWord()
      i = heredoc(i)
    } else if (c === '<' || c === '>' || c === '&') {
      // a redirection (2>&1, &>log, <<<text): a file descriptor before it is no word either
      if (word !== null && /^\d+$/.test(word)) word = null
      endWord()
      // <> opens it for writing too
      current.words.push(c === '<' && next !== '>' ? READ_REDIRECT : REDIRECT)
      i++
      while (i < src.length && '<>&|'.includes(src.charAt(i))) i++
    } else {
      word = (word ?? '') + c
      i++
    }
  }
  endCommand()
  return { commands, end: src.length }
}

// the program a simple command runs, then its arguments: past assignments, redirections, reserved
// words and the wrappers that run the program after them
function programOf(words: readonly string[]): string[] {
  const args = words.filter((word, i) => !isRedirect(word) && !isRedirect(words[i - 1]))
  let at = 0
  let isWrapped = false
  while (at < args.length) {
    const word = args[at] ?? ''
    if (ASSIGNMENT.test(word) || RESERVED.has(word)) at++
    else if (WRAPPERS.has(word)) {
      isWrapped = true
      at++
    } else if (isWrapped && /^(?:-|\d+(?:\.\d+)?[smhd]?$)/.test(word)) at++
    else break
  }
  return args.slice(at)
}

// gh pr create, or its alias gh pr new; a --repo may stand before the subcommand
function isGhPrCreate(args: readonly string[]): boolean {
  const words = args.filter((word, i) => !word.startsWith('-') && !/^(?:-R|--repo)$/.test(args[i - 1] ?? ''))
  return words[0] === 'pr' && (words[1] === 'create' || words[1] === 'new')
}

// A command line that runs gh pr create: as a program of its own (after `cd … &&`, in a $( ) or
// backticks, under env or timeout), or through a shell's -c script, eval, or a here-document fed to a
// shell. The words inside a quoted argument, or a here-document fed to anything else, are text and
// no command: a `kb add` note may name it. Nested more than a few shells deep, the plain text decides.
export function isPrCreate(command: string, depth = 0): boolean {
  if (depth > 3) return PR_CREATE.test(command)
  return scanShell(command).commands.some(({ words, heredocs }) => {
    const [program = '', ...args] = programOf(words)
    const name = program.slice(program.lastIndexOf('/') + 1)
    if (name === 'gh') return isGhPrCreate(args)
    if (name === 'eval') return isPrCreate(args.join(' '), depth + 1)
    if (!SHELLS.has(name)) return false
    const script = args.findIndex(arg => /^-[A-Za-z]*c[A-Za-z]*$/.test(arg))
    return script === -1 ? heredocs.some(body => isPrCreate(body, depth + 1)) : isPrCreate(args[script + 1] ?? '', depth + 1)
  })
}

// The programs that change files, as a Bash command runs them: a file written by the shell, in place,
// by a copy or a formatter, git putting files back, and a script that writes the files it names.
const FILE_WRITERS = new Set(['tee', 'rm', 'truncate', 'touch', 'unlink', 'shred'])
const IN_PLACE_EDITORS = new Set(['sed', 'perl', 'ruby'])
// the in-place flag of sed, perl and ruby, bundled or not; never -M, -m, -I or -r, whose values may hold an i
const IN_PLACE = /^-(?![MmIr])[A-Za-z0-9]*i|^--in-place/
const COPIERS = new Set(['cp', 'mv', 'install', 'ln', 'rsync'])
// formatters, with the options that make them write; prettier, eslint and autopep8 print unless told to write
const FORMATTERS: Record<string, (args: readonly string[]) => boolean> = {
  ruff: args => args[0] === 'format' || args.some(arg => arg.startsWith('--fix') && arg !== '--fix=false'),
  black: () => true,
  isort: args => !args.some(arg => arg === '-c' || arg === '--check-only'),
  autopep8: args => args.some(arg => /^-[A-Za-z]*i$|^--in-place$/.test(arg)),
  autoflake: args => args.some(arg => /^-[A-Za-z]*i$|^--in-place$/.test(arg)),
  prettier: args => args.includes('--write') || args.includes('-w'),
  eslint: args => args.includes('--fix'),
  'pre-commit': args => args[0] === 'run',
}
// launchers that run the program after them: uvx ruff, uv run ruff, npx prettier, pipx run black
const LAUNCHERS: Record<string, number> = { uvx: 1, npx: 1, bunx: 1, uv: 2, pipx: 2 }
const GIT_WRITES = new Set([
  'am',
  'apply',
  'checkout',
  'cherry-pick',
  'clean',
  'merge',
  'mv',
  'pull',
  'rebase',
  'reset',
  'restore',
  'revert',
  'rm',
  'stash',
  'switch',
])
const INTERPRETER = /^(?:python[\d.]*|node|perl|ruby|php|deno|bun)$/
// a script that writes the file it opens: its target, a literal or a name the script assigned one
const WRITE_CALL =
  /\bopen\(\s*([^,()]+?)\s*,\s*(?:mode\s*=\s*)?['"][wax]|\b(?:write|append)File(?:Sync)?\(\s*([^,()]+?)\s*,|\bPath\(\s*([^()]+?)\s*\)\.(?:write_text|write_bytes|touch|unlink)\(/g
// a script file of the tooling writes no code; a scratch script is judged by what it is given
const TOOLING_SCRIPT = /\/\.claude\/|\/\.kb\/|\/\.worktrees\/_env\//

// a word of a command as a path: its leading variable expanded where the line set it, relative to the
// folder the line moved to
function pathOf(word: string, dir: string, vars: ReadonlyMap<string, string>): string {
  const expanded = word.replace(/^\$\{?([A-Za-z_]\w*)\}?/, (whole, name: string) =>
    name === 'PWD' ? dir : name === 'HOME' ? '~' : (vars.get(name) ?? whole),
  )
  return /^[/~$]/.test(expanded) ? expanded : `${dir}/${expanded.replace(/^\.\//, '')}`
}

// The files an inline script writes, where it spells them out.
function scriptWrites(script: string): string[] {
  // the literals an expression stands for: itself quoted, or every value a name is assigned; null when
  // one is not a literal, or the name is a parameter, whose values come from the calls
  const literals = (expression: string): string[] | null => {
    const quoted = /^(['"])(.*)\1$/.exec(expression.trim())
    if (quoted !== null) return [quoted[2] ?? '']
    const name = /^[A-Za-z_]\w*$/.exec(expression.trim())?.[0]
    if (name === undefined) return null
    const isParameter = new RegExp(`\\bdef\\s+\\w+\\([^)]*\\b${name}\\b|\\blambda\\b[^:]*\\b${name}\\b|\\bfunction\\b[^(]*\\([^)]*\\b${name}\\b`).test(script)
    const values = [...script.matchAll(new RegExp(`(?:^|[^\\w.])${name}\\s*=(?!=)\\s*([^\\n;]*)`, 'g'))].map(
      match => /^(?:Path\()?(['"])([^'"]*)\1/.exec(match[1] ?? '')?.[2] ?? null,
    )
    return isParameter || values.length === 0 || values.includes(null) ? null : (values as string[])
  }
  // a target the script does not spell out is left to the effect check
  return [...script.matchAll(WRITE_CALL)].flatMap(match => literals(match[1] ?? match[2] ?? match[3] ?? '') ?? [])
}

// The code files a Bash command writes, as far as its text tells: what Edit and Write would have done.
// `dir` is the folder it starts in.
export function bashCodeWrites(command: string, dir: string): string[] {
  return [...new Set(shellWrites(command, dir, new Map(), 0))].filter(isCodeEdit)
}

function shellWrites(command: string, start: string, outer: ReadonlyMap<string, string>, depth: number): string[] {
  let dir = start
  const vars = new Map(outer)
  const written: string[] = []
  const at = (word: string) => pathOf(word, dir, vars)
  const run = (name: string, rest: readonly string[], heredocs: readonly string[]): void => {
    const operands = rest.filter(arg => !arg.startsWith('-'))
    if (name in LAUNCHERS) {
      const skip = LAUNCHERS[name] ?? 1
      if (name === 'uvx' || name === 'npx' || name === 'bunx' || rest[0] === 'run') {
        const program = rest.slice(skip - 1).filter(arg => !arg.startsWith('-'))
        const at0 = rest.indexOf(program[0] ?? '')
        if (at0 !== -1) run(program[0] ?? '', rest.slice(at0 + 1), heredocs)
      }
    } else if (name === 'cd') dir = at(operands[0] ?? '~')
    else if (FILE_WRITERS.has(name)) written.push(...operands.map(at))
    else if (IN_PLACE_EDITORS.has(name) && rest.some(arg => IN_PLACE.test(arg))) {
      // the script: the first operand of sed without -e or -f, the value of perl's and ruby's -e
      const values = new Set(rest.filter((_, i) => /^-[A-Za-z]*[eEf]$/.test(rest[i - 1] ?? '')))
      const files = operands.filter(arg => !values.has(arg))
      written.push(...(name === 'sed' && values.size === 0 ? files.slice(1) : files).map(at))
    } else if (COPIERS.has(name)) {
      const target = rest.findIndex(arg => arg === '-t' || arg === '--target-directory')
      const isLinkHere = name === 'ln' && target === -1 && operands.length === 1
      const dest = isLinkHere ? '.' : target === -1 ? (operands[operands.length - 1] ?? '') : (rest[target + 1] ?? '')
      const sources = isLinkHere ? operands : target === -1 ? operands.slice(0, -1) : operands.filter(arg => arg !== dest)
      // into a folder: the files land there under their own names
      const isFolder = dest.endsWith('/') || !/\.\w+$/.test(dest)
      const base = (source: string) => source.slice(source.lastIndexOf('/') + 1)
      written.push(...(isFolder ? sources.map(source => at(`${dest.replace(/\/$/, '')}/${base(source)}`)) : [at(dest)]))
      if (name === 'mv') written.push(...sources.map(at))
    } else if (name in FORMATTERS) {
      const writes = FORMATTERS[name]?.(rest) === true && !rest.some(arg => ['--check', '--diff', '--version'].includes(arg))
      if (writes) written.push(...operands.filter(arg => !['format', 'check', 'run'].includes(arg)).map(at))
    } else if (name === 'git') {
      let repo = dir
      let i = 0
      while (i < rest.length && (rest[i] ?? '').startsWith('-')) {
        if (rest[i] === '-C') repo = at(rest[i + 1] ?? '')
        i += rest[i] === '-C' || rest[i] === '-c' ? 2 : 1
      }
      const verb = rest[i] ?? ''
      const after = rest.slice(i + 1)
      const named = after.filter(arg => !arg.startsWith('-'))
      const readsOnly =
        (verb === 'stash' && ['list', 'show'].includes(named[0] ?? '')) ||
        (verb === 'reset' && after.includes('--soft')) ||
        (verb === 'clean' && after.some(arg => arg === '-n' || arg === '--dry-run')) ||
        ((verb === 'checkout' || verb === 'switch') && after.some(arg => /^-[bBc]$/.test(arg)) && named.length <= 1)
      if (GIT_WRITES.has(verb) && !readsOnly) {
        // the files named; a patch holds its own, which the effect check sees
        const dash = after.indexOf('--')
        const files = verb === 'apply' || verb === 'am' ? [] : dash === -1 ? named.filter(arg => SOURCE_FILE.test(arg)) : after.slice(dash + 1)
        written.push(...files.map(file => pathOf(file, repo, vars)))
      }
    } else if (INTERPRETER.test(name)) {
      if (rest[0] === '-m') {
        run(rest[1] ?? '', rest.slice(2), heredocs)
        return
      }
      const inline = rest.findIndex(arg => /^-[A-Za-z]{0,3}[ceE]$/.test(arg) || arg === '--eval')
      const script = [...heredocs, inline === -1 ? '' : (rest[inline + 1] ?? '')].join('\n')
      const file = inline === -1 && heredocs.length === 0 ? (operands[0] ?? '') : ''
      if (file !== '') {
        if (!TOOLING_SCRIPT.test(at(file))) written.push(...operands.slice(1).map(at))
      } else written.push(...scriptWrites(script).map(at))
    } else if ((SHELLS.has(name) || name === 'eval') && depth < 3) {
      const flag = rest.findIndex(arg => /^-[A-Za-z]*c[A-Za-z]*$/.test(arg))
      const inner = name === 'eval' ? rest.join(' ') : flag !== -1 ? (rest[flag + 1] ?? '') : heredocs.join('\n')
      written.push(...shellWrites(inner, dir, vars, depth + 1))
    }
  }
  for (const { words, heredocs } of scanShell(command).commands) {
    const args = programOf(words)
    if (args.length === 0) {
      for (const word of words) {
        const assigned = /^([A-Za-z_]\w*)=(.*)$/.exec(word)
        if (assigned !== null) vars.set(assigned[1] ?? '', at(assigned[2] ?? ''))
      }
      continue
    }
    words.forEach((word, i) => {
      if (words[i - 1] === REDIRECT && word !== '/dev/null' && !/^(?:\d+|-)$/.test(word)) written.push(at(word))
    })
    const [program = '', ...rest] = args
    run(program.slice(program.lastIndexOf('/') + 1), rest, heredocs)
  }
  return written
}

// The folders a shell command works in, for the effect check: where it starts, every folder it moves to
// or names with -C, and the folder of every path it names.
export function commandDirs(command: string, start: string): string[] {
  const dirs = new Set([start])
  let dir = start
  const vars = new Map<string, string>()
  for (const { words } of scanShell(command).commands) {
    const args = programOf(words)
    for (const word of words) {
      const assigned = /^([A-Za-z_]\w*)=(\/.*)$/.exec(word)
      if (assigned !== null && args.length === 0) vars.set(assigned[1] ?? '', assigned[2] ?? '')
    }
    const [program = '', ...rest] = args
    const targets = words.filter((_, i) => words[i - 1] === REDIRECT)
    if (program === 'cd') dir = pathOf(rest.find(arg => !arg.startsWith('-')) ?? '~', dir, vars)
    else {
      rest.forEach((arg, i) => {
        if (rest[i - 1] === '-C') dirs.add(pathOf(arg, dir, vars))
      })
      for (const arg of [...rest.filter((_, i) => rest[i - 1] !== '-C'), ...targets]) {
        if (!arg.includes('/') || arg.includes('://') || arg.startsWith('-') || arg.startsWith('/dev/')) continue
        // the path itself, a folder perhaps, and the folder it is in
        const path = pathOf(arg, dir, vars).replace(/\/$/, '')
        if (!path.startsWith('$')) dirs.add(path).add(path.slice(0, path.lastIndexOf('/')) || '/')
      }
    }
    dirs.add(dir)
  }
  return [...dirs].filter(folder => !folder.startsWith('$') && !folder.includes('*')).slice(0, 16)
}

// The folder a command line runs its gh pr create in: where its last cd before it leads.
export function prCreateDir(command: string, start: string): string {
  let dir = start
  const vars = new Map<string, string>()
  for (const { words } of scanShell(command).commands) {
    const args = programOf(words)
    for (const word of args.length === 0 ? words : []) {
      const assigned = /^([A-Za-z_]\w*)=(\/.*)$/.exec(word)
      if (assigned !== null) vars.set(assigned[1] ?? '', assigned[2] ?? '')
    }
    const [program = '', ...rest] = args
    if (program.slice(program.lastIndexOf('/') + 1) === 'gh' && isGhPrCreate(rest)) return dir
    if (program === 'cd') dir = pathOf(rest.find(arg => !arg.startsWith('-')) ?? '~', dir, vars)
  }
  return dir
}

// The folders a command explicitly enters or targets: its cd and -C folders.
export function enteredDirs(command: string, start: string): string[] {
  const dirs = new Set<string>()
  let dir = start
  const vars = new Map<string, string>()
  for (const { words } of scanShell(command).commands) {
    const args = programOf(words)
    for (const word of args.length === 0 ? words : []) {
      const assigned = /^([A-Za-z_]\w*)=(\/.*)$/.exec(word)
      if (assigned !== null) vars.set(assigned[1] ?? '', assigned[2] ?? '')
    }
    const [program = '', ...rest] = args
    if (program === 'cd') {
      dir = pathOf(rest.find(arg => !arg.startsWith('-')) ?? '~', dir, vars)
      dirs.add(dir)
    } else rest.forEach((arg, i) => rest[i - 1] === '-C' && dirs.add(pathOf(arg, dir, vars)))
  }
  return [...dirs].filter(folder => !folder.startsWith('$'))
}

// programs that read only, as a command line runs them (an awk or a find can write, so neither is one)
const READERS = new Set(['cat', 'head', 'tail', 'less', 'grep', 'egrep', 'fgrep', 'rg', 'ag', 'ls', 'wc', 'sort', 'uniq', 'cut', 'tr', 'diff', 'cmp', 'file', 'stat', 'readlink', 'realpath', 'basename', 'dirname', 'echo', 'printf', 'true', 'false', 'test', '[', 'pwd', 'which', 'jq', 'sha1sum', 'sha256sum', 'md5sum', 'du', 'df', 'tree', 'cd'])
const GIT_READS = new Set(['diff', 'log', 'show', 'status', 'rev-parse', 'ls-files', 'grep', 'blame', 'cat-file', 'rev-list', 'describe', 'shortlog', 'reflog', 'fetch', 'remote', 'branch', 'tag', 'merge-base', 'name-rev', 'for-each-ref', 'show-ref', 'ls-tree', 'whatchanged'])
// the options that make a reader write a file or run a command, per reader
const WRITING_OPTIONS: Record<string, RegExp> = {
  sort: /^-[A-Za-z]*o|^--output/,
  tree: /^-o$/,
  less: /^-[A-Za-z]*[oO]/,
  rg: /^--pre/,
  git: /^--output|^-O|^--open-files-in-pager/,
}

// A command line that only reads: every program a reader, sed without -i, git only reading, and no
// file written by the shell. The effect check skips the repositories such a line names.
export function isReadOnlyCommand(command: string): boolean {
  return scanShell(command).commands.every(readsOnly)
}

// a file the shell itself writes for the command
function writesFile(words: readonly string[]): boolean {
  return words.some((word, i) => words[i - 1] === REDIRECT && word !== '/dev/null' && !/^(?:\d+|-)$/.test(word))
}

function readsOnly({ words, heredocs }: ShellCommand): boolean {
  if (writesFile(words)) return false
  const [program = '', ...rest] = programOf(words)
  const name = program.slice(program.lastIndexOf('/') + 1)
  if (name === '' && heredocs.length === 0) return true
  if (rest.some(arg => WRITING_OPTIONS[name]?.test(arg) === true)) return false
  // a sed script with a w, W or e command writes or runs: any of those letters in a script counts; a
  // script file is unknown
  if (name === 'sed') {
    if (rest.some(arg => IN_PLACE.test(arg) || /^-[A-Za-z]*f|^--fi/.test(arg))) return false
    // a script after -e or --expression, as its own word or attached
    const scripts = rest.flatMap((arg, i) =>
      // a long option by any prefix of its name, as getopt takes it; a short cluster ends at its first e
      /^(?:-[A-Za-z]*?e|--e[a-z]*)$/.test(rest[i - 1] ?? '')
        ? [arg]
        : (/^--e[a-z]*=(.*)$|^-[A-Za-z]*?e(.+)$/.exec(arg) ?? []).slice(1).filter((part): part is string => part !== undefined),
    )
    const operands = rest.filter((arg, i) => !arg.startsWith('-') && !/^(?:-l|--line-length)$/.test(rest[i - 1] ?? ''))
    return !(scripts.length > 0 ? scripts : operands.slice(0, 1)).some(arg => /[wWe]/.test(arg))
  }
  // uniq IN OUT writes OUT
  if (name === 'uniq') return rest.filter(arg => !arg.startsWith('-')).length < 2
  if (name === 'git') {
    let i = 0
    while (i < rest.length && (rest[i] ?? '').startsWith('-')) i += rest[i] === '-C' || rest[i] === '-c' ? 2 : 1
    return GIT_READS.has(rest[i] ?? '')
  }
  return READERS.has(name)
}

// a repository whose code the gates watch: not the tooling's
export function isCodeRepo(top: string): boolean {
  return isWorktreeCode(`${top}/`) || !TOOLING_PATH.test(`${top}/`)
}

// The code files a repository changed since its base (`git diff --no-renames --ignore-submodules=all
// --name-status -z <base>`, two fields an entry; untracked from `git ls-files -z --others`), each with
// whether it still exists; no doc, tooling file or nested repository.
export function changedCodeFiles(top: string, nameStatus: string, untracked: string): { path: string; exists: boolean }[] {
  const fields = nameStatus.split('\0')
  const entries: { path: string; exists: boolean }[] = []
  for (let i = 0; i + 1 < fields.length; i += 2) {
    entries.push({ path: fields[i + 1] ?? '', exists: (fields[i] ?? '') !== 'D' })
  }
  for (const path of untracked.split('\0')) if (path !== '') entries.push({ path, exists: true })
  return entries
    .filter(entry => entry.path !== '' && !entry.path.endsWith('/') && isCodeEdit(`${top}/${entry.path}`) && !isDocPath(`${top}/${entry.path}`))
    .sort((a, b) => a.path.localeCompare(b.path))
}

// Whether the commits a HEAD took that no remote has carry code: a merge among them (`git rev-list
// --merges <to> --not <from> --remotes`, one sha a line), or a code file a commit of them changes (`git log
// --no-merges --format= --name-only -z` over the same range); docs and tooling files are no code.
export function localCommitsCarryCode(top: string, merges: string, names: string): boolean {
  if (merges.trim() !== '') return true
  return names
    .split('\0')
    .map(name => name.trim())
    .some(name => name !== '' && isCodeEdit(`${top}/${name}`) && !isDocPath(`${top}/${name}`))
}

// a repository's code state: each changed code file with the hash of what it holds now
export function codeState(files: readonly { path: string; exists: boolean }[], hashes: readonly string[]): string {
  let next = 0
  return files.map(file => `${file.path}:${file.exists ? (hashes[next++] ?? '') : 'gone'}`).join('\n')
}

// the pull request a gh pr create printed, '' when none
export function prUrlIn(output: string): string {
  return PR_URL.exec(output)?.[0] ?? ''
}

export function taskKeyIn(text: string): string {
  return TASK_KEY.exec(text)?.[0] ?? ''
}

// every task key in the text, once each, in order: the block a pipeline started with several takes on
export function taskKeysIn(text: string): string[] {
  return [...new Set(text.match(new RegExp(TASK_KEY.source, 'g')) ?? [])]
}

export function tasksOf(run: Run): BlockTask[] {
  return run.tasks ?? []
}

// a block saved before keys were bound to the ticket prefix can hold a word that is no key (JAN-2026)
export function withoutStrayTasks(run: Run): Run {
  const tasks = tasksOf(run).filter(task => taskKeyIn(task.key) === task.key)
  return tasks.length === tasksOf(run).length ? run : { ...run, tasks }
}

export function hasTask(run: Run, key: string): boolean {
  return tasksOf(run).some(task => task.key === key)
}

// The record URL in a task item, kept only when it opens a record in the production web client
// (`webUrl`, then `#` or `?`): a link the person clicks never leads anywhere else.
export function taskUrlIn(item: string, webUrl: string): string {
  const url = /https:\/\/\S+/.exec(item)?.[0] ?? ''
  const base = webUrl.replace(/\/+$/, '')
  return base !== '' && (url.startsWith(`${base}#`) || url.startsWith(`${base}?`)) ? url.slice(0, 500) : ''
}

// Tasks given as "PROJ-1234", "PROJ-1234 short title", either with the task's record URL, join the block
// as pending; one already in it keeps its state and takes a new title or URL when one is given.
export function addTasks(run: Run, items: readonly string[], now: number, webUrl = ''): Run {
  let tasks = tasksOf(run)
  for (const item of items) {
    const key = taskKeyIn(item.toUpperCase())
    if (key === '') continue
    const url = taskUrlIn(item, webUrl)
    const text = item.replace(/https?:\/\/\S+/g, ' ')
    const title = text.slice(text.toUpperCase().indexOf(key) + key.length).replace(/^[\s:·,-]+/, '').trim().slice(0, 80)
    const known = tasks.find(task => task.key === key)
    if (known === undefined) tasks = [...tasks, { key, title, state: 'pending', at: now, url }]
    else if ((title !== '' && title !== known.title) || (url !== '' && url !== known.url)) {
      tasks = tasks.map(task => (task.key === key ? { ...task, title: title || task.title, url: url || task.url } : task))
    }
  }
  return tasks === tasksOf(run) ? run : { ...run, tasks }
}

// moves the named tasks to `state`; a key not in the block joins it in that state
export function moveTasks(run: Run, keys: readonly string[], state: TaskState, now: number): Run {
  const withAll = addTasks(run, keys, now)
  const wanted = new Set(keys.map(key => taskKeyIn(key.toUpperCase())).filter(key => key !== ''))
  const tasks = tasksOf(withAll).map(task => (wanted.has(task.key) && task.state !== state ? { ...task, state, at: now } : task))
  return { ...withAll, tasks }
}

export function taskCounts(run: Run): Record<TaskState, number> & { total: number } {
  const tasks = tasksOf(run)
  const count = (state: TaskState) => tasks.filter(task => task.state === state).length
  return { pending: count('pending'), active: count('active'), done: count('done'), total: tasks.length }
}

// "2/11 done · 4 in work · 5 pending", or '' for a run of one task
export function blockLine(run: Run): string {
  const counts = taskCounts(run)
  return counts.total > 1 ? `${counts.done}/${counts.total} done · ${counts.active} in work · ${counts.pending} pending` : ''
}

// Every `N failed, M error(s) of K tests` line of an Odoo run: green when all are clean and K adds up
// to more than zero (a bare --test-tags name runs 0 tests and only looks green).
export function testSummary(output: string): { isGreen: boolean; text: string } | null {
  const lines = [...output.matchAll(TEST_SUMMARY)]
  if (lines.length === 0) return null
  const failed = lines.reduce((sum, m) => sum + Number(m[1]), 0)
  const errors = lines.reduce((sum, m) => sum + Number(m[2]), 0)
  const tests = lines.reduce((sum, m) => sum + Number(m[3]), 0)
  return { isGreen: failed === 0 && errors === 0 && tests > 0, text: `${failed} failed, ${errors} error(s) of ${tests} tests` }
}

export function isOpen(gate: Gate | null): boolean {
  return gate?.isOpen === true
}

export function closedForDev(run: Run): GateName[] {
  return (['status', 'grill'] as const).filter(name => !isOpen(run[name]))
}

// a pass holds until the next code change, or a judge that blocks after it
export function qcHolds(run: Run): boolean {
  const isVoidedByJudge = (run.lastJudge ?? 0) > run.qcSeq && run.isJudgeClean !== true
  return isOpen(run.qc) && run.qcSeq > run.lastChange && !isVoidedByJudge
}

// what a QC pass rests on, since the last code change: the judge's verdict is the last judge's
export function qcEvidence(run: Run): { review: boolean; tests: boolean; judge: boolean } {
  return {
    review: run.lastReview > run.lastChange,
    tests: run.lastGreen > run.lastChange,
    judge: Math.min(run.lastJudge ?? 0, run.lastJudgeSpawn ?? run.lastJudge ?? 0) > run.lastChange && run.isJudgeClean === true,
  }
}

export function bump(run: Run): [Run, number] {
  const seq = run.seq + 1
  return [{ ...run, seq }, seq]
}

export function withBlock(run: Run, what: string, at: number): Run {
  return { ...run, blocked: [{ what, at }, ...run.blocked].slice(0, 5) }
}

export function devRefusal(run: Run, what: string, asked = ''): string {
  const names = closedForDev(run).map(name => GATE_LABELS[name])
  const closed = `${names.join(' and ')} ${names.length > 1 ? 'gates are' : 'gate is'}`
  const how = [
    !isOpen(run.status)
      ? isOpen(run.grill)
        ? 'the user agreed to start the task, so send the Teams status now (my-status send, no draft and no question to them), then call again'
        : 'the status opens on a successful Teams send (my-status send), which follows the grill press with no question of its own'
      : '',
    !isOpen(run.grill)
      ? 'the grill gate opens only when the user presses confirm or mechanical, in the pipeline pane or in the dialog the mod opens when a step waits on it'
      : '',
  ].filter(part => part !== '')
  const refusal = `pipeline-gates: ${what} is refused, the ${closed} closed: ${how.join('; ')}. A user who decides to go on anyway types /pipeline-gate open <gate> <reason>.`
  return asked === '' ? refusal : `${refusal} ${asked}`
}

// The dialog asks while the grill gate is shut, the Teams status sent or not (it follows the press), and
// once per message of the person's: after a "not yet" or a dialog nobody answered, a retry is refused
// without asking again.
export function mayAskGrill(run: Run): boolean {
  return !isOpen(run.grill) && run.isAskMuted !== true
}

export function grillQuestion(run: Run, what: string): string {
  const question = `${run.task || 'pipeline'}: ${what} waits on you. ${ASK_START}`
  return isOpen(run.status) ? question : `${question} ${ASK_STATUS}`
}

// An AskUserQuestion that resolved itself while the person was away (afkTimeoutMs) carries no press of
// theirs: when it is the grill dialog, its answers are dropped.
export function isAwayGrillAnswer(questions: readonly { header?: string; question: string }[], result: unknown): boolean {
  const isGrill = questions.some(asked => asked.header === ASK_HEADER && asked.question.includes(ASK_START))
  return isGrill && (result as { afkTimeoutMs?: unknown } | null)?.afkTimeoutMs !== undefined
}

// what the refusal tells the model after a dialog that did not open the gate
export function askedNote(answer: string): string {
  if (answer === ASK_NOT_YET) return 'The user answered Not yet in the grill dialog: stop and wait for them.'
  if (answer === '') {
    return 'Nobody answered the grill dialog (dismissed, or it closed while the user was away): tell the user the pipeline waits on their confirm, and stop.'
  }
  return `Instead of choosing, the user wrote: "${answer.slice(0, 500)}". That does not open the gate: answer them, then call again.`
}

const LACKS_REVIEW = 'a review agent that finished after the last code change'
const LACKS_TESTS = 'a green Odoo test run (more than 0 tests) after the last code change'

// The judge goes last in the QC gate: what a judge spawned now would run ahead of. In a run that changed
// code those are a review and a green test run since the last change, and the review and verify agents
// still at work (`atWork`, their types). '' when nothing is left, or a pass stands (the person's too).
export function judgeWaitsFor(run: Run, atWork: readonly string[]): string {
  if (run.lastChange === 0 || qcHolds(run)) return ''
  const evidence = qcEvidence(run)
  return [
    !evidence.review ? LACKS_REVIEW : '',
    !evidence.tests ? LACKS_TESTS : '',
    ...atWork.filter(type => type === 'review' || type === 'verify').map(type => `the ${type} agent still at work`),
  ]
    .filter(part => part !== '')
    .join(', ')
}

export function judgeOrderRefusal(waitsFor: string): string {
  return `pipeline-gates: spawning the judge is refused: it goes last in the QC gate, after ${waitsFor}. What they find sends the code back, and the judge's whole run with it.`
}

// what a QC pass still lacks since the last code change
export function qcMissing(run: Run): string[] {
  const evidence = qcEvidence(run)
  const lastJudge = run.judgeLine !== undefined && (run.lastJudge ?? 0) > run.lastChange ? ` (the last one closed: ${run.judgeLine})` : ''
  return [
    !evidence.review ? LACKS_REVIEW : '',
    !evidence.tests ? LACKS_TESTS : '',
    !evidence.judge ? `a judge agent that finished after the last code change, its closing line "JUDGE: … blocking: none"${lastJudge}` : '',
  ].filter(part => part !== '')
}

export function prRefusal(run: Run): string {
  const missing = [...qcMissing(run), 'a pass recorded with mcp__pipeline-gates__qc_verdict']
  return `pipeline-gates: gh pr create is refused until the QC gate passes; missing: ${missing.join(', ')}.`
}

// Phase 7 ends the run, so it waits for the run's own QC pass. A run that closes without one (aborted,
// or a mother of the earlier scheme that never developed) waits for the person, never for evidence
// staged to get past this.
export function closureRefusal(run: Run): string {
  return `pipeline-gates: Phase 7 is refused until the QC gate passes in this run (${qcMissing(run).join(', ') || 'no pass recorded'}). A run that closes without a pass of its own (aborted, or one that never developed) waits for the person (/pipeline-gate open qc <reason>, or /pipeline-gate end) and never stages a review or a test run to get past this.`
}

// The QC verdict the pipeline records: a pass is taken only on its evidence.
export function recordVerdict(run: Run, verdict: string, summary: string, now: number): Run | string {
  if (verdict === 'blocking') {
    const [next, seq] = bump(run)
    return { ...next, qc: { isOpen: false, how: `blocking: ${summary}`, at: now }, qcSeq: seq }
  }
  if (verdict !== 'pass') return 'pipeline-gates: verdict must be pass or blocking.'
  const missing = qcMissing(run)
  if (missing.length > 0) return `pipeline-gates: the pass is refused; missing: ${missing.join(', ')}.`
  const [next, seq] = bump(run)
  return { ...next, qc: { isOpen: true, how: `pass: ${summary}`, at: now }, qcSeq: seq }
}

// A fix round: dev work handed out in Phases 2-3 after a review or a judge finished since the last
// round began: one count for both, and no limit on it. Several dev agents spawned for one round count once.
export function isNewRound(run: Run): boolean {
  return run.phase >= 2 && run.phase <= 3 && Math.max(run.lastReview, run.lastJudge ?? 0) > (run.roundSeq ?? 0)
}

export function startRound(run: Run): Run {
  const [next, seq] = bump(run)
  return { ...next, fixRounds: (run.fixRounds ?? 0) + 1, roundSeq: seq }
}

export function roundsLine(run: Run): string {
  return `fix rounds: ${run.fixRounds ?? 0}`
}

// A finished agent re-reads its whole context on every call, and writes it to the cache again after a pause.
export const RESUME_REFUSAL =
  'pipeline-gates: a fix round goes to a fresh dev agent, not into one that already worked: spawn dev with a brief (the verified findings with their decisive lines, and `git diff --cached --stat <REVIEWED_TREE>` for what earlier rounds changed).'

// SendMessage's `to`: a name or an agent id, with a " [ref]" a listing may have shown
export function addressOf(to: unknown): string {
  return typeof to === 'string' ? to.replace(/\s*\[[^\]]*\]\s*$/, '').trim() : ''
}

// A pipeline split over sessions: the mother grills and hands off, a child carries the run from
// development to its PR and Phase 7. The child loads the skill as `child <TASK-KEYS>`. Every session's
// run sits in the mod's store under run:<session id>, which is how one session reads another's.
const CHILD_ARGS = /^\s*child\b/i

export function isChildArgs(args: string): boolean {
  return CHILD_ARGS.test(args)
}

// how a run names another session's run to the person: its task and the start of its session id
function runName(run: Run, sessionId: string): string {
  return `the ${run.task || 'pipeline'} run of session ${sessionId.slice(0, 8)}`
}

function isOfTask(run: Run, key: string): boolean {
  return run.task === key || hasTask(run, key)
}

// A gate opened in that run itself: by the person's press or their /pipeline-gate open, the Teams
// send, or a project with no status flow. A gate a run took from another one is never passed on.
function isOpenedThere(gate: Gate | null): boolean {
  return isOpen(gate) && gate?.from === undefined
}

// The run a child takes its gates from: in progress or ended at the hand-off, working on `task` (its
// task or one of its block), with the Teams status and the grill both opened there. A run that ended
// any other way (Phase 7, the person's end) lends nothing.
export function isMotherRunFor(other: Run, task: string): boolean {
  const isLending = isActive(other) || other.handedOffAt !== undefined
  return isLending && task !== '' && isOfTask(other, task) && isOpenedThere(other.status) && isOpenedThere(other.grill)
}

// A child's run takes the status and grill gates the person opened in the mother, each naming the run
// it came from; a gate the child opened itself stays as it is. The QC gate is never taken.
export function takeGates(run: Run, mother: Run, motherId: string, now: number): Run {
  const source = runName(mother, motherId)
  const taken = (own: Gate | null, given: Gate | null): Gate | null =>
    isOpen(own) || given === null ? own : { isOpen: true, how: `${given.how}, taken from ${source}`, at: now, from: motherId }
  const developedTasks = [...new Set([run.task, ...tasksOf(run).map(task => task.key)].filter(key => key !== ''))]
  return { ...run, status: taken(run.status, mother.status), grill: taken(run.grill, mother.grill), mother: motherId, developedTasks }
}

// A mother's run ended at the hand-off: its children take its gates, and its own session develops
// nothing more (no dev agent, no code edit, no gh pr create) until the person releases it with
// /pipeline-gate end. A run that ends any other way gates nothing.
export function isHandedOff(run: Run | null): run is Run {
  return run !== null && run.isDone && run.handedOffAt !== undefined
}

export function handedOffRefusal(what: string): string {
  return `pipeline-gates: ${what} is refused: this session handed its pipeline run to its child sessions, which develop and open the PR; it only answers their questions. The person releases it with /pipeline-gate end.`
}

// What may end at the hand-off: a run that neither took its gates from another (a child) nor has
// developed (a code change, or a phase past 2). Either carries on to its own PR and Phase 7, and ending
// it here would leave its PR ungated.
export function handOffBar(run: Run): string {
  if (run.mother !== undefined) {
    return 'pipeline-gates: the hand-off is refused: this run took its gates from another session, so it is a child, and a child carries its run on to its PR and Phase 7.'
  }
  if (run.phase > 2 || hasDeveloped(run)) {
    return 'pipeline-gates: the hand-off is refused: this run has developed (a dev agent, a code change, a phase past 2, or this session developed in an earlier run), so it carries on to its own PR and Phase 7.'
  }
  return ''
}

// The mother ends its run at the hand-off, once its children are started: they take the status and
// grill gates from the run ended here, which it may hand off only with both open.
export function handOff(run: Run, now: number): Run | string {
  const bar = handOffBar(run)
  if (bar !== '') return bar
  if (closedForDev(run).length > 0) return devRefusal(run, 'the hand-off')
  return { ...run, handedOffAt: now, isDone: true }
}

export function enterPhase(run: Run, phase: number, task: string, now: number): Run | string {
  if (!Number.isInteger(phase) || phase < 0 || phase >= PHASES.length) return `phase must be 0 to ${PHASES.length - 1}`
  if (phase >= 2 && closedForDev(run).length > 0) return devRefusal(run, `Phase ${phase}`)
  if (phase === 6 && !qcHolds(run)) return prRefusal(run)
  if (phase === 7 && !qcHolds(run)) return closureRefusal(run)
  // development entered anew after a QC pass (the next task of a block) counts its rounds afresh; back
  // from a blocking gate, through whatever phases, it does not
  const isNewCycle = phase === 2 && qcHolds(run) && run.qcSeq > (run.roundSeq ?? 0)
  return {
    ...run,
    ...(isNewCycle ? { fixRounds: 0, roundSeq: run.seq } : {}),
    task: task !== '' ? task : run.task,
    phase,
    phaseAt: run.phaseAt.map((at, i) => (i === phase && at === 0 ? now : at)),
    isDone: phase === PHASES.length - 1,
    ...(phase === 3 ? { developedTasks: withDevelopedTask({ ...run, task: task !== '' ? task : run.task }).developedTasks } : {}),
  }
}

export function openGate(run: Run, name: GateName, how: string, now: number): Run {
  const gate: Gate = { isOpen: true, how, at: now }
  if (name !== 'qc') return { ...run, [name]: gate }
  const [next, seq] = bump(run)
  return { ...next, qc: gate, qcSeq: seq }
}

// Acceptance is judged apart from the session that develops: a `judge` agent runs the task's test
// cases and its hidden holdout scenarios, which a `scenario-writer` agent wrote at the end of task
// reading. The scenarios live in their own models of the production Odoo (project.holdout.*), which
// every copy of the database drops; only those two agents reach them, and only the judge records a
// test case's result. A third agent, `holdout-labeler`, later says of each failed scenario whether it
// caught a defect: it reads the store and writes that label alone.
export const JUDGE = 'judge'
export const SCENARIO_WRITER = 'scenario-writer'
export const LABELER = 'holdout-labeler'
const HOLDOUT_AGENTS = new Set([JUDGE, SCENARIO_WRITER, LABELER])
// the store's models (and their tables), and the task's fields that list them
const HOLDOUT = /project[._]holdout|holdout_(?:scenario|result)_ids/i
const HOLDOUT_REFUSALS_KEPT = 20

// The model an Odoo MCP call (the connector or a local server) works on: an MCP tool whose input
// names one. The mod's own tools are none.
export function connectorModel(tool: string, input: Record<string, unknown>): string | null {
  if (!tool.startsWith('mcp__') || tool.startsWith('mcp__pipeline-gates__')) return null
  return typeof input.model === 'string' ? input.model : null
}

// an Odoo call that names the holdout store anywhere in its input: the model, a domain, an
// execute's arguments, a field of the task
export function namesHoldout(tool: string, input: Record<string, unknown>): boolean {
  return connectorModel(tool, input) !== null && HOLDOUT.test(JSON.stringify(input))
}

export function mayReachHoldout(agentType: string): boolean {
  return HOLDOUT_AGENTS.has(agentType)
}

export function holdoutRefusal(tool: string): string {
  return `pipeline-gates: ${tool} is refused: it names the holdout scenario store (project.holdout.*), which only the judge, scenario-writer and holdout-labeler agents reach. The scenarios are hidden from every other session and agent on purpose: do not look for them, the judge tells you any that fails. This attempt is recorded on the run.`
}

export function withHoldoutRefusal(run: Run, what: string, at: number): Run {
  return {
    ...run,
    holdoutRefusals: [{ what, at }, ...(run.holdoutRefusals ?? [])].slice(0, HOLDOUT_REFUSALS_KEPT),
    holdoutRefusalCount: (run.holdoutRefusalCount ?? 0) + 1,
  }
}

// Who changes a test case (project.task.testcase) over the connector. People in the Odoo UI are not
// gated. A case's result is the judge's alone; after task reading the session that develops adds
// cases and changes none (a changed requirement gets a replacement case, the judge disputes the old
// one); test_reference is information on a case, no verdict.
export const TESTCASE_MODEL = 'project.task.testcase'
const TASK_MODEL = 'project.task'
const JUDGE_FIELDS = new Set(['state', 'verified_by_id', 'verified_on', 'verification_kind', 'comments', 'is_from_holdout'])
const INFO_FIELDS = new Set(['test_reference'])
const READ_VERBS = new Set([
  'search_read',
  'read',
  'search',
  'search_count',
  'read_group',
  'get_model_fields',
  'fields_get',
  'name_search',
  'name_get',
  'default_get',
  'get_metadata',
  'check_access_rights',
  'check_access_rule',
  'exists',
  'onchange',
  'web_read',
  'web_search_read',
  'web_read_group',
  'read_progress_bar',
  'get_views',
  'load_views',
  'fields_view_get',
])

export type CaseOp = { kind: 'create' | 'write' | 'unlink' | 'other'; values: Record<string, unknown>; method: string }
export type CaseRole = 'judge' | 'writer' | 'reading' | 'developing' | 'handedOff' | 'free'

// the connector takes values and arguments as JSON text; a local server may take them as objects.
// Text that is no JSON stands for values nobody can read, which only a person may send (fails closed).
const UNREADABLE = '(values that are no JSON)'

function parsed(value: unknown): unknown {
  if (typeof value !== 'string') return value
  try {
    return JSON.parse(value) as unknown
  } catch {
    return { [UNREADABLE]: true }
  }
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : null
}

function recordsOf(value: unknown): Record<string, unknown>[] {
  const found = parsed(value)
  if (Array.isArray(found)) return found.map(asRecord).filter((record): record is Record<string, unknown> => record !== null)
  const record = asRecord(found)
  return record === null ? [] : [record]
}

type ModelOps = { kind: CaseOp['kind']; values: Record<string, unknown>[]; method: string }

// what a call of one model changes: create (copy and name_create too), write, unlink, an execute of
// one of those, or another method (action_set_passed, ...), which may record a result; a read, none
function modelOps(verb: string, input: Record<string, unknown>): ModelOps | null {
  if (verb === 'create') return { kind: 'create', values: recordsOf(input.values), method: verb }
  if (verb === 'write') {
    const updates = recordsOf(input.updates).map(update => (update[UNREADABLE] === true ? update : asRecord(parsed(update.values)) ?? {}))
    return { kind: 'write', values: [...recordsOf(input.values), ...updates], method: verb }
  }
  if (verb === 'unlink' || verb === 'delete') return { kind: 'unlink', values: [], method: verb }
  if (verb !== 'execute') return READ_VERBS.has(verb) ? null : { kind: 'other', values: [], method: verb }
  const method = typeof input.method === 'string' ? input.method : ''
  const args = parsed(input.args)
  const list = Array.isArray(args) ? args : []
  const kwargs = asRecord(parsed(input.kwargs)) ?? {}
  if (asRecord(args)?.[UNREADABLE] === true || kwargs[UNREADABLE] === true) {
    return READ_VERBS.has(method) ? null : { kind: 'write', values: [{ [UNREADABLE]: true }], method }
  }
  if (method === 'create') return { kind: 'create', values: recordsOf(list[0] ?? kwargs.vals_list ?? kwargs.vals), method }
  if (method === 'copy') return { kind: 'create', values: recordsOf(list[1] ?? kwargs.default ?? {}), method }
  if (method === 'name_create') return { kind: 'create', values: [{ name: list[0] ?? kwargs.name ?? '' }], method }
  if (method === 'write') return { kind: 'write', values: recordsOf(list[1] ?? kwargs.vals), method }
  if (method === 'unlink') return { kind: 'unlink', values: [], method }
  return READ_VERBS.has(method) ? null : { kind: 'other', values: [], method }
}

// a task's testcase_ids commands: (0, _, vals) creates, (1, id, vals) writes, (2|3, id) removes,
// (4|5|6, ...) moves cases between tasks
function commandOps(values: Record<string, unknown>): CaseOp[] {
  if (values[UNREADABLE] === true) return [{ kind: 'write', values, method: 'write' }]
  const commands = parsed(values.testcase_ids)
  if (!Array.isArray(commands)) return asRecord(commands)?.[UNREADABLE] === true ? [{ kind: 'write', values: { [UNREADABLE]: true }, method: 'write' }] : []
  return commands.map((command): CaseOp => {
    const [code, , vals] = Array.isArray(command) ? (command as unknown[]) : []
    if (code === 0) return { kind: 'create', values: asRecord(vals) ?? {}, method: 'create' }
    if (code === 1) return { kind: 'write', values: asRecord(vals) ?? {}, method: 'write' }
    if (code === 2 || code === 3) return { kind: 'unlink', values: {}, method: 'unlink' }
    return { kind: 'write', values: { task_id: true }, method: 'write' }
  })
}

// The test case changes an Odoo call makes: on project.task.testcase itself, or through a task's
// testcase_ids. A read makes none.
export function caseOps(tool: string, input: Record<string, unknown>): CaseOp[] {
  const model = connectorModel(tool, input)
  if (model !== TESTCASE_MODEL && model !== TASK_MODEL) return []
  const ops = modelOps(tool.slice(tool.lastIndexOf('__') + 2), input)
  if (ops === null) return []
  if (model === TASK_MODEL) return ops.kind === 'create' || ops.kind === 'write' ? ops.values.flatMap(commandOps) : []
  const values = ops.values.length === 0 ? [{}] : ops.values
  return values.map(each => ({ kind: ops.kind, values: each, method: ops.method }))
}

// A run has developed once a dev agent was spawned, a code change was made, the QC gate was entered,
// or it took its gates from a mother (a child develops from its start). It stays so, whatever phase
// it calls next: the grill press enters Phase 2 in the middle of task reading, and a step back to
// Phase 1 gives nothing back.
// a session that developed keeps developing: its next run (another task) starts so, and its task
// reading goes to a new session (one run per session)
export function carriesDevelopment(previous: Run | null): boolean {
  return previous !== null && hasDeveloped(previous)
}

export function hasDeveloped(run: Run): boolean {
  return run.developed === true || run.lastChange > 0 || run.mother !== undefined || run.phaseAt.slice(3).some(at => at > 0)
}

// Who is calling, for the test case rules: the two holdout agents by their type, else the session's
// run: task reading (until it develops), development, handed off, or no run at all.
export function caseRole(agentType: string, run: Run | null): CaseRole {
  if (agentType === JUDGE) return 'judge'
  if (agentType === SCENARIO_WRITER) return 'writer'
  if (isHandedOff(run)) return 'handedOff'
  if (isActive(run)) return hasDeveloped(run) ? 'developing' : 'reading'
  return 'free'
}

// the judge's fields a change sets; a new case may come Not run, and empty
function verdictFields(op: CaseOp): string[] {
  return Object.entries(op.values)
    .filter(([name, value]) => name === UNREADABLE || (JUDGE_FIELDS.has(name) && !(op.kind === 'create' && (value === 'not_run' || !value))))
    .map(([name]) => name)
}

function opRefusal(role: CaseRole, op: CaseOp): string {
  const names = Object.keys(op.values)
  const verdict = verdictFields(op)
  const onlyJudge = verdict.includes(UNREADABLE)
    ? 'its values are no JSON the gate can read, so it cannot tell whether they record a result: only the judge records one.'
    : `only the judge records a test case's result (${verdict.join(', ') || 'state'}); no other agent or session writes one (people in the Odoo UI are not gated).`
  if (role === 'writer') return 'the scenario-writer writes holdout scenarios only, never a test case.'
  if (role === 'handedOff') return 'this session handed its run off: its child creates cases, and the judge records their results.'
  if (role === 'judge') {
    if (op.kind === 'create') return op.values.is_from_holdout === true ? '' : 'the judge creates only the "from holdout" copy of a failed scenario (is_from_holdout true).'
    if (op.kind === 'write') {
      const others = names.filter(name => !JUDGE_FIELDS.has(name))
      return others.length === 0 ? '' : `the judge writes a case's result, verification and comments only, never ${others.join(', ')}.`
    }
    return op.kind === 'unlink'
      ? 'the judge deletes no case.'
      : 'the judge records a result with a write of state, verification_kind and comments, and calls no other method on a case.'
  }
  if (verdict.includes(UNREADABLE)) return onlyJudge
  if (op.kind === 'other' && (role === 'developing' || op.method.startsWith('action_set_'))) return onlyJudge
  if (role === 'developing') {
    if (op.kind === 'create') return verdict.length === 0 ? '' : onlyJudge
    if (op.kind === 'write') {
      return names.every(name => INFO_FIELDS.has(name))
        ? ''
        : 'after task reading the session that develops changes no existing case: it creates a new one (a changed requirement gets a replacement case, which the judge sets against the old one), and may set test_reference.'
    }
    return 'after task reading no case is deleted: the judge disputes one that no longer applies, or a person sets it in the Odoo UI.'
  }
  return verdict.length === 0 ? '' : onlyJudge
}

export function caseRefusal(role: CaseRole, ops: readonly CaseOp[]): string {
  for (const op of ops) {
    const why = opRefusal(role, op)
    if (why !== '') return `pipeline-gates: this test case ${op.kind === 'other' ? 'call' : op.kind} is refused: ${why}`
  }
  return ''
}

// The judge files the ticket of a fault that is not the task's: its writes on a task are a new ticket at
// High priority or above, an open one raised to that, and a note that says why.
const HIGH_LEVELS = new Set(['3', '4'])

export function judgeTaskRefusal(tool: string, input: Record<string, unknown>): string {
  if (connectorModel(tool, input) !== TASK_MODEL) return ''
  const ops = modelOps(tool.slice(tool.lastIndexOf('__') + 2), input)
  if (ops === null || (ops.kind === 'other' && ops.method === 'message_post')) return ''
  const values = ops.values.length === 0 ? [{}] : ops.values
  const isHigh = values.every(each => HIGH_LEVELS.has(String((each as Record<string, unknown>).priority_level)))
  if (ops.kind === 'create' && ops.method === 'create' && isHigh) return ''
  if (ops.kind === 'write' && isHigh && values.every(each => Object.keys(each).length === 1)) return ''
  return 'pipeline-gates: this task change is refused: on a task the judge only files the ticket of a fault that is not the task\'s (a create with priority_level "3"), raises an open one (a write of priority_level "3" alone), and says why in a note (message_post).'
}

// The judge's prompt is a fixed template: the env, its URL, the tasks and the modules the change
// touches, nothing of the session that developed (no diff, no conversation, no hint).
export const JUDGE_PROMPT_HEAD = 'Judge the acceptance of a pipeline run.'
export const JUDGE_PROMPT_TEMPLATE = `${JUDGE_PROMPT_HEAD}\nslug: <slug>\nurl: <the env's URL, ending in /web>\ntasks: <task keys>\nmodules: <module names, or none>`
const SLUG = /^[a-z0-9][a-z0-9-]{0,99}$/
const ENV_URL = /^https?:\/\/[A-Za-z0-9._-]+(?::\d{2,5})?\/web\/?$/
const MODULE_NAME = /^[a-z][a-z0-9_]{0,99}$/

// '' for a prompt that is the template, else what is wrong with it
export function judgePromptProblem(prompt: string, run: Run | null): string {
  const lines = prompt.trim().split(/\r?\n/).map(line => line.trim())
  if (lines.length !== 5 || lines[0] !== JUDGE_PROMPT_HEAD) return 'it is not the five lines of the template'
  const value = (at: number, name: string): string | null => {
    const line = lines[at] ?? ''
    return line.startsWith(`${name}:`) ? line.slice(name.length + 1).trim() : null
  }
  const slug = value(1, 'slug')
  if (slug === null || !SLUG.test(slug)) return 'line 2 is not "slug: <slug>" (lowercase letters, digits and -)'
  const url = value(2, 'url')
  if (url === null || !ENV_URL.test(url)) return `line 3 is not "url: <the env's URL>" (http(s)://host[:port]/web)`
  const keys = (value(3, 'tasks') ?? '').split(/[\s,]+/).filter(key => key !== '')
  if (value(3, 'tasks') === null || keys.length === 0 || keys.some(key => taskKeyIn(key) !== key)) return 'line 4 is not "tasks: <task keys>"'
  if (isActive(run) && run.task !== '') {
    const ofRun = new Set([run.task, ...tasksOf(run).map(task => task.key)])
    const others = keys.filter(key => !ofRun.has(key))
    if (others.length > 0) return `line 4 names ${others.join(', ')}, not a task of this run`
  }
  const modules = (value(4, 'modules') ?? '').split(/[\s,]+/).filter(name => name !== '')
  const isNone = modules.length === 1 && modules[0] === 'none'
  if (value(4, 'modules') === null || modules.length === 0 || (!isNone && modules.some(name => !MODULE_NAME.test(name)))) {
    return 'line 5 is not "modules: <module names>" (or "modules: none")'
  }
  return ''
}

// the env and the modules a prompt that is the template names
export function judgePromptFields(prompt: string): { slug: string; url: string; modules: string[] } {
  const lines = prompt.trim().split(/\r?\n/).map(line => line.trim())
  const value = (at: number, name: string) => (lines[at] ?? '').slice(name.length + 1).trim()
  const modules = value(4, 'modules').split(/[\s,]+/).filter(name => name !== '' && name !== 'none')
  return { slug: value(1, 'slug'), url: value(2, 'url'), modules }
}

export function judgePromptRefusal(problem: string): string {
  return `pipeline-gates: spawning the judge is refused: its prompt must be the template and nothing else (${problem}). The judge reads the cases, the decisions and the scenarios itself; nothing of the development goes to it:\n${JUDGE_PROMPT_TEMPLATE}`
}

// The judge is a black box: no file edit, no read of the source or of the developer's test output,
// no git or gh (no diff, log or pull request). Under .worktrees/ it reads only an env's own files
// (.worktrees/_env/<slug>/: odoo.log, odoo.conf, port, db and the browser's folder); the env's data/
// holds the addons farm, links into the worktree, and its other logs are the developer's test runs.
// A bare .worktrees, a glob, a step up (..) and a recursive scan (it would descend into .worktrees
// from any folder above it) count as source.
const FS_READ_TOOLS = new Set(['Read', 'Grep', 'Glob', 'LS'])
const WORKTREES_PATH = /\.worktrees((?:\/[^\s'"`;|&<>(),]*)?)/g
// a glob that spells the folder (.w*, .wor?trees)
const WORKTREES_GLOB = /\/\.w[^/\s]*[*?[][^/\s]*(?:\/|$)/
const ENV_FILES = new Set(['odoo.log', 'odoo.conf', 'port', 'db', 'browser'])
// in browser/: the developer's demo scenario, its data and its takes
const DEMO_FILE = /_demo\.|\.(?:js|json|webm|mp4)$/
const SCANNERS = new Set(['find', 'fd', 'fdfind', 'bfs', 'tree', 'ag', 'ack', 'locate', 'du', 'rgrep'])
const GREPS = new Set(['grep', 'egrep', 'fgrep', 'zgrep', 'ugrep', 'ug'])
// programs that run the program after them
const RUNNERS = new Set(['xargs', 'busybox', 'parallel'])

function namesSource(text: string): boolean {
  if (/(?:^|\/)\.\.(?:\/|$)/.test(text) || WORKTREES_GLOB.test(text)) return true
  for (const [, tail = ''] of text.matchAll(WORKTREES_PATH)) {
    const parts = tail.split('/').slice(1)
    const [top = '', slug = '', below = ''] = parts
    // ${VAR} is a variable, not a brace expansion
    const isGlob = /[*?[{]/.test(parts.join('/').replace(/\$\{[^}]*\}/g, 'x'))
    const isDemo = below === 'browser' && DEMO_FILE.test(parts[parts.length - 1] ?? '')
    if (!(top === '_env' && slug !== '' && ENV_FILES.has(below) && !isGlob && !isDemo)) return true
  }
  return false
}

// a scan of whole folders: find and its kin, a recursive grep, rg into hidden or ignored folders, ls -R
function scansFolders(name: string, args: readonly string[]): boolean {
  if (SCANNERS.has(name)) return true
  if (RUNNERS.has(name)) {
    const at = args.findIndex(arg => !arg.startsWith('-'))
    const program = (args[at] ?? '').slice((args[at] ?? '').lastIndexOf('/') + 1)
    return at !== -1 && (scansFolders(program, args.slice(at + 1)) || program === 'git' || program === 'gh')
  }
  const flags = args.filter(arg => arg.startsWith('-'))
  if (GREPS.has(name)) {
    const recursesDirectories = args.some((arg, i) => /^(?:--directories|-d)$/.test(arg) && args[i + 1] === 'recurse')
    return recursesDirectories || flags.some(flag => /^-[A-Za-z]*[rR]/.test(flag) || /^--(?:dereference-)?rec|^--directories=recurse/.test(flag))
  }
  if (name === 'rg') return flags.some(flag => /^-[A-Za-z]*[u.]/.test(flag) || /^--(?:hidden|no-ignore|unrestricted)/.test(flag))
  if (name === 'ls') return flags.some(flag => /^-[A-Za-z]*R/.test(flag) || flag === '--recursive')
  return false
}

// an env's folder by itself: no file of it, but what a shell variable may hold to name them ($E/odoo.log)
const ENV_FOLDER = /(?:^|\/)\.worktrees\/_env\/[A-Za-z0-9][A-Za-z0-9._-]*\/?$/

function runsSourceTool(command: string, depth = 0, known: ReadonlyMap<string, string> = new Map()): boolean {
  if (depth > 3) return /\b(?:git|gh)\s/.test(command)
  // the variables that hold an env's folder, read where a later word uses them as $E or ${E}; any other
  // use of one (${E%/*}) is not read, and counts as source
  const folders = new Map(known)
  const isSource = (text: string): boolean => {
    let read = text
    for (const [name, folder] of folders) {
      read = read.replace(new RegExp(`\\$(?:${name}\\b|\\{${name}\\})`, 'g'), () => folder)
      if (new RegExp(`\\$\\{[^}]*\\b${name}\\b`).test(read)) return true
    }
    return namesSource(read)
  }
  for (const { words, heredocs } of scanShell(command).commands) {
    const [program = '', ...args] = programOf(words)
    for (const word of words) {
      const [, name = '', value = ''] = (program === '' ? /^([A-Za-z_]\w*)=(.*)$/.exec(word) : null) ?? []
      if (name !== '' && ENV_FOLDER.test(value)) folders.set(name, value.replace(/\/$/, ''))
      else if (word !== REDIRECT && isSource(word)) return true
      else folders.delete(name)
    }
    if (heredocs.some(isSource)) return true
    const name = program.slice(program.lastIndexOf('/') + 1)
    if (name === 'git' || name === 'gh' || scansFolders(name, args)) return true
    if (name === 'eval' && runsSourceTool(args.join(' '), depth + 1, folders)) return true
    if (!SHELLS.has(name)) continue
    const script = args.findIndex(arg => /^-[A-Za-z]*c[A-Za-z]*$/.test(arg))
    const inner = script === -1 ? heredocs : [args[script + 1] ?? '']
    if (inner.some(body => runsSourceTool(body, depth + 1, folders))) return true
  }
  return false
}

// '' when the judge may make this call, else why not
export function judgeToolProblem(tool: string, input: Record<string, unknown>): string {
  if (FILE_TOOLS.has(tool)) return 'the judge edits no file'
  if (FS_READ_TOOLS.has(tool)) {
    // Grep's pattern is a regex to search for, not a place; Grep skips the folders .gitignore lists
    // (.worktrees among them); Glob and LS take an absolute path into the env folder
    const places = [input.file_path, input.path, tool === 'Grep' ? input.glob : input.pattern]
    const isUnnamedListing = (tool === 'Glob' || tool === 'LS') && !(typeof input.path === 'string' && input.path.includes('/.worktrees/_env/'))
    if (isUnnamedListing) return 'the judge lists only in the env folder: Glob and LS take its absolute path (browser/)'
    return places.some(place => typeof place === 'string' && namesSource(place))
      ? "the judge reads none of the source or the developer's test output: name the env's file (odoo.log, odoo.conf, port, db, browser/)"
      : ''
  }
  // a shell of any tool (Bash, Monitor)
  if (typeof input.command === 'string' && runsSourceTool(input.command)) {
    return "the judge runs no git, gh or folder scan and reads none of the source or the developer's test output: it judges the running env, never the code. An env's odoo.log, odoo.conf, port, db and browser/ are read by their own paths (E=<its folder>; tail $E/odoo.log); entering or listing that folder, a glob in it and a step up (..) count as source"
  }
  return ''
}

export function judgeToolRefusal(problem: string): string {
  return `pipeline-gates: refused: ${problem}. Run each step as written: the UI through wt-browser.sh as the role named, a backend step by your own odoo shell check on the session database.`
}

export const JUDGE_RESUME_REFUSAL =
  'pipeline-gates: nothing goes into a judge that is running or done: a ruling on a dispute, or the next round, is a fresh judge with the template prompt.'

// The judge's verdict is the last line of its answer: "JUDGE: … · blocking: none" when nothing in
// it blocks the QC pass, else "blocking: <case ids>"; no such line blocks.
export function judgeLineOf(answer: string): string {
  const lines = answer
    .split(/\r?\n/)
    .map(line => line.trim().replace(/^[`*_>\s]+|[`*_\s]+$/g, ''))
    .filter(line => line !== '')
  const last = lines[lines.length - 1] ?? ''
  return last.startsWith('JUDGE:') ? last.slice(0, 300) : ''
}

export function isCleanJudgeLine(line: string): boolean {
  return /(?:^JUDGE:|[·|;,]|\s-)\s*blocking:\s*none\.?\s*$/i.test(line)
}

// A judge's verdict counts from its own spawn. The spawn and the agent it starts are joined by the
// agent's id, which the Agent call's result names: the join takes either order, a judge running in
// the background (its call returns first) or in the foreground (it finishes first). A verdict no
// spawn of this run joins counts for none.
export function markJudgeSpawn(run: Run): [Run, number] {
  return bump(run)
}

// The agent an Agent call started: its result's agentId field, else the last "agentId: <id>" of its
// text (a foreground judge's answer comes before the trailer that names it).
export function agentIdIn(result: unknown, text = ''): string {
  const field = (result as { agentId?: unknown } | null)?.agentId
  if (typeof field === 'string' && field !== '') return field
  const found = [...`${JSON.stringify(result ?? '')}\n${text}`.matchAll(/agentId\\?["']?\s*[:=]\s*\\?["']?([A-Za-z0-9_-]+)/g)]
  return found[found.length - 1]?.[1] ?? ''
}

type JudgeVerdict = { line: string; isAborted: boolean }

function applyVerdict(run: Run, verdict: JudgeVerdict, spawn: number): Run {
  if (verdict.isAborted || verdict.line === '') return run
  const [next, seq] = bump(run)
  return { ...next, lastJudge: seq, lastJudgeSpawn: spawn, isJudgeClean: isCleanJudgeLine(verdict.line), judgeLine: verdict.line }
}

// the Agent call returned: its spawn seq goes with the agent it names, and a verdict that agent gave
// already (it ran in the foreground) is recorded now
export function bindJudgeSpawn(run: Run, agentId: string, spawn: number): Run {
  if (agentId === '') return run
  const { [agentId]: waiting, ...pending } = run.judgePending ?? {}
  const bound = { ...run, judgeSpawnOf: { ...(run.judgeSpawnOf ?? {}), [agentId]: spawn }, judgePending: pending }
  return waiting === undefined ? bound : applyVerdict(bound, waiting, spawn)
}

// A judge finished: recorded from its spawn when the two are joined, else kept until its Agent call
// returns. One that stopped, or ended with no JUDGE: line, gives no verdict: the last one stands.
export function recordJudge(run: Run, agentId: string, answer: string, isAborted = false): Run {
  const verdict = { line: isAborted ? '' : judgeLineOf(answer), isAborted }
  const spawn = (run.judgeSpawnOf ?? {})[agentId]
  if (spawn !== undefined) return applyVerdict(run, verdict, spawn)
  return { ...run, judgePending: { ...(run.judgePending ?? {}), [agentId]: verdict } }
}

// The tasks a run developed: the run's task when a dev agent was spawned or code changed, or when the
// QC gate was entered (a task of the block is named on the phase call that starts it).
export function withDevelopedTask(run: Run): Run {
  const key = run.task
  return key === '' || (run.developedTasks ?? []).includes(key) ? run : { ...run, developedTasks: [...(run.developedTasks ?? []), key] }
}

// Once the run developed, a writer is still spawned for tasks of its block not developed yet (added
// later, read in their own Phase 1): the keys of its prompt's first line, each such a task.
export function writerSpawnProblem(run: Run | null, prompt = ''): string {
  if (isHandedOff(run)) return 'this session handed its run off'
  if (!isActive(run) || !hasDeveloped(run)) return ''
  const keys = taskKeysIn(prompt.trim().split(/\r?\n/)[0] ?? '')
  // a run that developed with no task recorded (a child before its first dev agent, a run carried
  // over, one saved before tasks were recorded) has developed its own
  const developed = new Set(run.developedTasks ?? [run.task])
  const open = new Set(tasksOf(run).filter(task => task.state !== 'done' && !developed.has(task.key)).map(task => task.key))
  return keys.length > 0 && keys.every(key => open.has(key))
    ? ''
    : 'this run has developed; scenarios are written in task reading, before any code (a block task not developed yet, named on the first line, still gets them)'
}

export function writerStoreProblem(tool: string, input: Record<string, unknown>): string {
  const ops = modelOps(tool.slice(tool.lastIndexOf('__') + 2), input)
  if (ops === null || (ops.kind === 'create' && connectorModel(tool, input) === 'project.holdout.scenario')) return ''
  return namesHoldout(tool, input)
    ? 'the scenario-writer reads the store and creates scenarios; it changes and deletes none, and writes no result'
    : 'the scenario-writer reads Odoo and writes nothing in it but scenarios: no note, no task, no test case'
}

// the writer's shell is for decision records only: kb search, kb show, kb adr check
const WRITER_FILTERS = new Set(['head', 'tail', 'grep', 'jq', 'echo', 'true'])

// kb read for its records: search, show, and the check that decision records are there
function isKbRead(words: readonly string[]): boolean {
  const [program = '', verb = '', sub = ''] = programOf(words)
  return program.slice(program.lastIndexOf('/') + 1) === 'kb' && (verb === 'search' || verb === 'show' || (verb === 'adr' && sub === 'check'))
}

export function writerToolProblem(tool: string, input: Record<string, unknown>): string {
  if (FILE_TOOLS.has(tool)) return 'the scenario-writer edits no file'
  // a shell of any tool (Bash, Monitor)
  if (typeof input.command !== 'string') return ''
  const commands = scanShell(input.command).commands
  const isAllowed = ({ words }: ShellCommand) => {
    const [program = ''] = programOf(words)
    return !writesFile(words) && (isKbRead(words) || WRITER_FILTERS.has(program.slice(program.lastIndexOf('/') + 1)))
  }
  const hasKbRead = commands.some(({ words }) => (programOf(words)[0] ?? '').endsWith('kb'))
  return hasKbRead && commands.every(isAllowed)
    ? ''
    : "the scenario-writer's shell runs kb search, kb show and kb adr check only (filters after them, no file written): a scenario goes nowhere but the store"
}

// The labeler's prompt is a fixed template, as the judge's is: nobody's opinion of a result goes in with
// it, only what the user answered to its questions.
export const LABELER_PROMPT_HEAD = 'Label the failed holdout results.'
const LABELS = new Set(['real_bug', 'invented'])

// '' when the labeler may be spawned, else why not
export function labelerSpawnProblem(run: Run | null, prompt: string): string {
  if (isHandedOff(run) || isActive(run)) {
    return "a pipeline run is open in this session, and a label judges such runs: spawn it from a session that runs none"
  }
  const [head = '', ...answers] = prompt.trim().split(/\r?\n/).map(line => line.trim())
  if (head !== LABELER_PROMPT_HEAD || answers.some(line => !/^answer \d+: (?:real_bug|invented)$/.test(line))) {
    return `its prompt must be the template and nothing else: "${LABELER_PROMPT_HEAD}", then a line "answer <result id>: <real_bug|invented>" for each question the user answered`
  }
  return ''
}

// its Odoo calls: any read, and a write of the label alone on a holdout result
export function labelerStoreProblem(tool: string, input: Record<string, unknown>): string {
  const ops = modelOps(tool.slice(tool.lastIndexOf('__') + 2), input)
  if (ops === null) return ''
  const isLabel = (values: Record<string, unknown>) => Object.keys(values).join() === 'label' && LABELS.has(String(values.label))
  const isLabelWrite = ops.kind === 'write' && ops.values.length > 0 && ops.values.every(isLabel)
  return isLabelWrite && connectorModel(tool, input) === 'project.holdout.result'
    ? ''
    : 'the holdout-labeler reads Odoo and writes one thing in it: {"label": "real_bug"} or {"label": "invented"} on project.holdout.result'
}

const FIND_CODE = /\/find-code\/(?:lsp|dbfields)\.py$/
// git's reads that have a writing form of the same name (branch -D, tag -d, fetch)
const GIT_MIXED = new Set(['branch', 'tag', 'remote', 'fetch', 'reflog'])
const LOOP_WORDS = new Set(['for', 'done', 'fi'])

// its shell reads code and decision records, and writes nothing
export function labelerToolProblem(tool: string, input: Record<string, unknown>): string {
  if (FILE_TOOLS.has(tool)) return 'the holdout-labeler edits no file'
  if (typeof input.command !== 'string') return ''
  const isAllowed = (command: ShellCommand) => {
    const [program = '', script = '', ...rest] = programOf(command.words)
    if (LOOP_WORDS.has(program)) return !writesFile(command.words)
    if (/(?:^|\/)git$/.test(program) && [script, ...rest].some(word => GIT_MIXED.has(word))) return false
    const isFindCode = /(?:^|\/)python3?$/.test(program) && FIND_CODE.test(script) && !writesFile(command.words)
    return readsOnly(command) || (isKbRead(command.words) && !writesFile(command.words)) || isFindCode
  }
  return scanShell(input.command).commands.every(isAllowed)
    ? ''
    : "the holdout-labeler's shell only reads: grep, git log and its kin, find-code, kb search, kb show, with no file written and no other program"
}

export function writerRefusal(problem: string): string {
  return `pipeline-gates: refused: ${problem}.`
}
