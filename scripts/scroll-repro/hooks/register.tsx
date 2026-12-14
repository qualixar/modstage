// A mod with nothing but a tall pane, to tell a host scroll bug from a ModStage one. Type /scrolltest to open it.
// Mode A: text rows only. "Add pictures" puts a row of 64 px pictures at the top. "Add text boxes" puts two text
// boxes and a few buttons near the top, as picking an agent does in ModStage. No timers, no polling, no scroll hooks.
import { atom, read, update } from 'claude-code'
import type { Register } from 'claude-code'

const PANE = 'scrolltest'
const pics = atom({ plugin: 'scrolltest', key: 'pics' } as const, false)
const boxes = atom({ plugin: 'scrolltest', key: 'boxes' } as const, false)
let draws = 0

const face = (c: string) => `<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64"><rect x="2" y="2" width="60" height="60" rx="16" fill="none" stroke="${c}" stroke-width="2"/><circle cx="32" cy="32" r="14" fill="${c}"/></svg>`

export const register: Register = on => {
  // opens by itself in every new session, so it needs no command
  on('session.start', async ($, e, next) => {
    await $.ui.open({ id: PANE, title: 'Scroll test' }).catch(() => undefined)
    return next(e)
  })
  on('command.run', { command: 'scrolltest' }, async $ => {
    await $.ui.open({ id: PANE, title: 'Scroll test' })
    return { text: 'Scroll test opened.' }
  })
  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    draws += 1
    const { Box, Text, Button, Svg, Input } = $.ui.resolve(e) as any
    const p = (await read($, pics)) as boolean
    const b = (await read($, boxes)) as boolean
    const rows = Array.from({ length: 120 }, (_, i) => <Text key={`r${i}`}>row {i + 1} of 120 · scroll to the last row</Text>)
    return (
      <Box flexDirection="column" rowGap={1}>
        <Text bold>Scroll test · draws {draws} · pictures {String(p)} · text boxes {String(b)}</Text>
        <Box flexDirection="row" columnGap={1}>
          <Button key="pics" label={p ? 'Remove pictures' : 'Add pictures'} onPress={() => void update($, pics, v => !v)} />
          <Button key="boxes" label={b ? 'Remove text boxes' : 'Add text boxes'} onPress={() => void update($, boxes, v => !v)} />
        </Box>
        {p && Svg ? (
          <Box key="faces" flexDirection="row" flexWrap="wrap" columnGap={2}>
            {['#7AA2F7', '#E0AF68', '#C28AE9', '#5FD38D', '#F7768E', '#6A9CF8'].map(c => <Svg key={c} source={face(c)} alt="dot" width={64} height={64} />)}
          </Box>
        ) : null}
        {b && Input ? (
          <Box key="form" flexDirection="column" rowGap={1}>
            <Input key="t1" rows={1} placeholder="first text box" submitLabel="Go" onSubmit={() => undefined} />
            <Input key="t2" rows={1} placeholder="second text box" submitLabel="Go" onSubmit={() => undefined} />
            <Box flexDirection="row" columnGap={1}><Button key="x1" label="One" onPress={() => undefined} /><Button key="x2" label="Two" onPress={() => undefined} /></Box>
          </Box>
        ) : null}
        {rows}
        <Text key="last" bold>LAST ROW: if you can read this, the pane scrolled to its end.</Text>
      </Box>
    )
  })
}
