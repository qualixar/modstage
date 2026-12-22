import { expect, test } from 'claude-code/testing'
import { complete, drawInbox } from '../hooks/ui/native.tsx'
import { fakeBridge, runWith, userSays, type Bridge } from './fake-bridge.ts'

// An agent's question reaches the person as a question: choices to press, never an approval to allow.
const Q = { id: 'q0', run_id: 'r1', engine: 'muse', kind: 'question', title: 'Which colour?', detail: '', warning: '', asked_at: 1, questions: [
  { id: 'c', header: 'Colour', text: 'Which colour?', options: [{ label: 'Red', value: 'red' }, { label: 'Blue', value: 'blue' }], multi: false, free: false, type: 'text', required: true },
  { id: 'n', header: 'Note', text: 'Anything else?', options: [], multi: false, free: true, type: 'text', required: false }] }

for (const surface of ['desktop', 'terminal'] as const) {
  test(`choices are buttons, and Send answer appears once every needed question has one (${surface})`, async ($, on) => {
    let picks: Record<string, string[]> = {}
    const acts: any[] = []
    on('ui.render', { component: 'Pane', requestId: 'ask' } as any, async ($$: any, e: any) => {
      const el = $$.ui.resolve(e)
      return <el.Box flexDirection="column">{drawInbox(el, [Q] as any, {}, a => acts.push(a), {}, {}, undefined, { q0: picks })}</el.Box>
    })
    const ui: any = await $.ui.mount({ plugin: 'modstage', surface, component: 'Pane', requestId: 'ask', props: {} as any, viewport: { columns: 120, rows: 30 } })
    expect(await ui.find({ text: /Send answer/ })).toBeUndefined()
    expect(await ui.find({ text: 'Allow' })).toBeUndefined()
    await ui.press({ key: 'pick:q0:c:blue', plugin: 'test' })
    expect(acts[0]).toEqual({ type: 'pick', runId: 'r1', approvalId: 'q0', question: 'c', value: 'blue', multi: false })
    picks = { c: ['blue'] }
    await ui.redraw()
    await ui.press({ key: 'answer:q0', plugin: 'test' })
    expect(acts[1]).toEqual({ type: 'answer', runId: 'r1', approvalId: 'q0', answers: { c: ['blue'] } })
    await ui.press({ key: 'skip:q0', plugin: 'test' })
    expect(acts[2]).toMatchObject({ type: 'decide', choice: 'deny' })
    expect(complete(Q as any, {})).toBeUndefined()
    await ui.unmount()
  })
}

test('Claude cannot answer a question for the person, even when they said "allow it"', async ($, on) => {
  const b: Bridge = { runs: { r1: runWith([Q]) }, decided: [], session: 'sess-A' }
  fakeBridge(on, b)
  await userSays($, 'allow it')
  const out = await $.tool.call({ tool: 'mcp__modstage__stage_decide', run_id: 'r1', choice: 'allow' } as any)
  expect(JSON.stringify(out)).toContain('question, not an approval')
  expect(b.decided).toEqual([])
})

test('stage_commands lists and searches, stage_status says how many there are', async ($, on) => {
  const b: Bridge = { runs: { r1: { ...runWith([]), commands: 2, command_list: [{ name: 'compact', description: 'Shorten', hint: '' }, { name: 'review', description: 'Review', hint: 'what' }] } }, decided: [], session: 'sess-A' }
  fakeBridge(on, b)
  const all = JSON.stringify(await $.tool.call({ tool: 'mcp__modstage__stage_commands', run_id: 'r1' } as any))
  expect(all).toContain('/compact')
  expect(all).toContain('/review <what>')
  const some = JSON.stringify(await $.tool.call({ tool: 'mcp__modstage__stage_commands', run_id: 'r1', search: 'rev' } as any))
  expect(some).not.toContain('/compact')
  expect(JSON.stringify(await $.tool.call({ tool: 'mcp__modstage__stage_status', run_id: 'r1' } as any))).toContain('2 slash commands')
})
