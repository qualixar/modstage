import { expect, test } from 'claude-code/testing'
test('the pane draws its rows and toggles pictures and boxes', async ($, on) => {
  on('ui.open', () => ({ value: undefined }))
  const ui: any = await $.ui.mount({ plugin: 'scrolltest', surface: 'desktop', component: 'Pane', requestId: 'scrolltest', props: {} as any, viewport: { columns: 100, rows: 40 } })
  expect(await ui.find({ text: /LAST ROW/ })).toBeTruthy()
  await ui.press({ key: 'boxes' })
  expect(await ui.find({ key: 't1' })).toBeTruthy()
  await ui.press({ key: 'pics' })
  expect(await ui.find({ text: /pictures true/ })).toBeTruthy()
  await ui.unmount()
})
