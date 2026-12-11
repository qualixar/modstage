import { expect, test } from 'claude-code/testing'
import { kpiCounts } from '../antigravity/ui-src/kpi.ts'
import type { Classed } from '../antigravity/ui-src/kpi.ts'

const c = (kind: Classed['kind'], o: Partial<Classed> = {}): Classed => ({ isWorking: kind === 'live', isNeedsYou: kind === 'needs_you', kind, ...o })

test('Antigravity tiles: every run that is not working or waiting is counted as finished, ready and failed included', () => {
  const k = kpiCounts([c('live'), c('open'), c('completed'), c('error'), c('needs_you')], [c('live'), c('completed')])
  expect(k.working).toBe(2)
  expect(k.cliWorking).toBe(1)
  expect(k.subWorking).toBe(1)
  expect(k.needsYou).toBe(1)
  expect(k.finished).toBe(4)       // ready, completed, failed, and the finished subagent
  expect(k.cliFinished).toBe(3)
  expect(k.subFinished).toBe(1)
  expect(k.cliReady).toBe(1)
  expect(k.failed).toBe(1)
  // every run is in exactly one tile
  expect(k.working + k.needsYou + k.finished).toBe(7)
})

test('Antigravity tiles: no runs, no numbers', () => {
  expect(kpiCounts([], [])).toEqual({ working: 0, cliWorking: 0, subWorking: 0, needsYou: 0, finished: 0, cliFinished: 0, subFinished: 0, cliReady: 0, failed: 0 })
})
