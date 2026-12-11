import { expect, mock, test } from 'claude-code/testing'
import { launcherView } from './start-pane.ts'

const AGENTS = [
  { id: 'codex', name: 'Codex', installed: true, version: '1', steer: 'native', color: '#7AA2F7', command: 'codex', note: '',
    takes_model: true, default_model: 'gpt-6.1-sol', models: [{ id: 'gpt-6.1-sol', label: 'GPT-6.1-Sol' }, { id: 'gpt-6-luna', label: 'GPT-6-Luna' }] },
  { id: 'grok', name: 'Grok', installed: true, version: '1', steer: 'queue', color: '#E0AF68', command: 'grok', note: '' },
  { id: 'kimi', name: 'Kimi', installed: false, version: '', steer: 'queue', color: '#9CA3AF', command: 'kimi', note: '', install: 'see https://github.com/MoonshotAI/kimi-cli' },
]

// Stand in for the bridge: the test's hooks sit beneath the plugin, so they answer its fetches.
function fakeBridge(on: any, posted: any[], spawned: any[] = [], sent: any[] = []) {
  on('agent.spawn', async (_$: any, e: any) => { spawned.push(e); return { agentId: 'cl001', model: e.model ?? 'inherit' } })
  on('session.send', async (_$: any, e: any) => { sent.push(e); return { value: { isSent: true } } })
  on('fs.read', async () => ({ value: 'test-token' }))
  on('session.cwd', async () => ({ value: '/home/test/project' }))
  on('session.id', async () => ({ value: 'sess-L' }))  // a real session has an id; without one a start is refused
  on('ui.toast', async (_$: any, e: any) => { (globalThis as any).toasts = [...((globalThis as any).toasts ?? []), e.text]; return { value: undefined } })
  on('http.fetch', async (_$: any, e: any) => {
    const path = new URL(e.url).pathname
    const body = e.init?.body ? JSON.parse(e.init.body) : null
    if (e.init?.method === 'POST' && path === '/runs') posted.push(body)
    const answer = path === '/agents' ? { agents: AGENTS }
      : path === '/runs' && e.init?.method === 'POST' ? { id: 'run00001', autonomy: 'ask' }
      : path === '/runs' ? { runs: [] }
      : path === '/inbox' ? { pending: [] }
      : { events: [], next_seq: 0 }
    return { value: { status: 200, ok: true, headers: {}, text: JSON.stringify(answer) } }
  })
}

// Every installed agent is a button from the first draw. One click opens its task box; Start
// launches it in ask mode; clicking the agent again closes the box.
for (const surface of ['desktop', 'terminal'] as const) {
  test(`one-click start from the panel on ${surface}`, async ($, on) => {
    mock.env(on, { HOME: '/home/test' })
    const posted: any[] = []
    fakeBridge(on, posted)
    const listed: any = await $.tool.call({ tool: 'mcp__modstage__stage_agents' } as any)
    expect(String(listed.result ?? listed.text)).toContain('kimi · Kimi · NOT installed. Install it: see https://github.com/MoonshotAI/kimi-cli')
    const ui: any = await launcherView($, await $.ui.mount({
      plugin: 'modstage', surface, component: 'Pane', requestId: 'modstage',
      props: {} as any, viewport: { columns: 110, rows: 40 },
    }), surface)
    expect(await ui.find({ key: 'pick:codex' })).toBeDefined()
    expect(await ui.find({ key: 'pick:grok' })).toBeDefined()
    expect(await ui.find({ key: 'pick:kimi' })).toBeDefined()  // a missing CLI is a button too, so a click is never dead
    expect(await ui.find({ key: 'missing:kimi' })).toBeUndefined()
    expect(await ui.find({ key: 'launch-task:codex' })).toBeUndefined()

    await ui.press({ key: 'pick:codex' })
    expect(await ui.find({ key: 'launch-task:codex' })).toBeDefined()
    // picking an agent must not take the keyboard: a focused field pins the desktop pane's scroll to it (recording: picking
    // Hermes, Claude or MiniMax and the pane flickered and would not scroll down)
    expect(Boolean((await ui.find({ key: 'launch-task:codex' })).props.autoFocus)).toBe(surface === 'terminal')   // the terminal has no pane to scroll
    await ui.press({ key: 'model:gpt-6-luna' })

    await ui.input({ key: 'launch-task:codex', text: 'write tests' })
    expect(posted).toHaveLength(1)
    expect(posted[0].engine).toBe('codex')
    expect(posted[0].autonomy).toBe('ask')
    expect(posted[0].cwd).toBe('/home/test/project')
    expect(posted[0].model).toBe('gpt-6-luna')
    expect(await ui.find({ key: 'launch-task:codex' })).toBeUndefined()

    await ui.press({ key: 'pick:grok' })
    expect(await ui.find({ key: 'launch-task:grok' })).toBeDefined()
    await ui.press({ key: 'pick:grok' })
    expect(await ui.find({ key: 'launch-task:grok' })).toBeUndefined()

    // A CLI that is not installed answers the click with how to install it, and offers no task box.
    await ui.press({ key: 'pick:kimi' })
    expect(await ui.find({ key: 'missing:kimi' })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /Kimi is not installed/ })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /Install it: see https:\/\/github.com\/MoonshotAI\/kimi-cli/ })).toBeDefined()
    expect(await ui.find({ key: 'launch-task:kimi' })).toBeUndefined()
    await ui.press({ key: 'missing-close' })
    expect(await ui.find({ key: 'missing:kimi' })).toBeUndefined()
    await ui.unmount()
  })

  // Claude is a button too: it spawns a Claude Code subagent through the mod API, on the model
  // picked, and its tab takes messages (SendMessage's route).
  test(`Claude subagent from the panel on ${surface}`, async ($, on) => {
    mock.env(on, { HOME: '/home/test' })
    const posted: any[] = [], spawned: any[] = [], sent: any[] = []
    ;(globalThis as any).toasts = []
    fakeBridge(on, posted, spawned, sent)
    await $.tool.call({ tool: 'mcp__modstage__stage_agents' } as any)
    const ui: any = await launcherView($, await $.ui.mount({
      plugin: 'modstage', surface, component: 'Pane', requestId: 'modstage',
      props: {} as any, viewport: { columns: 110, rows: 40 },
    }), surface)
    await ui.press({ key: 'pick:claude' })
    await ui.press({ key: 'model:haiku' })
    await ui.input({ key: 'launch-task:claude', text: 'list the TODOs in this repo' })
    expect(posted).toHaveLength(0)
    expect(spawned).toHaveLength(1)
    expect(spawned[0].model).toBe('haiku')
    expect(spawned[0].cwd).toBe('/home/test/project')
    // agentId is set by the engine alone, so a faked spawn starts none: the panel must say so
    // rather than open a tab it cannot message. The live check covers a real spawn's tab.
    expect(((globalThis as any).toasts ?? []).some((t: string) => /did not start a subagent/.test(t))).toBe(true)
    expect(await ui.find({ key: 'say:claude:undefined' })).toBeUndefined()
    await ui.unmount()
  })
}

test('on the desktop every agent is a robot over a button with its name, and nothing in the card is framed', async ($, on) => {
  mock.env(on, { HOME: '/home/test' })
  const posted: any[] = []
  fakeBridge(on, posted)
  await $.tool.call({ tool: 'mcp__modstage__stage_agents' } as any)
  const ui: any = await $.ui.mount({ plugin: 'modstage', surface: 'desktop', component: 'Pane', requestId: 'modstage', props: {} as any, viewport: { columns: 120, rows: 40 } })
  const alts = ((await ui.findAll({ type: 'Svg' })) as any[]).map(x => x.props.alt as string)
  for (const name of ['Codex', 'Grok']) expect(alts).toContain(name)
  expect(alts).toContain('Kimi, not installed')
  expect(alts.some(a => /^Start an agent/.test(a))).toBe(true)          // the card's title row
  for (const x of (await ui.findAll({ type: 'Svg' })) as any[]) expect(x.props.isInteractive).toBeUndefined()
  expect(await ui.find({ key: 'pick:codex' })).toBeTruthy()
  await ui.unmount()
})

// Recording (desktop): after picking any agent the main pane flickered while scrolling and would not reach the task box,
// so no agent could be started or chatted with. The side tabs (Telemetry, Board) always scrolled well: on the desktop a
// pick now opens its form in a tab of its own, at the top, and the main pane keeps no text box for it.
test('on the desktop, picking an agent opens its task form in a Start tab; Start launches it and closes the tab', async ($, on) => {
  mock.env(on, { HOME: '/home/test' })
  const posted: any[] = []
  fakeBridge(on, posted)
  const opened: any[] = []; const closed: any[] = []
  on('ui.open', async (_$: any, e: any) => { opened.push(e); return { value: undefined } })
  on('ui.close', async (_$: any, e: any) => { closed.push(e); return { value: undefined } })
  await $.tool.call({ tool: 'mcp__modstage__stage_agents' } as any)
  const ui: any = await $.ui.mount({ plugin: 'modstage', surface: 'desktop', component: 'Pane', requestId: 'modstage', props: {} as any, viewport: { columns: 110, rows: 40 } })
  await ui.press({ key: 'pick:codex' })
  expect(await ui.find({ key: 'launch-task:codex' })).toBeUndefined()      // no text box in the main pane
  expect(opened.map(o => o.id)).toContain('modstage-start')
  const start: any = await $.ui.mount({ plugin: 'modstage', surface: 'desktop', component: 'Pane', requestId: 'modstage-start', props: {} as any, viewport: { columns: 110, rows: 40 } })
  expect(await start.find({ key: 'pick:grok' })).toBeUndefined()           // the form only, no second picker
  await start.press({ key: 'model:gpt-6-luna' })
  await start.input({ key: 'launch-task:codex', text: 'write tests' })
  expect(posted).toHaveLength(1)
  expect(posted[0]).toMatchObject({ engine: 'codex', model: 'gpt-6-luna', autonomy: 'ask' })
  expect(closed.map(c => c.id)).toContain('modstage-start')
  await start.unmount()
  await ui.unmount()
})

test('on the desktop, Cancel in the Start tab drops the pick and closes the tab', async ($, on) => {
  mock.env(on, { HOME: '/home/test' })
  fakeBridge(on, [])
  const closed: any[] = []
  on('ui.open', async () => ({ value: undefined }))
  on('ui.close', async (_$: any, e: any) => { closed.push(e); return { value: undefined } })
  await $.tool.call({ tool: 'mcp__modstage__stage_agents' } as any)
  const ui: any = await $.ui.mount({ plugin: 'modstage', surface: 'desktop', component: 'Pane', requestId: 'modstage', props: {} as any, viewport: { columns: 110, rows: 40 } })
  await ui.press({ key: 'pick:grok' })
  const start: any = await $.ui.mount({ plugin: 'modstage', surface: 'desktop', component: 'Pane', requestId: 'modstage-start', props: {} as any, viewport: { columns: 110, rows: 40 } })
  await start.press({ key: 'launch-cancel' })
  expect(closed.map(c => c.id)).toContain('modstage-start')
  await start.unmount()
  await ui.unmount()
})
