import { expect, test } from 'claude-code/testing'
// Open did nothing for a person whose ModStage tab sat behind a file (2 Jan 2027): opening an open pane does not raise it.
import { fakeBridge } from './fake-bridge.ts'
import type { Bridge } from './fake-bridge.ts'

const text = (t: string) => ({ value: { content: [{ type: 'text', text: t }], isError: false } })
const bridge = (): Bridge => ({ runs: {}, decided: [], session: 'sess-A' })
const mountBand = ($: any) => $.ui.mount({ plugin: 'modstage', surface: 'desktop', component: 'AbovePrompt',
  props: { hasSurvey: false } as any, viewport: { columns: 110, rows: 3 } })

test('Open shows the full panel in the desktop app, brings its pane forward, and reuses the tab it has', async ($, on) => {
  fakeBridge(on, bridge())
  const calls: string[] = []
  let tabs: unknown[] = []
  on('mcp.call', (_$: any, e: any) => {
    calls.push(`${e.server}.${e.tool}`)
    if (e.tool === 'tabs_context') return text(JSON.stringify({ browserOpen: tabs.length > 0, tabs }) + '\nThe pane is hidden.')
    if (e.tool === 'preview_start') tabs = [{ tabId: 'tab-7', origin: 'http://127.0.0.1:5555', isActive: false }]
    return text('ok')
  })
  let panes = 0
  on('ui.open', () => { panes += 1; return { value: { isPlaced: true } } })
  const band: any = await mountBand($)
  await band.press({ key: 'stage-open-btn' })
  expect(calls).toEqual(['Claude_Browser.tabs_context', 'Claude_Browser.preview_start', 'ccd_view.show_pane'])
  calls.length = 0
  await band.press({ key: 'stage-open-btn' })
  expect(calls).toEqual(['Claude_Browser.tabs_context', 'Claude_Browser.tabs_select', 'ccd_view.show_pane'])
  expect(panes).toBe(0)
  await band.unmount()
})

test('without the desktop app, Open closes and opens our own pane, so a covered tab comes forward', async ($, on) => {
  fakeBridge(on, bridge())
  on('mcp.call', () => { throw new Error('no such server') })
  const seen: string[] = []
  on('ui.close', () => { seen.push('close'); return { value: undefined } })
  on('ui.open', (_$: any, e: any) => { seen.push(`open focus=${e.focus}`); return { value: { isPlaced: true } } })
  const band: any = await mountBand($)
  await band.press({ key: 'stage-open-btn' })
  expect(seen).toEqual(['close', 'open focus=true'])
  await band.unmount()
})
