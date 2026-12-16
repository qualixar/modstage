import { expect, mock, test } from 'claude-code/testing'
import { fakeBridge } from './fake-bridge.ts'
import type { Bridge } from './fake-bridge.ts'
import { startDescription } from '../hooks/register.tsx'

// 0.1.0 added bridge engines `claude` (headless claude -p) and `qoder` (qodercli -p). In Claude Code the id `claude`
// already names this session's own subagents (claude:<agentId> tabs). Qoder cannot prompt in ask mode;
// headless claude asks through ModStage (--permission-prompt-tool), so its requests wait in Needs you (issue #23).

const out = (res: any) => String(res?.result ?? res?.text ?? res?.deny ?? '')
const usage = { input: 0, cached: 0, output: 0, reasoning: 0, context_used: 0, context_window: null, cost_usd: null }

test('stage_start says claude asks through Needs you and qoder cannot ask, both apart from the Agent tool', () => {
  const d = startDescription(['codex', 'claude', 'qoder'])
  expect(d).toContain('claude here is its headless print CLI (claude -p)')
  expect(d).toContain("separate process from this session's own subagents (the Agent tool)")
  expect(d).toContain('waits for the user in Needs you')
  expect(d).toContain('qoder here is its headless print CLI')
  expect(d).toContain('use "auto" when it must edit files or run commands')
  expect(startDescription(['codex'])).not.toContain('headless print CLI')
})

test('starting the claude engine in ask mode says it asks the user', async ($, on) => {
  const b: Bridge = { runs: {}, decided: [], session: 'sess-A' }
  fakeBridge(on, b)
  on('ui.open', () => ({ value: undefined }))
  const text = out(await $.tool.call({ tool: 'mcp__modstage__stage_start', engine: 'claude', prompt: 'x' } as any))
  expect(text).toContain('asks the user before risky actions')
  expect(text).not.toContain('headless, cannot ask')
  expect(b.started?.[0]?.engine).toBe('claude')
})

for (const surface of ['desktop', 'terminal'] as const) {
  test(`a bridge run of the claude engine opens its own tab from the band, not a subagent tab (${surface})`, async ($, on) => {
    const r = { id: 'cc000001', engine: 'claude', model: 'opus', label: 'headless', cwd: '/home/test', status: 'running',
      activity: 'working', elapsed_s: 1, usage, error: null, owner: 'sess-A', pending: [],
      events_log: [{ seq: 1, kind: 'message', text: 'headless claude says hello' }] }
    // the run stage_start returns (new00001) is selected first; pressing the claude chip must move the pane to cc000001
    const codex = { ...r, id: 'new00001', engine: 'codex', label: 'codex', events_log: [{ seq: 1, kind: 'message', text: 'codex run text' }] }
    const b: Bridge = { runs: { cc000001: r, new00001: codex }, decided: [], session: 'sess-A' }
    fakeBridge(on, b)
    on('ui.open', () => ({ value: undefined }))
    await $.tool.call({ tool: 'mcp__modstage__stage_start', engine: 'codex', prompt: 'x' } as any)  // its poll fills the band
    const ui: any = await $.ui.mount({ plugin: 'modstage', surface, component: 'AbovePrompt',
      props: { hasSurvey: false } as any, viewport: { columns: 200, rows: 3 } })
    expect(await ui.find({ key: 'band:cc000001' })).toBeTruthy()
    await ui.press({ key: 'bandbtn:cc000001' })
    await ui.unmount()
    // the pane now shows that run's own feed (a claude:<id> subagent tab would be empty)
    const pane: any = await $.ui.mount({ plugin: 'modstage', surface, component: 'Pane', requestId: 'modstage',
      props: {} as any, viewport: { columns: 200, rows: 44 } })
    expect(await pane.find({ text: /headless claude says hello/ })).toBeTruthy()
    expect(await pane.find({ text: /codex run text/ })).toBeUndefined()
    await pane.unmount()
  })
}

test('the claude CLI qodercli is pointed at its engine id', async ($, on) => {
  on('tool.call', { tool: 'Bash' }, () => ({ result: { stdout: '', stderr: '', interrupted: false } }) as any)
  const res: any = await $.tool.call({ tool: 'Bash', command: 'qodercli -p "fix it"' } as any)
  expect(out(res)).toContain('engine "qoder"')
  const agy: any = await $.tool.call({ tool: 'Bash', command: 'agy -p "research"' } as any)
  expect(out(agy)).toContain('engine "antigravity"')
})

// A Claude the bridge started (headless claude engine) carries MODSTAGE_RUN_TOKEN. Its copy of this mod must not start
// a bridge or offer stage_* tools: runs it started would belong to that child session and never reach the user's panel.
test('a Claude that ModStage started registers no stage tools and starts no bridge', async ($, on) => {
  mock.env(on, { HOME: '/home/test', MODSTAGE_RUN_TOKEN: 'run-token' })
  const registered: string[] = []
  let processes = 0
  on('fs.read', async () => ({ value: 'tok' }))
  on('process.run', async () => { processes += 1; return { value: { exitCode: 0, stdout: '', stderr: '' } } })
  on('tool.register', async (_$: any, e: any) => { registered.push(String(e.name)); return { value: undefined } })
  on('command.register', async () => ({ value: undefined }))
  on('session.start', async (_$: any, e: any) => ({ cwd: e.cwd }))
  on('http.fetch', async () => ({ value: { status: 200, ok: true, headers: {}, text: '{}' } }))
  await $.session.start({ cwd: '/home/test/demo', surface: null, isInteractive: false })
  expect(registered.filter(n => n.startsWith('stage_'))).toEqual([])
  expect(processes).toBe(0)
})

test('a Claude that ModStage started is told not to launch agents itself', async ($, on) => {
  mock.env(on, { HOME: '/home/test', MODSTAGE_RUN_TOKEN: 'run-token' })
  let ran = false
  on('tool.call', { tool: 'Bash' }, () => { ran = true; return { result: { stdout: '', stderr: '', interrupted: false } } as any })
  const res: any = await $.tool.call({ tool: 'Bash', command: 'codex exec "hi"' } as any)
  expect(ran).toBe(false)
  expect(out(res)).toContain('you are an agent ModStage started')
  expect(out(res)).not.toContain('stage_start')
})
