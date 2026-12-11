import { expect, test } from 'claude-code/testing'
import { kpiCounts } from '../antigravity/ui-src/kpi.ts'
import { classifyRun } from '../antigravity/ui-src/classify.ts'

// Runs as the bridge sends them, classified by the panel's own classifyRun (never hand-built classifications).
const run = (status: string, o: Record<string, unknown> = {}) => ({ id: status, status, usage: {}, pending: [], ...o }) as any
const classed = (r: any) => ({ ...classifyRun(r), status: r.status })

test('Antigravity tiles: working, needs you, finished (done, ready, paused, failed) from real classifications', () => {
  const cli = [
    run('running'),
    run('running', { pending: [{ id: 'p1' }] }),
    run('idle'),                              // turn done, ready for the next message
    run('interrupted'),                       // stopped by the person: paused, ready to reply
    run('error'),                             // failed
    run('done'),
    run('error', { archived: true }),         // failed, then moved to Completed
  ].map(classed)
  const subs = [
    run('done', { source: 'antigravity_subagent' }),
    run('error', { source: 'antigravity_subagent' }),   // a killed subagent
    run('running', { source: 'antigravity_subagent' }),
  ].map(classed)
  const k = kpiCounts(cli, subs)
  expect(k.working).toBe(3)
  expect(k.cliWorking).toBe(2)
  expect(k.subWorking).toBe(1)
  expect(k.needsYou).toBe(1)
  expect(k.cliFinished).toBe(5)
  expect(k.subFinished).toBe(2)
  expect(k.finished).toBe(7)
  expect(k.cliReady).toBe(2)    // idle and paused: both are "ready to reply"
  expect(k.failed).toBe(3)      // the live error, the archived error and the killed subagent
})

test('Antigravity tiles: no runs, no numbers', () => {
  expect(kpiCounts([], [])).toEqual({ working: 0, cliWorking: 0, subWorking: 0, needsYou: 0, finished: 0, cliFinished: 0, subFinished: 0, cliReady: 0, failed: 0 })
})
