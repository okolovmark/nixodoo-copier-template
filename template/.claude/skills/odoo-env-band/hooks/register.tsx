import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register, UiPressArgument } from 'claude-code'

import type { EnvSnapshot, GitStatus, PaneNote, Service, Touched, WtEnv, WtJob } from '../types'
import {
  envUrl,
  hostSuffix,
  isSameTouched,
  mergeTouched,
  parseActive,
  parseGitStatus,
  touchedBy,
  worktreeSlug,
  wtDb,
} from './env'
import type { Where } from './env'
import { ADDONS, ADDONS_BRANCH, ANSWERS_FILE, ENV_BRANCHES, PORTS, SERVICE_SUFFIX } from './config'

const REFRESH_MS = 20_000
// the one service outside the worktree envs: the postgres cluster holding every wt_* database
const SERVICES = [{ name: 'pg', unit: `postgres${SERVICE_SUFFIX}.service`, port: PORTS.pg }] as const

const snapshot = atom({ plugin: 'odoo-env-band', key: 'snapshot' } as const, null)
const touched = atom({ plugin: 'odoo-env-band', key: 'touched' } as const, { env: false, addons: false, wts: [] })
// the pane of every worktree env: the one waiting for its Tear Down confirm, the scripts running, the last word
const armed = atom({ plugin: 'odoo-env-band', key: 'armed' } as const, null)
const jobs = atom({ plugin: 'odoo-env-band', key: 'jobs' } as const, [])
const note = atom({ plugin: 'odoo-env-band', key: 'note' } as const, null)

const PANE = 'odoo-wts'
const TITLE = 'Worktree envs'
// what wt-start.sh takes as a slug (it is also the branch name)
const SLUG = /^[A-Za-z0-9][A-Za-z0-9._-]*$/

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

async function gitStatus($: EngineInterface, dir: string): Promise<GitStatus | null> {
  const run = await $.process.run(['git', '-C', dir, 'status', '--porcelain=v2', '--branch'], { timeoutMs: 5000 })
  return run.exitCode === 0 ? parseGitStatus(run.stdout) : null
}

async function collect($: EngineInterface): Promise<EnvSnapshot> {
  const project = await projectDir($)
  const cwd = await $.session.cwd()
  const here = worktreeSlug(cwd, project)
  // the cwd counts for addons and a worktree (going there is deliberate), never for the env repo it starts in
  const mine = mergeTouched(await read($, touched), {
    env: false,
    addons: `${cwd}/`.startsWith(`${project}/${ADDONS}/`),
    wts: here === null ? [] : [here],
  })

  const envRoot = `${project}/.worktrees/_env`
  const slugs = (await $.fs.exists(envRoot))
    ? (await $.fs.list(envRoot)).filter(entry => entry.kind === 'dir').map(entry => entry.name).sort()
    : []
  const ports = await Promise.all(
    slugs.map(slug => $.fs.read(`${envRoot}/${slug}/port`).then(text => text.trim(), () => '?')),
  )
  // wt-start records each env's database (wt_<slug>_<MMDDYY>, the day of its dump)
  const dbs = await Promise.all(
    slugs.map(slug => $.fs.read(`${envRoot}/${slug}/db`).then(text => text.trim() || wtDb(slug), () => wtDb(slug))),
  )
  const wtUnit = (slug: string) => `odoo${SERVICE_SUFFIX}-wt@${slug}.service`
  const units = [...SERVICES.map(service => service.unit), ...slugs.map(wtUnit)]
  const systemctl = await $.process.run(['systemctl', '--user', 'is-active', ...units], { timeoutMs: 5000 })
  const active = parseActive(systemctl.stdout, units)

  const wts: WtEnv[] = await Promise.all(
    slugs.map(async (slug, i) => {
      const isMine = mine.wts.includes(slug)
      return {
        slug,
        port: ports[i] ?? '?',
        db: dbs[i] ?? wtDb(slug),
        isActive: active[wtUnit(slug)] === true,
        isMine,
        git: isMine ? await gitStatus($, `${project}/.worktrees/${slug}`) : null,
      }
    }),
  )
  const services: Service[] = SERVICES.map(service => ({
    name: service.name,
    port: service.port,
    isActive: active[service.unit] === true,
  }))
  const dotenv = await $.fs.read(`${project}/.env`).catch(() => '')
  return {
    env: mine.env ? { git: await gitStatus($, project) } : null,
    addons: mine.addons ? { git: await gitStatus($, `${project}/${ADDONS}`) } : null,
    services,
    wts,
    hostSuffix: hostSuffix(dotenv),
  }
}

const webUrl = (env: EnvSnapshot, wt: WtEnv) => envUrl(wt.db, wt.port, env.hostSuffix ?? 'localhost')

// Over ssh (the desktop app's SSH sessions among them) the engine and what it starts run on the host, so
// xdg-open there shows the person nothing
async function isOverSsh($: EngineInterface): Promise<boolean> {
  return Boolean(await $.env.get('SSH_CONNECTION'))
}

// the env in the person's browser: xdg-open on their own machine; over ssh, or where xdg-open fails, the address
// goes to the clipboard of the surface pressed, and a toast names it
async function openUrl($: EngineInterface, url: string, surface: UiPressArgument['surface']): Promise<void> {
  if (!(await isOverSsh($))) {
    const run = await $.process.run(['xdg-open', url], { timeoutMs: 10_000 }).catch(() => null)
    if (run?.exitCode === 0) return
    const why = run?.stderr.trim() || run?.exitCode || 'not run'
    $.ui.log(`odoo-env-band: xdg-open ${url} failed: ${why}`, { to: 'debug' })
  }
  const copied = await $.ui.copy({ text: url, surface })
  $.ui.toast(copied.isCopied ? `${url} copied: paste it into your browser` : `Open ${url} in your browser`)
}

// $.ui.open on a pane already open only retitles it: one open behind another tab is closed and opened
// again, which brings it to the front
async function openPane($: EngineInterface): Promise<void> {
  const open = (await $.ui.panes()).find(pane => pane.id === PANE)
  if (open !== undefined && !open.isShown) await $.ui.close({ id: PANE })
  await $.ui.open({ id: PANE, title: TITLE })
}

const lastLine = (text: string) =>
  text
    .split('\n')
    .map(line => line.trim())
    .filter(line => line !== '')
    .pop() ?? ''

// wt-start.sh / wt-stop.sh on one env, from the pane. Streamed, not $.process.run: a restoring wt-start and a
// wt-stop waiting out a wt-test run on the env (its test.lock) can outlast run's ten minutes. The child lives as
// long as the mod's copy does, so a reload or the session's end stops it mid-way; both scripts are safe to run again.
async function runScript($: EngineInterface, action: WtJob['action'], raw: string): Promise<void> {
  const slug = raw.trim()
  if (!SLUG.test(slug)) {
    await update($, note, () => ({ text: `not a worktree slug: '${slug}'`, isError: true }))
    return
  }
  if ((await read($, jobs)).some(job => job.slug === slug)) return
  await update($, jobs, list => [...list, { slug, action }])
  await update($, armed, current => (current === slug ? null : current))
  await update($, note, () => ({ text: `${action === 'start' ? 'starting' : 'tearing down'} ${slug}…`, isError: false }))
  const project = await projectDir($)
  let output = ''
  let next: PaneNote
  try {
    const child = $.process.spawn({
      argv: ['bash', `${project}/.claude/skills/worktree-env/scripts/wt-${action}.sh`, slug],
      cwd: project,
    })
    // the last few lines are all a note shows
    for await (const chunk of child) output = (output + chunk.text).slice(-4000)
    const { code } = await child.result
    next =
      code === 0
        ? { text: lastLine(output) || `${slug}: wt-${action}.sh done`, isError: false }
        : { text: `wt-${action}.sh ${slug} failed: ${lastLine(output) || `exit ${code ?? 'signal'}`}`, isError: true }
  } catch (error) {
    next = { text: `wt-${action}.sh ${slug}: ${String(error)}`, isError: true }
  }
  await update($, jobs, list => list.filter(job => job.slug !== slug))
  await update($, note, () => next)
  await refresh($)
}

let running: Promise<void> | null = null

// one refresh at a time; a call while one runs joins it
function refresh($: EngineInterface): Promise<void> {
  running ??= collect($)
    .then(next => update($, snapshot, () => next))
    .then(
      () => undefined,
      error => $.ui.log(`odoo-env-band: ${String(error)}`, { to: 'debug' }),
    )
    .finally(() => {
      running = null
    })
  return running
}

async function where($: EngineInterface): Promise<Where> {
  return { project: await projectDir($), cwd: await $.session.cwd(), addons: ADDONS }
}

// Recomputed from the transcripts, the main thread's and each subagent's, on every load: what this
// session works in is a fact of its tool calls, so a value an earlier version of these rules kept is
// replaced, never merged in.
async function rescan($: EngineInterface): Promise<void> {
  const at = await where($)
  const uses = (await $.session.messages()).flatMap(message => message.toolUses)
  for (const agent of await $.agent.list()) {
    const found = await $.session.messages({ agentId: agent.id })
    if (Array.isArray(found)) uses.push(...found.flatMap(message => message.toolUses))
  }
  const found = uses
    .filter(use => use.isError !== true)
    .reduce<Touched>((all, use) => mergeTouched(all, touchedBy(String(use.tool), use.input, at)), {
      env: false,
      addons: false,
      wts: [],
    })
  await update($, touched, () => found)
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const started = await next(e)
    await rescan($)
    // a script the pane ran in the copy before this load ended with it
    await update($, jobs, () => [])
    void refresh($)
    $.clock.every(REFRESH_MS, () => void refresh($))
    return started
  })

  // a checkout this session starts working in shows at once; so does a git command or a service restart
  on('tool.call', async ($, e, next) => {
    const ran = await next(e)
    if (ran.deny !== undefined || ran.isError === true) return ran
    const tool = String(e.tool)
    const found = touchedBy(tool, e as unknown as Record<string, unknown>, await where($))
    const before = await read($, touched)
    const after = mergeTouched(before, found)
    if (!isSameTouched(before, after)) await update($, touched, () => after)
    if (tool === 'Bash' || !isSameTouched(before, after)) void refresh($)
    return ran
  })

  on('turn.complete', async ($, e, next) => {
    void refresh($)
    return next(e)
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const below = await next(e)
    const env = await read($, snapshot)
    if (env === null || e.props.hasSurvey) return below

    const { Box, Button, Link, Text } = $.ui.resolve(e)
    const mine = env.wts.filter(wt => wt.isMine)
    const openLabel = (await isOverSsh($)) ? 'link' : 'open'

    const gitState = (git: GitStatus | null, defaults: readonly string[], isWorktree: boolean) =>
      git === null ? (
        <Text color="red">no git</Text>
      ) : (
        <Box flexDirection="row" columnGap={1}>
          <Text bold color={defaults.includes(git.branch) ? undefined : 'cyan'}>
            {git.hasUpstream || defaults.includes(git.branch) || isWorktree
              ? git.branch
              : `${git.branch} (local)`}
          </Text>
          {git.dirty > 0 ? <Text color="yellow">{`±${git.dirty}`}</Text> : <Text color="green">✓</Text>}
          {git.ahead > 0 && <Text dimColor>{`↑${git.ahead}`}</Text>}
          {git.behind > 0 && <Text color="yellow">{`↓${git.behind}`}</Text>}
        </Box>
      )

    // the postgres cluster first, then one group per checkout (a worktree's port and state right after its
    // label, its open button last), then every env's count and the open button of their pane
    const groups: JSX.Element[] = [
      <Box flexDirection="row" columnGap={1}>
        {env.services.map(service => (
          <Text color={service.isActive ? 'green' : 'red'}>
            {`${service.name} :${service.port} ${service.isActive ? '●' : '○'}`}
          </Text>
        ))}
      </Box>,
      ...(env.env === null
        ? []
        : [
            <Box flexDirection="row" columnGap={1}>
              <Text dimColor>env</Text>
              {gitState(env.env.git, ENV_BRANCHES, false)}
            </Box>,
          ]),
      ...(env.addons === null
        ? []
        : [
            <Box flexDirection="row" columnGap={1}>
              <Text dimColor>addons</Text>
              {gitState(env.addons.git, [ADDONS_BRANCH], false)}
            </Box>,
          ]),
      ...mine.map(wt => (
        <Box flexDirection="row" columnGap={1}>
          <Text dimColor>wt</Text>
          <Text color={wt.isActive ? 'green' : undefined} dimColor={!wt.isActive}>
            {`:${wt.port} ${wt.isActive ? '●' : '○'}`}
          </Text>
          {gitState(wt.git, [ADDONS_BRANCH], true)}
          {/* a remote surface draws only an https: Link as a link, so there it is a button: it opens the browser,
              or over ssh puts the address on the clipboard */}
          {e.surface === 'terminal' ? (
            <Link href={webUrl(env, wt)} label="open" />
          ) : (
            <Button
              key={`wt-open-${wt.slug}`}
              label={openLabel}
              onPress={press => openUrl($, webUrl(env, wt), press.surface)}
            />
          )}
        </Box>
      )),
      // drawn with no env too: the pane is also where one is started
      <Box flexDirection="row" columnGap={1}>
        <Text dimColor>{`wts ${env.wts.length}`}</Text>
        <Button key="wts-open" label="open" onPress={() => openPane($)} />
      </Box>,
    ]

    const row = (
      <Box key="odoo-env" flexDirection="row" columnGap={1} flexWrap="wrap">
        {groups.map((group, i) => (
          <Box flexDirection="row" columnGap={1}>
            {group}
            {i < groups.length - 1 && <Text dimColor>│</Text>}
          </Box>
        ))}
      </Box>
    )
    return (
      <Box flexDirection="column" rowGap="sm">
        {below}
        {row}
      </Box>
    )
  })

  // every worktree env, this session's and the others': its port, state and database, its open, Tear Down
  // behind a confirm, and a field that starts one
  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const table = $.ui.resolve(e)
    const { Box, Button, Link, Text } = table
    // no start from a table without a field (the mobile one's, as Claude Code up to 2.1.300 types it); where
    // the table has one, the engine decides whether an app is sent the field or an empty Box in its place
    const Input = 'Input' in table ? table.Input : undefined
    const env = await read($, snapshot)
    const armedSlug = await read($, armed)
    const running = await read($, jobs)
    const last = await read($, note)
    const wts = env?.wts ?? []
    // over ssh the button cannot open the browser: the address is written out too
    const isRemote = await isOverSsh($)
    // a start whose env dir wt-start has not made yet
    const pending = running.filter(job => job.action === 'start' && !wts.some(wt => wt.slug === job.slug))

    const controls = (wt: WtEnv) => {
      const job = running.find(one => one.slug === wt.slug)
      if (job !== undefined) return <Text dimColor>{job.action === 'stop' ? 'tearing down…' : 'starting…'}</Text>
      if (armedSlug === wt.slug)
        return (
          <Box flexDirection="row" columnGap={1}>
            <Text color="yellow">tear down? a dirty worktree is kept</Text>
            <Button key={`wts-stop-yes-${wt.slug}`} label="yes, tear down" onPress={() => void runScript($, 'stop', wt.slug)} />
            <Button key={`wts-stop-no-${wt.slug}`} label="no" onPress={() => update($, armed, () => null)} />
          </Box>
        )
      return <Button key={`wts-stop-${wt.slug}`} label="tear down" onPress={() => update($, armed, () => wt.slug)} />
    }

    return (
      <Box flexDirection="column" rowGap="sm">
        {last !== null && (
          <Text color={last.isError ? 'red' : undefined} dimColor={!last.isError}>
            {last.text}
          </Text>
        )}
        {env === null && <Text dimColor>reading the worktree envs…</Text>}
        {env !== null && wts.length === 0 && pending.length === 0 && <Text dimColor>no worktree env</Text>}
        {env !== null &&
          wts.map(wt => (
            <Box flexDirection="row" columnGap={1} flexWrap="wrap">
              <Text bold={wt.isMine}>{wt.slug}</Text>
              <Text color={wt.isActive ? 'green' : undefined} dimColor={!wt.isActive}>
                {`:${wt.port} ${wt.isActive ? '●' : '○'}`}
              </Text>
              <Text dimColor>{wt.db}</Text>
              {e.surface === 'terminal' ? (
                <Link href={webUrl(env, wt)} label="open" />
              ) : (
                <Button
                  key={`wts-open-${wt.slug}`}
                  label={isRemote ? 'link' : 'open'}
                  onPress={press => openUrl($, webUrl(env, wt), press.surface)}
                />
              )}
              {isRemote && e.surface !== 'terminal' && <Text>{webUrl(env, wt)}</Text>}
              {controls(wt)}
            </Box>
          ))}
        {pending.map(job => (
          <Box flexDirection="row" columnGap={1}>
            <Text>{job.slug}</Text>
            <Text dimColor>starting…</Text>
          </Box>
        ))}
        {Input !== undefined && (
          <Input
            key="wts-start"
            label="start"
            placeholder="slug, also the branch name"
            submitLabel="start"
            onSubmit={value => void runScript($, 'start', value)}
          />
        )}
      </Box>
    )
  })
}
