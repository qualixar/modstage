import { expect, test } from 'claude-code/testing'
import { fakeBridge } from './fake-bridge.ts'
import type { Bridge } from './fake-bridge.ts'
import { autonomyLabel, cacheHit, telemetry, totals } from '../hooks/ui/format.ts'
import { refusedFolder } from '../hooks/register.tsx'
import { drawComposer } from '../hooks/ui/native.tsx'
import { launcherView } from './start-pane.ts'
import { DEFAULT_VIEW, drawTelemetry, filterEvents, liveBoardAgents, PANE_ID, shown, toggleBlock } from '../hooks/ui/panels.tsx'
import { BUILD, stableCols, boardSig, clockWanted, endPadRows, jumpsToEnd, LIVE_WITHIN_S, newTrace, noteRender, runsSig, SEEN_EVERY_MS } from '../hooks/ui/calm.ts'
import { drawHead } from '../hooks/ui/stage.tsx'
import { endStatus } from '../hooks/claude-agents.ts'
import { headParts } from '../hooks/ui/head.ts'

// Claude Code parity with the Antigravity panel (8 Dec 2026): sign-in status, Ask/Auto and folder in the launcher,
// ↻ Models, Restart bridge, cache hit %, Close confirmation, a telemetry section, the board, stream filters, hide/show.

const usage = (o: Partial<Record<string, number | null>> = {}) =>
  ({ input: 0, cached: 0, output: 0, reasoning: 0, context_used: 0, context_window: null, cost_usd: null, ...o })
const run = (id: string, o: Record<string, any> = {}) => ({
  id, engine: 'codex', name: 'Codex', model: 'gpt-6.2-sol', label: `task ${id}`, cwd: '/home/test/demo', status: 'idle',
  activity: 'idle', elapsed_s: 3, usage: usage(), error: null, owner: 'sess-A', pending: [], steer: 'native', autonomy: 'ask', ...o,
})
const AGENTS = [
  { id: 'codex', name: 'Codex', installed: true, version: '1', steer: 'native', color: '#4C9BFF', protocol: 'codex-app-server', command: 'codex', note: '',
    takes_model: true, models: [], logged_in: null },
  { id: 'qoder', name: 'Qoder', installed: true, version: '1', steer: 'queue', color: '#D4E157', protocol: 'cli-stream', command: 'qodercli', note: '',
    takes_model: true, models: [], logged_in: false, auth_hint: 'Not signed in', login_cmd: 'qodercli login' },
  { id: 'claude', name: 'Claude', installed: true, version: '2', steer: 'queue', color: '#F28B6E', protocol: 'cli-stream', command: 'claude', note: '',
    takes_model: true, models: [], logged_in: true, auth_hint: 'Signed in (max)', login_cmd: 'claude auth login' },
]

async function pane($: any, surface: 'desktop' | 'terminal', rows = 80) {
  const ui = await $.ui.mount({ plugin: 'modstage', surface, component: 'Pane', requestId: 'modstage', props: { bodyColumns: 150 } as any, viewport: { columns: 160, rows } })
  return ui
}
/** One of the side panes (Telemetry, Board, Debug): a pane of its own, beside the main one. */
async function side($: any, surface: 'desktop' | 'terminal', name: 'telemetry' | 'board' | 'debug', rows = 80) {
  return $.ui.mount({ plugin: 'modstage', surface, component: 'Pane', requestId: PANE_ID[name], props: { bodyColumns: 120 } as any, viewport: { columns: 130, rows } })
}
/** Start the fake bridge's run new00001 through stage_start: its poll fills the panel and selects that run. */
async function seed($: any, on: any) {
  on('ui.open', () => ({ value: undefined }))
  await $.tool.call({ tool: 'mcp__modstage__stage_agents' } as any)
  await $.tool.call({ tool: 'mcp__modstage__stage_start', engine: 'codex', prompt: 'x' } as any)
}
async function withPoll($: any) {
  await $.tool.call({ tool: 'mcp__modstage__stage_agents' } as any)   // fills the agents list
  await $.tool.call({ tool: 'mcp__modstage__stage_status' } as any)
}

test('telemetry: inclusive input, cache hit, per model, cost completeness and peak context', () => {
  const t = telemetry([
    run('a', { usage: usage({ input: 1000, cached: 800, output: 50, context_used: 900, context_window: 1000, cost_usd: 0.5 }) }) as any,
    run('b', { usage: usage({ input: 1000, cached: 200, output: 50, cost_usd: null }) }) as any,
    run('c', { engine: 'grok', name: 'Grok', model: 'grok-4.7', usage: usage({ input: 500, cached: 0, output: 10, cost_usd: 0.25 }) }) as any,
  ])
  expect(t.input).toBe(2500)
  expect(t.cached).toBe(1000)
  expect(t.hit).toBe(40)
  expect(t.peak).toBe(90)
  expect(t.cost).toBe(0.75)
  expect(t.costComplete).toBe(false)
  expect(t.perModel.map(m => [m.engine, m.model, m.runs, m.hit])).toEqual([['codex', 'gpt-6.2-sol', 2, 50], ['grok', 'grok-4.7', 1, 0]])
  // cached can never push the hit past 100: input is clamped up to cached, as the bridge does
  expect(cacheHit({ input: 10, cached: 40 })).toBe(100)
  expect(cacheHit({ input: 0, cached: 0 })).toBeNull()
  expect(telemetry([]).hit).toBeNull()
  // one decimal, as the bridge rounds it
  expect(cacheHit({ input: 3, cached: 1 })).toBe(33.3)
  expect(telemetry([run('p', { usage: usage({ context_used: 1, context_window: 3 }) }) as any]).peak).toBe(33.3)
  // a CLI that reports cached beyond input (inclusive input is the contract) still counts input as at least cached
  expect(telemetry([run('z', { usage: usage({ input: 10, cached: 40 }) }) as any]).input).toBe(40)
})

test('filter: chips pick event kinds, search looks in text and detail', () => {
  const ev = [
    { seq: 1, kind: 'message', text: 'Done with api' }, { seq: 2, kind: 'tool', text: 'Bash ls', detail: 'README.md' },
    { seq: 3, kind: 'edit', text: 'edited api.py' }, { seq: 4, kind: 'error', text: 'boom' }, { seq: 5, kind: 'thinking', text: 'hmm' },
  ]
  expect(filterEvents(ev, 'all', '').length).toBe(5)
  expect(filterEvents(ev, 'tools', '').map(e => e.seq)).toEqual([2])
  expect(filterEvents(ev, 'problems', '').map(e => e.seq)).toEqual([4])
  expect(filterEvents(ev, 'all', 'readme').map(e => e.seq)).toEqual([2])
  expect(filterEvents(ev, 'all', 'API').map(e => e.seq)).toEqual([1, 3])
  // a refused or blocked step is a problem too
  const more = [{ seq: 6, kind: 'denied', text: 'refused a shell command' }, { seq: 7, kind: 'conflict', text: 'api.py is held' }]
  expect(filterEvents(more, 'problems', '').map(e => e.seq)).toEqual([6, 7])
})

test('a headless qoder run is labelled as refusing; headless claude and a Claude subagent tab ask first', () => {
  expect(autonomyLabel(run('x', { engine: 'qoder' }) as any).text).toBe('refuses risky steps')
  expect(autonomyLabel(run('x', { engine: 'claude', steer: 'queue' }) as any).text).toBe('asks first')
  expect(autonomyLabel(run('x', { engine: 'claude', steer: 'message' }) as any).text).toBe('asks first')
  expect(autonomyLabel(run('x', { engine: 'claude', autonomy: 'auto' }) as any).text).toBe('autonomous')
})

for (const surface of ['desktop', 'terminal'] as const) {
  test(`launcher: sign-in status, Ask/Auto and a typed folder reach the bridge (${surface})`, async ($, on) => {
    const b: Bridge = { runs: {}, decided: [], session: 'sess-A', agents: AGENTS }
    fakeBridge(on, b)
    await withPoll($)
    const ui: any = await launcherView($, await pane($, surface), surface)
    await ui.press({ key: 'pick:qoder' })
    expect(await ui.find({ text: /Qoder is not signed in\. Run `qodercli login` in a terminal/ })).toBeTruthy()
    await ui.press({ key: 'pick:codex' })
    expect(await ui.find({ key: 'auth:codex' })).toBeUndefined()   // no fast check for codex: nothing claimed
    await ui.press({ key: 'autonomy:auto' })
    expect(await ui.find({ text: /Auto: Codex runs every step without asking/ })).toBeTruthy()
    await ui.input({ key: 'launch-folder', text: '~/scratch' })
    await ui.input({ key: 'launch-task:codex', text: 'refactor the parser' })
    expect(b.started?.[0]).toMatchObject({ engine: 'codex', autonomy: 'auto', cwd: '/home/test/scratch' })
    // the next run starts safe again
    await ui.press({ key: 'pick:codex' })
    expect(await ui.find({ text: /Ask: its risky steps wait for you/ })).toBeTruthy()
    await ui.unmount()
  })

  test(`a bridge run closes only after a second press (${surface})`, async ($, on) => {
    const b: Bridge = { runs: { new00001: run('new00001') }, decided: [], session: 'sess-A', agents: AGENTS }
    fakeBridge(on, b)
    await seed($, on)
    const ui: any = await pane($, surface, 80)
    await ui.press({ key: 'close' })
    expect((b.calls ?? []).filter(c => c.endsWith('/close'))).toEqual([])
    expect(await ui.find({ key: 'close-keep' })).toBeTruthy()
    await ui.press({ key: 'close-keep' })
    expect(await ui.find({ key: 'close-yes' })).toBeUndefined()
    await ui.press({ key: 'close' })
    await ui.press({ key: 'close-yes' })
    expect((b.calls ?? []).filter(c => c.endsWith('/close'))).toEqual(['POST /runs/new00001/close'])
    await ui.unmount()
  })

  test(`↻ Models asks every CLI again, Restart bridge asks first (${surface})`, async ($, on) => {
    const b: Bridge = { runs: { new00001: run('new00001', { status: 'running' }) }, decided: [], session: 'sess-A', agents: AGENTS }
    fakeBridge(on, b)
    const ran: string[][] = []
    on('process.run', (_$: any, e: any) => { ran.push(e.argv ?? e.command ?? e.args ?? e); return { value: { exitCode: 0, stdout: '', stderr: '' } } })
    await seed($, on)
    const ui: any = await pane($, surface, 80)
    const before = (b.calls ?? []).length
    await ui.press({ key: 'tool:models' })
    expect((b.calls ?? []).slice(before)).toContain('POST /agents/refresh')
    await ui.press({ key: 'tool:restart' })
    expect(await ui.find({ text: /Restart the bridge\? It ends every agent it runs/ })).toBeTruthy()
    expect(await ui.find({ text: /1 working here/ })).toBeTruthy()
    expect(JSON.stringify(ran)).not.toContain('--restart')
    await ui.press({ key: 'restart-no' })
    expect(await ui.find({ key: 'restart-yes' })).toBeUndefined()
    await ui.press({ key: 'tool:restart' })
    await ui.press({ key: 'restart-yes' })
    expect(JSON.stringify(ran)).toContain('--restart')
    await ui.unmount()
  })

  test(`Auto for every run is saved by a press, and Full panel opens this session's link (${surface})`, async ($, on) => {
    const b: Bridge = { runs: { new00001: run('new00001') }, decided: [], session: 'sess-A', agents: AGENTS }
    fakeBridge(on, b)
    const ran: unknown[] = []
    on('process.run', (_$: any, e: any) => { ran.push(e.argv ?? e.command ?? e.args ?? e); return { value: { exitCode: 0, stdout: '', stderr: '' } } })
    await seed($, on)
    const ui: any = await pane($, surface, 80)
    expect(b.standing).toBeUndefined()
    await ui.press({ key: 'auto-default' })
    expect(b.standing).toBe('auto')
    expect(await ui.find({ text: /Auto for every run: on/ })).toBeTruthy()
    await ui.press({ key: 'auto-default' })
    expect(b.standing).toBe('ask')
    await ui.press({ key: 'setup-default' })
    expect([b.setup, b.standing]).toEqual(['full', 'ask'])   // one setting saved, the other left alone
    await ui.press({ key: 'full-panel' })
    expect(JSON.stringify(ran)).toContain('http://127.0.0.1:5555/?k=once')
    expect(JSON.stringify(await $.tool.call({ tool: 'mcp__modstage__stage_panel' } as any))).toContain('5555/?k=once')
    // a run Claude starts without naming a mode leaves the choice to the person's setting
    await $.tool.call({ tool: 'mcp__modstage__stage_start', engine: 'codex', prompt: 'x' } as any)
    expect(b.started?.at(-1)?.autonomy).toBeUndefined()
    await ui.unmount()
  })

  test(`telemetry, board, filter and hide/show (${surface})`, async ($, on) => {
    const events_log = [{ seq: 1, kind: 'message', text: 'Finished the api' }, { seq: 2, kind: 'tool', text: 'Bash pytest' }]
    const b: Bridge = { runs: { new00001: run('new00001', { events_log, usage: usage({ input: 2000, cached: 1500, output: 100, cost_usd: 0.1 }) }) },
      decided: [], session: 'sess-A', agents: AGENTS, held: [{ path: 'src/db_schema.py', mode: 'exclusive', holder_name: 'codex r1' }] }
    fakeBridge(on, b)
    await seed($, on)
    const ui: any = await pane($, surface, 120)
    expect(await ui.find({ key: 'telemetry' })).toBeUndefined()   // Telemetry and Board are panes of their own, not cards in this one
    expect(await ui.find({ key: 'board' })).toBeUndefined()
    await ui.press({ key: 'pane:telemetry' })
    const tel = await side($, surface, 'telemetry')
    expect(await tel.find({ key: 'telemetry' })).toBeTruthy()
    expect(await tel.find({ text: /75% hit/ })).toBeTruthy()
    await tel.unmount()

    await ui.press({ key: 'pane:board' })
    const brd = await side($, surface, 'board')
    expect(await brd.find({ key: 'board' })).toBeTruthy()
    expect(await brd.find({ text: /src\/db_schema\.py/ })).toBeTruthy()   // the claim row, not the agent row
    await brd.press({ key: 'bto:new00001' })
    await brd.input({ key: 'board-input', text: 'take the tests next' })
    const sent = (b.claude ?? []).filter((c: any) => c.op === 'send')
    expect(sent.at(-1)).toMatchObject({ to: 'new00001', body: 'take the tests next', kind: 'info', session: 'sess-A' })
    await brd.unmount()

    expect(await ui.find({ text: /Bash pytest/ })).toBeTruthy()
    await ui.press({ key: 'flt:messages' })
    expect(await ui.find({ text: /Bash pytest/ })).toBeUndefined()
    expect(await ui.find({ text: /Finished the api/ })).toBeTruthy()
    expect(await ui.find({ text: /1 of 2 steps/ })).toBeTruthy()
    await ui.press({ key: 'flt:all' })
    await ui.input({ key: 'stream-search', text: 'pytest' })
    expect(await ui.find({ text: /Finished the api/ })).toBeUndefined()

    // the stat tiles: on the desktop a row of text cards (no pictures since Claude Code 2.1.345)
    if (surface === 'desktop') {
      const tiles = async () => Boolean(await ui.find({ key: 'tiles' }))
      expect(await tiles()).toBe(true)
      await ui.press({ key: 'blk:tiles' })
      expect(await tiles()).toBe(false)
      expect(await ui.find({ key: 'head' })).toBeTruthy()   // only the tiles go
      await ui.press({ key: 'blk:tiles' })
      expect(await tiles()).toBe(true)
    }
    expect(await ui.find({ key: 'launcher' })).toBeTruthy()
    await ui.press({ key: 'blk:launcher' })
    expect(await ui.find({ key: 'launcher' })).toBeUndefined()
    await ui.press({ key: 'blk:launcher' })
    expect(await ui.find({ key: 'launcher' })).toBeTruthy()
    await ui.unmount()
  })
}

test('the terminal head drops its stat tiles when the person hides them', async ($, on) => {
  const props = { runs: [run('r1')] as any, selected: 'r1', feed: [], partial: '', age: 1, problem: '', home: '/home/test', canType: true }
  on('ui.render', { component: 'Pane', requestId: 'head-tiles' } as any, async ($$: any, e: any) => {
    const el = $$.ui.resolve(e)
    return <el.Box flexDirection="column">{drawHead(el, { ...props, hideTiles: (e.props as any).hide } as any, 0)}</el.Box>
  })
  for (const hide of [false, true]) {
    const ui: any = await $.ui.mount({ plugin: 'modstage', surface: 'terminal', component: 'Pane', requestId: 'head-tiles', props: { hide } as any, viewport: { columns: 160, rows: 40 } })
    expect(Boolean(await ui.find({ key: 'tiles' }))).toBe(!hide)
    await ui.unmount()
  }
})

test('folders a run may not work in: relative, root, home itself, the plugin folder', () => {
  const home = '/home/test', root = '/home/test/.claude/plugins/cache/modstage/modstage/0.1.0'
  expect(refusedFolder('src', home, root)).toContain('absolute path')
  expect(refusedFolder('/', home, root)).toContain('filesystem root')
  expect(refusedFolder('/home/test/', home, root)).toContain('home folder')
  expect(refusedFolder(`${root}/bridge`, home, root)).toContain('plugin folder')
  expect(refusedFolder('/home/test/projects/api', home, root)).toBe('')
})

for (const surface of ['desktop', 'terminal'] as const) {
  test(`the folder box refuses home and root, and a typed folder does not stick (${surface})`, async ($, on) => {
    const b: Bridge = { runs: {}, decided: [], session: 'sess-A', agents: AGENTS }
    fakeBridge(on, b)
    await withPoll($)
    const ui: any = await launcherView($, await pane($, surface), surface)
    await ui.press({ key: 'pick:codex' })
    await ui.input({ key: 'launch-folder', text: '~' })
    await ui.input({ key: 'launch-task:codex', text: 'clean up' })
    expect(b.started ?? []).toEqual([])
    expect((b.toasts ?? []).join('\n')).toContain('home folder')
    await ui.input({ key: 'launch-folder', text: '/home/test/work' })
    await ui.input({ key: 'launch-task:codex', text: 'clean up' })
    expect(b.started?.[0]?.cwd).toBe('/home/test/work')
    await b.clock.advance(2000)   // the Start button's "✓ Started" moment passes
    await ui.press({ key: 'pick:codex' })
    await ui.input({ key: 'launch-task:codex', text: 'again' })
    expect(b.started?.[1]?.cwd).toBe('/home/test/demo')   // back in the session's folder
    await ui.unmount()
  })

  test(`a Claude subagent offers no Ask/Auto or folder: it runs under Claude Code's own rules (${surface})`, async ($, on) => {
    const b: Bridge = { runs: {}, decided: [], session: 'sess-A', agents: AGENTS }
    fakeBridge(on, b)
    await withPoll($)
    const ui: any = await launcherView($, await pane($, surface), surface)
    await ui.press({ key: 'pick:claude' })
    expect(await ui.find({ key: 'launch-task:claude' })).toBeTruthy()
    expect(await ui.find({ key: 'autonomy:auto' })).toBeUndefined()
    expect(await ui.find({ key: 'launch-folder' })).toBeUndefined()
    await ui.unmount()
  })

  test(`a restart that fails says so and does not claim success (${surface})`, async ($, on) => {
    const b: Bridge = { runs: {}, decided: [], session: 'sess-A', agents: AGENTS }
    fakeBridge(on, b)
    on('process.run', () => ({ value: { exitCode: 1, stdout: '', stderr: 'could not find the running ModStage bridge to stop' } }))
    await withPoll($)
    const ui: any = await pane($, surface)
    await ui.press({ key: 'tool:restart' })
    await ui.press({ key: 'restart-yes' })
    const said = (b.toasts ?? []).join('\n')
    expect(said).toContain('could not find the running ModStage bridge')
    expect(said).not.toContain('the bridge restarted')
    await ui.unmount()
  })

  test(`the board offers only agents working in this folder (${surface})`, async ($, on) => {
    const b: Bridge = { runs: { new00001: run('new00001'), far00001: run('far00001', { cwd: '/home/test/other' }) }, decided: [], session: 'sess-A', agents: AGENTS }
    fakeBridge(on, b)
    await seed($, on)
    const ui: any = await pane($, surface, 120)
    await ui.press({ key: 'pane:board' })
    const brd = await side($, surface, 'board')
    expect(await brd.find({ key: 'bto:new00001' })).toBeTruthy()
    expect(await brd.find({ key: 'bto:far00001' })).toBeUndefined()
    await brd.unmount()
    await ui.unmount()
  })
}

test('stage_start refuses Auto in the home folder and any typed folder that is not a project', async ($, on) => {
  const b: Bridge = { runs: {}, decided: [], session: 'sess-A', agents: AGENTS }
  fakeBridge(on, b)
  on('ui.open', () => ({ value: undefined }))
  const auto: any = await $.tool.call({ tool: 'mcp__modstage__stage_start', engine: 'codex', prompt: 'x', autonomy: 'auto', cwd: '/home/test' } as any)
  expect(String(auto?.result ?? auto?.text ?? auto?.deny ?? JSON.stringify(auto))).toContain('home folder')
  const root: any = await $.tool.call({ tool: 'mcp__modstage__stage_start', engine: 'codex', prompt: 'x', cwd: '/' } as any)
  expect(String(root?.result ?? root?.text ?? root?.deny ?? JSON.stringify(root))).toContain('filesystem root')
  expect(b.started ?? []).toEqual([])
  await $.tool.call({ tool: 'mcp__modstage__stage_start', engine: 'codex', prompt: 'x' } as any)   // ask, session folder: fine
  expect(b.started?.length).toBe(1)
})

for (const surface of ['desktop', 'terminal'] as const) {
  test(`a Claude subagent tab closes on one press (${surface})`, async ($, on) => {
    const acts: any[] = []
    on('ui.render', { component: 'Pane', requestId: 'tabclose' } as any, async ($$: any, e: any) => {
      const el = $$.ui.resolve(e)
      return <el.Box flexDirection="column">{drawComposer(el, run('c1', { engine: 'claude', steer: 'message' }) as any, true, a => acts.push(a))}</el.Box>
    })
    const ui: any = await $.ui.mount({ plugin: 'modstage', surface, component: 'Pane', requestId: 'tabclose', props: {} as any, viewport: { columns: 120, rows: 24 } })
    await ui.press({ key: 'close', plugin: 'test' })
    expect(acts).toEqual([{ type: 'close', id: 'c1' }])
    await ui.unmount()
  })
}

// ---- 11 Dec 2026: telemetry that says why it is empty, counters that count every run, launcher and scroll ----

test('totals: a run that errored is counted as failed; one the person stopped is finished', () => {
  const t = totals([run('a', { status: 'running' }), run('b', { status: 'idle' }), run('c', { status: 'done' }),
    run('d', { status: 'error' }), run('e', { status: 'interrupted' })] as any)
  expect(t.working).toBe(1)
  expect(t.finished).toBe(3)   // idle, done, and the interrupted one (the person's own Stop)
  expect(t.failed).toBe(1)
})

test('the head says how many finished runs failed, so a failed run is not passed off as a clean finish', () => {
  const props = { runs: [run('a', { status: 'done' }), run('b', { status: 'error' })] as any, selected: 'a', feed: [], partial: '', age: 1, problem: '', home: '/home/test', canType: true }
  const tiles = headParts(props as any, 600).flat().find((p: any) => p.key === 'hd-tiles') as any
  expect(tiles.alt).toContain('2 finished (1 failed)')
  expect(tiles.source).toContain('1 failed')   // and the tile itself says so, not only its alt text
  const clean = headParts({ ...props, runs: [run('a', { status: 'done' })] } as any, 600).flat().find((p: any) => p.key === 'hd-tiles') as any
  expect(clean.alt).not.toContain('failed')
})

for (const surface of ['desktop', 'terminal'] as const) {
  test(`telemetry names only recent agents of other sessions, from the roster the bridge really sends (${surface})`, async ($, on) => {
    const now = Date.now() / 1000
    const row = (run_id: string, o: Record<string, unknown>) => ({ run_id, engine: 'codex', state: 'working', heartbeat: now - 10, joined: now - 100, via: 'bridge', label: '', doing: '', session: 'another session', ...o })
    const b: Bridge = { runs: {}, decided: [], session: 'sess-A', agents: AGENTS, roster: [
      row('ag1', { engine: 'antigravity', state: 'done', heartbeat: now - 60 }),                 // another surface, finished a minute ago: counted
      row('cx1', {}),                                                                            // another session, working: counted
      row('mine1', { state: 'done', session: 'this session', label: 'mine', doing: 'x' }),       // this session's own closed run: never "elsewhere"
      row('claude-0123456789abcdef', { engine: 'claude', via: 'claude' }),                       // an orchestrator row, not an agent
      row('old1', { engine: 'muse', state: 'done', heartbeat: now - 3 * 86400 }),                // three days old: history, not news
    ] }
    fakeBridge(on, b)
    on('ui.open', () => ({ value: undefined }))
    await withPoll($)
    const ui: any = await pane($, surface, 80)
    await ui.press({ key: 'pane:telemetry' })
    const tel = await side($, surface, 'telemetry')
    expect(await tel.find({ text: /2 agents on this folder's board are not counted here \(1 done\)/ })).toBeTruthy()
    await tel.unmount()
    // reading it for telemetry is a peek: the session does not join the board, and no inbox is read
    const ops = (b.claude ?? []).map((c: any) => c.op)
    expect(ops).toContain('board_peek')
    expect(ops).not.toContain('board_read')
    expect(ops).not.toContain('inbox')
    await ui.unmount()
  })

  test(`the launcher fills in on the next poll when the first agent list came back empty (${surface})`, async ($, on) => {
    const b: Bridge = { runs: { new00001: run('new00001') }, decided: [], session: 'sess-A', agents: [] }
    fakeBridge(on, b)
    await seed($, on)   // the bridge's first answer to GET /agents is an empty list
    const ui: any = await pane($, surface, 80)
    expect(await ui.find({ key: 'pick:codex' })).toBeUndefined()   // only Claude itself is on offer
    b.agents = AGENTS
    await b.clock.advance(1500)   // a few polls, far less than the minute between ordinary refreshes
    expect(await ui.find({ key: 'pick:codex' })).toBeTruthy()
    await ui.unmount()
  })

}

test('every block can be closed and opened again; only a move about the transcript jumps the pane to its end', () => {
  for (const b of ['launcher', 'tiles', 'stream'] as const) {
    const once = toggleBlock(DEFAULT_VIEW, b)
    expect(shown(once, b)).toBe(false)   // they start shown
    expect(shown(toggleBlock(once, b), b)).toBe(!shown(once, b))
  }
  for (const type of ['select', 'send', 'launch', 'follow']) expect(jumpsToEnd(type)).toBe(true)
  // the person is working near the top: none of these may be followed by a jump away from it
  for (const type of ['toggleBlock', 'filter', 'search', 'boardTo', 'boardPost', 'refreshModels', 'restartBridge', 'cancelRestart', 'pickAgent', 'pickAutonomy', 'pickModel', 'pickEffort', 'earlier', 'toggle', 'decide', 'close']) {
    expect(jumpsToEnd(type)).toBe(false)
  }
})

test('calm: the same runs a second later are the same on screen; a clock only where a spinner is drawn as text', () => {
  const a = [{ id: 'r', status: 'running', elapsed_s: 31 }], b = [{ id: 'r', status: 'running', elapsed_s: 44 }], c = [{ id: 'r', status: 'running', elapsed_s: 46 }]
  expect(runsSig(a)).toBe(runsSig(b))
  expect(runsSig(a)).not.toBe(runsSig(c))                                  // 15 s steps
  expect(runsSig(a)).not.toBe(runsSig([{ ...a[0]!, status: 'idle' }]))     // anything else, at once
  expect(clockWanted(false, false)).toBe(true)    // terminal text head without a client
  expect(clockWanted(true, false)).toBe(false)    // animated terminal head runs its own client
  expect(clockWanted(false, true)).toBe(false)    // desktop: one still picture
})

test('telemetry: a Claude Code subagent counts as a run, never as zero tokens', () => {
  const t = telemetry([
    run('claude:a1', { engine: 'claude', name: 'Claude', model: 'sonnet', usage: usage() }) as any,
    run('c1', { usage: usage({ input: 1000, cached: 500, output: 10, cost_usd: 0.1 }) }) as any,
  ])
  expect(t.runs).toBe(2)
  expect(t.untracked).toBe(1)
  expect(t.input).toBe(1000)          // the subagent's zeros are not averaged into the cache hit
  expect(t.hit).toBe(50)
  expect(t.costComplete).toBe(true)   // one priced run out of the one that reports usage
  expect(t.perModel.find(m => m.engine === 'claude')?.tracked).toBe(false)
  expect(t.perModel.find(m => m.engine === 'codex')?.tracked).toBe(true)
})

for (const [label, columns] of [['wide', 140], ['narrow', 56]] as const) {
  test(`the telemetry card fits a ${label} pane, says "–" for subagent tokens and has a Close (${label})`, async ($, on) => {
    const acts: any[] = []
    on('ui.render', { component: 'Pane', requestId: `tm-${label}` } as any, async ($$: any, e: any) => {
      const el = $$.ui.resolve(e)
      const rs = [run('c1', { usage: usage({ input: 2000, cached: 1500, output: 100 }) }), run('claude:s1', { engine: 'claude', name: 'Claude', model: 'sonnet' })]
      return <el.Box flexDirection="column">{drawTelemetry(el, rs as any, columns, { count: 0, done: 0 }, (a: any) => acts.push(a))}</el.Box>
    })
    const ui: any = await $.ui.mount({ plugin: 'modstage', surface: 'terminal', component: 'Pane', requestId: `tm-${label}`, props: {} as any, viewport: { columns, rows: 30 } })
    expect(await ui.find({ text: /75% hit/ })).toBeTruthy()
    expect(await ui.find({ text: /does not report token counts for its own subagents \(1 here\)/ })).toBeTruthy()
    // narrow: each entry is two lines (nothing is cut off); wide: the table with its header row
    expect(Boolean(await ui.find({ text: /agent · model/ }))).toBe(label === 'wide')
    expect(Boolean(await ui.find({ text: /1 run · in –/ }))).toBe(label === 'narrow')
    expect(await ui.find({ key: 'close-telemetry' })).toBeTruthy()   // pressing it is covered through the real pane below
    expect(acts).toEqual([])
    await ui.unmount()
  })
}

for (const surface of ['desktop', 'terminal'] as const) {
  test(`the stream closes from the toolbar; Telemetry, Board and Debug are panes that close from inside (${surface})`, async ($, on) => {
    const b: Bridge = { runs: { new00001: run('new00001', { status: 'running', events_log: [{ seq: 1, kind: 'message', text: 'Working on it' }] }) }, decided: [], session: 'sess-A', agents: AGENTS }
    fakeBridge(on, b)
    on('ui.close', () => ({ value: { closed: true } }))
    await seed($, on)
    const ui: any = await pane($, surface, 120)
    expect(await ui.find({ key: 'filter' })).toBeTruthy()
    expect(await ui.find({ text: /Working on it/ })).toBeTruthy()
    await ui.press({ key: 'blk:stream' })
    expect(await ui.find({ key: 'filter' })).toBeUndefined()
    expect(await ui.find({ text: /Working on it/ })).toBeUndefined()
    await ui.press({ key: 'blk:stream' })
    expect(await ui.find({ text: /Working on it/ })).toBeTruthy()
    for (const name of ['telemetry', 'board', 'debug'] as const) {
      expect(await ui.find({ key: `pane:${name}` })).toBeTruthy()   // one button each in the tool row
      await ui.press({ key: `pane:${name}` })
      const p = await side($, surface, name)
      expect(await p.find({ key: name })).toBeTruthy()
      await p.press({ key: `close-${name}` })   // the card's own Close closes its pane
      await p.unmount()
    }
    expect(await ui.find({ key: 'follow-latest' })).toBeUndefined()   // ModStage never scrolls the pane itself
    await ui.unmount()
  })
}

for (const surface of ['desktop', 'terminal'] as const) {
  test(`the launcher and the stream close from inside their own card (${surface})`, async ($, on) => {
    const b: Bridge = { runs: { new00001: run('new00001', { events_log: [{ seq: 1, kind: 'message', text: 'All done here' }] }) }, decided: [], session: 'sess-A', agents: AGENTS }
    fakeBridge(on, b)
    await seed($, on)
    const ui: any = await pane($, surface, 120)
    expect(await ui.find({ key: 'launcher' })).toBeTruthy()
    await ui.press({ key: 'close-launcher' })
    expect(await ui.find({ key: 'launcher' })).toBeUndefined()
    await ui.press({ key: 'blk:launcher' })   // and it opens again from the tool row
    expect(await ui.find({ key: 'launcher' })).toBeTruthy()
    expect(await ui.find({ text: /All done here/ })).toBeTruthy()
    await ui.press({ key: 'close-stream' })
    expect(await ui.find({ text: /All done here/ })).toBeUndefined()
    await ui.press({ key: 'blk:stream' })
    expect(await ui.find({ text: /All done here/ })).toBeTruthy()
    await ui.unmount()
  })
}

test('the header stays "live" between two writes of the last-heard-from time', () => {
  expect(LIVE_WITHIN_S * 1000).toBeGreaterThan(SEEN_EVERY_MS + 2000)   // one write, one poll and a draw later it must still read live
  const props = (age: number) => ({ runs: [run('a')] as any, selected: 'a', feed: [], partial: '', age, problem: '', home: '/home/test', canType: true })
  const all = (age: number) => headParts(props(age) as any, 600).flat().map((p: any) => p.source ?? p.svg ?? '').join('')
  expect(all(6)).toContain('live · 1 run')
  expect(all(6)).not.toContain('stalled')
  expect(all(LIVE_WITHIN_S + 10)).toContain('stalled')
})

test('the board is "unchanged" when only heartbeat times moved; a real change (state, claim, message) is a change', () => {
  const base = { workspace: '/w', agents: [{ run_id: 'claude-1', engine: 'claude', state: 'working', heartbeat: 100, joined: 1, via: 'claude', label: 'me', doing: 'x', session: 'this session' }], claims: [], log: ['a'], mail: [] }
  const later = { ...base, agents: [{ ...base.agents[0]!, heartbeat: 103 }] }
  expect(boardSig(later)).toBe(boardSig(base))   // every board read moves this session's own heartbeat
  expect(boardSig({ ...base, agents: [{ ...base.agents[0]!, state: 'done' }] })).not.toBe(boardSig(base))
  expect(boardSig({ ...base, claims: [{ path: 'a.py', mode: 'exclusive', holder_name: 'codex' }] })).not.toBe(boardSig(base))
  expect(boardSig({ ...base, mail: [{ kind: 'info', from_name: 'codex', body: 'hi' }] })).not.toBe(boardSig(base))
})

test('the debug counters count draws and keep the gaps between the last few', () => {
  const t = newTrace()
  noteRender(t, 1000); noteRender(t, 1250); noteRender(t, 1300)
  expect(t.renders).toBe(3)
  expect(t.renderGapsMs).toEqual([250, 50])
  for (let i = 0; i < 20; i++) noteRender(t, 1300 + 20 * (i + 1))
  expect(t.renderGapsMs).toHaveLength(8)
})

for (const surface of ['desktop', 'terminal'] as const) {
  test(`the Debug pane shows the draw counters (${surface})`, async ($, on) => {
    const b: Bridge = { runs: { new00001: run('new00001') }, decided: [], session: 'sess-A', agents: AGENTS }
    fakeBridge(on, b)
    await seed($, on)
    const ui: any = await pane($, surface, 100)
    expect(await ui.find({ text: new RegExp(BUILD) })).toBeTruthy()   // the footer says which build is running
    await ui.press({ key: 'pane:debug' })
    const dbg = await side($, surface, 'debug')
    expect(await dbg.find({ text: /draws \d+/ })).toBeTruthy()
    expect(await dbg.find({ text: new RegExp(`build ${BUILD}`) })).toBeTruthy()
    await dbg.unmount()
    await ui.unmount()
  })
}

for (const surface of ['desktop', 'terminal'] as const) {
  test(`the Debug pane counts the presses that reached the plugin and says which was the last (${surface})`, async ($, on) => {
    const b: Bridge = { runs: { new00001: run('new00001') }, decided: [], session: 'sess-A', agents: AGENTS }
    fakeBridge(on, b)
    await seed($, on)
    const ui: any = await pane($, surface, 100)
    await ui.press({ key: 'pane:debug' })
    const dbg = await side($, surface, 'debug')
    expect(await dbg.find({ text: /presses 1 · last openPane/ })).toBeTruthy()
    await ui.press({ key: 'pick:codex' })
    await dbg.unmount()
    const again = await side($, surface, 'debug')
    expect(await again.find({ text: /presses 2 · last pickAgent/ })).toBeTruthy()
    await again.unmount()
    await ui.unmount()
  })
}

for (const surface of ['desktop', 'terminal'] as const) {
  test(`the Board lists agents that are alive; rows of Claude sessions long gone are folded into one line (${surface})`, async ($, on) => {
    const now = Date.now() / 1000
    const row = (run_id: string, o: Record<string, unknown>) => ({ run_id, engine: 'codex', state: 'working', heartbeat: now - 10, joined: now - 100, via: 'bridge', label: '', doing: '', session: 'another session', ...o })
    const b: Bridge = { runs: {}, decided: [], session: 'sess-A', agents: AGENTS, boardAgents: [
      row('cx-live', {}),                                                                                  // working now
      row('claude-aaaaaaaaaaaaaaaa', { engine: 'claude', via: 'claude', heartbeat: now - 2 * 3600 }),      // an orchestrator seen two hours ago
      row('claude-bbbbbbbbbbbbbbbb', { engine: 'claude', via: 'claude', heartbeat: now - 5 * 86400 }),     // and one from five days ago
      row('claude-cccccccccccccccc', { engine: 'claude', via: 'claude', session: 'this session' }),        // this very session: kept
    ] }
    fakeBridge(on, b)
    on('ui.open', () => ({ value: undefined }))
    await withPoll($)
    const ui: any = await pane($, surface, 80)
    await ui.press({ key: 'pane:board' })
    const brd = await side($, surface, 'board')
    expect(await brd.find({ text: /cx-live/ })).toBeTruthy()
    expect(await brd.find({ text: /claude-cccccccccccccccc/ })).toBeTruthy()
    expect(await brd.find({ text: /claude-aaaaaaaaaaaaaaaa/ })).toBeUndefined()
    expect(await brd.find({ text: /claude-bbbbbbbbbbbbbbbb/ })).toBeUndefined()
    expect(await brd.find({ text: /2 Claude sessions not seen for a while are hidden/ })).toBeTruthy()
    await brd.unmount()
    await ui.unmount()
  })
}

test('liveBoardAgents keeps everything but orchestrator rows of other Claude sessions that went quiet', () => {
  const now = 1_000_000
  const rows = [
    { run_id: 'a', via: 'claude', session: 'another session', heartbeat: now - 601 },
    { run_id: 'b', via: 'claude', session: 'another session', heartbeat: now - 599 },
    { run_id: 'c', via: 'bridge', session: 'another session', heartbeat: now - 86400, state: 'working' },
    { run_id: 'd', via: 'claude', session: 'this session', heartbeat: now - 86400 },
  ]
  const r = liveBoardAgents(rows, now)
  expect(r.shown.map(x => x.run_id)).toEqual(['b', 'c', 'd'])
  expect(r.hidden).toBe(1)
})

// Screenshot (Claude Code 2.1.345, plugin panel): the pane flickered hard while scrolling, and ModStage 0.0.20 did too.
// The panel narrows by a few columns when its scrollbar shows; a layout sized from the width then wraps differently, the
// scrollbar goes, the panel widens, and round it goes. A small swing keeps the narrower width, so both states draw the same.
test('stableCols keeps the narrower width through a scrollbar-sized swing, and follows a real resize', () => {
  expect(stableCols(0, 100)).toBe(100)       // first draw
  expect(stableCols(100, 97)).toBe(97)       // scrollbar shows: narrower
  expect(stableCols(97, 100)).toBe(97)       // scrollbar goes: stay narrow, nothing reflows
  expect(stableCols(97, 96)).toBe(96)
  expect(stableCols(96, 120)).toBe(120)      // the person widened the panel
  expect(stableCols(120, 80)).toBe(80)       // or narrowed it
  expect(stableCols(80, NaN)).toBe(80)       // no width reported: keep the last
})

for (const surface of ['desktop', 'terminal'] as const) {
  test(`the Debug pane lists the pane widths the host reported (${surface})`, async ($, on) => {
    const b: Bridge = { runs: { new00001: run('new00001') }, decided: [], session: 'sess-A', agents: AGENTS }
    fakeBridge(on, b)
    await seed($, on)
    const ui: any = await pane($, surface, 100)
    await ui.press({ key: 'pane:debug' })
    const dbg = await side($, surface, 'debug')
    expect(await dbg.find({ text: /widths reported \d+/ })).toBeTruthy()
    await dbg.unmount()
    await ui.unmount()
  })
}

test('the main pane keeps its layout width when the scrollbar comes and goes (100 → 97 → 100 columns)', async ($, on) => {
  const b: Bridge = { runs: { new00001: run('new00001') }, decided: [], session: 'sess-A', agents: AGENTS }
  fakeBridge(on, b)
  await seed($, on)
  const at = async (cols: number) => {
    const ui: any = await $.ui.mount({ plugin: 'modstage', surface: 'desktop', component: 'Pane', requestId: 'modstage', props: { bodyColumns: cols } as any, viewport: { columns: cols + 10, rows: 80 } })
    const widths = ((await ui.findAll({ type: 'Svg' })) as any[]).map(x => x.props.width).join(',')
    await ui.unmount()
    return widths
  }
  await at(100)
  const narrow = await at(97)
  expect(await at(100)).toBe(narrow)
})

test('the room left at the end of the pane grows with what is open, and has a ceiling', () => {
  expect(endPadRows({ sections: 0, launcher: false, stream: false })).toBe(10)
  expect(endPadRows({ sections: 0, launcher: true, stream: true })).toBe(22)
  expect(endPadRows({ sections: 3, launcher: true, stream: true })).toBe(40)
  expect(endPadRows({ sections: 30, launcher: true, stream: true })).toBe(60)
})

for (const surface of ['desktop', 'terminal'] as const) {
  test(`the pane ends with room to scroll past its last row, less when the launcher or stream is hidden (${surface})`, async ($, on) => {
    const b: Bridge = { runs: { new00001: run('new00001') }, decided: [], session: 'sess-A', agents: AGENTS }
    fakeBridge(on, b)
    await seed($, on)
    const ui: any = await pane($, surface, 100)
    const rows = async () => Number((await ui.find({ key: 'end-pad' }))?.props?.height)
    expect(await rows()).toBe(22)
    await ui.press({ key: 'blk:launcher' })
    expect(await rows()).toBe(14)
    await ui.press({ key: 'blk:stream' })
    expect(await rows()).toBe(10)
    await ui.unmount()
  })
}
