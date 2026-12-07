import { test, expect } from 'claude-code/testing'
import { fakeBridge, type Bridge } from './fake-bridge'

const out = (r: any) => JSON.stringify(r)

test('a bridge that died mid-session is started again and the call goes through', async ($, on) => {
  const b: Bridge = { runs: {}, decided: [], session: 'sess-A', down: true }
  fakeBridge(on, b)
  const launched: string[] = []
  on('process.run', async (_$: any, e: any) => {
    launched.push(String(e.argv?.[0] ?? ''))
    b.down = false                                   // the launcher brought the bridge back
    return { value: { exitCode: 0, stdout: '', stderr: '' } }
  })
  const res = out(await $.tool.call({ tool: 'mcp__modstage__stage_board' } as any))
  expect(launched.length).toBe(1)
  expect(launched[0]).toContain('bridge/bridge.sh')
  expect(res).toContain('codex')
  expect(res).not.toContain('ECONNREFUSED')
})

test('a bridge that will not start is tried once, then the call fails plainly', async ($, on) => {
  const b: Bridge = { runs: {}, decided: [], session: 'sess-B', down: true }
  fakeBridge(on, b)
  let tries = 0
  on('process.run', async () => {
    tries += 1
    return { value: { exitCode: 1, stdout: '', stderr: 'modstage bridge did not start' } }
  })
  const first = out(await $.tool.call({ tool: 'mcp__modstage__stage_board' } as any))
  const second = out(await $.tool.call({ tool: 'mcp__modstage__stage_board' } as any))
  expect(tries).toBe(1)                              // the second call inside 30 s does not relaunch
  expect(first).toContain('bridge')
  expect(second).toContain('bridge')
})
