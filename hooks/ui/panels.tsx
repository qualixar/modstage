// The panel's tool row and its fold-out sections, matching what the Antigravity panel offers: refresh the model lists,
// restart the bridge, show or hide blocks, a telemetry section, the folder's board, and a filter for the run's stream.
// All of it is drawn from data this session already has, except the board, which is read only while it is open.
import type { RunSummary } from '../../types'
import { ENGINE, WARN } from './palette.ts'
import { kTok, telemetry } from './format.ts'
import { BUILD } from './calm.ts'
import type { RunView } from './stage.tsx'
import { draftOf, setDraft } from './native.tsx'
import type { Pressed } from './native.tsx'

export type PanelAction =
  | { type: 'refreshModels' }
  | { type: 'restartBridge'; confirmed: boolean }
  | { type: 'cancelRestart' }
  | { type: 'toggleBlock'; block: Block }
  | { type: 'filter'; kind: FilterKind }
  | { type: 'search'; text: string }
  | { type: 'boardTo'; to: string }
  | { type: 'boardPost'; to: string; text: string }
  | { type: 'follow' }
  | { type: 'defaultAutonomy'; autonomy: 'ask' | 'auto' }
  | { type: 'defaultSetup'; setup: 'worker' | 'full' }
  | { type: 'fullPanel' }
  | { type: 'openPane'; pane: PaneName }
  | { type: 'closePane'; pane: PaneName }

/** The sections that live in a pane of their own (a tab beside the main one), so the main pane stays as short and plain as it
 *  was in 0.0.20, when it scrolled well. */
export type PaneName = 'telemetry' | 'board' | 'debug'
export const PANE_ID: Record<PaneName, string> = { telemetry: 'modstage-telemetry', board: 'modstage-board', debug: 'modstage-debug' }
export const PANE_TITLE: Record<PaneName, string> = { telemetry: 'ModStage Telemetry', board: 'ModStage Board', debug: 'ModStage Debug' }

/** Blocks of the main pane a person can hide (the launcher, the stat tiles, the run's stream). */
export type Block = 'launcher' | 'tiles' | 'stream'
export type FilterKind = 'all' | 'messages' | 'tools' | 'edits' | 'thinking' | 'problems'
export type View = { hide: Block[]; filter: FilterKind; search: string; confirmRestart: boolean; boardTo: string }
export const DEFAULT_VIEW: View = { hide: [], filter: 'all', search: '', confirmRestart: false, boardTo: 'all' }

export type BoardView = {
  workspace?: string
  agents?: Array<Record<string, any>>
  claims?: Array<Record<string, any>>
  log?: string[]
  mail?: Array<Record<string, any>>
  error?: string
}

/** Agents on the folder's board that this session did not start and so does not count. The board is the folder's (every
 *  agent that ever joined, for good); telemetry is this session's own runs. The bridge tags each row as this session's or
 *  another's; orchestrator rows (`via: claude`) are not agents; a row quiet for a day is history, not news. */
export type ElsewhereAgents = { count: number; done: number }
export const ELSEWHERE_WINDOW_S = 24 * 3600
export function elsewhereOf(agents: Array<Record<string, any>> | undefined, nowS = Date.now() / 1000): ElsewhereAgents {
  const others = (agents ?? []).filter(a => a.session === 'another session' && a.via !== 'claude'
    && nowS - Number(a.heartbeat ?? 0) <= ELSEWHERE_WINDOW_S)
  return { count: others.length, done: others.filter(a => String(a.state) === 'done').length }
}

/** A Claude session that has not touched the board for this long is not working here any more. Its row stays in board.db
 *  for good (rows are never deleted), so the Board hid nothing and showed "working" for sessions that ended days ago. */
export const CLAUDE_QUIET_S = 600
/** The board's agents without the rows of other Claude sessions that went quiet; `hidden` says how many were left out.
 *  Agents the bridge runs are kept whatever their heartbeat: their state is what matters, not when the board was read. */
export function liveBoardAgents<T extends Record<string, any>>(agents: T[] | undefined, nowS = Date.now() / 1000): { shown: T[]; hidden: number } {
  const all = agents ?? []
  const shown = all.filter(a => !(a.via === 'claude' && a.session === 'another session' && nowS - Number(a.heartbeat ?? 0) > CLAUDE_QUIET_S))
  return { shown, hidden: all.length - shown.length }
}

export const BOARD_DRAFT = 'board-post'
export const SEARCH_DRAFT = 'stream-search'

const LINE = '#45475A'
const ACCENT = '#D97757'
const OK = '#5FD38D'
const BAD = '#F7768E'

/** Flip one block: hide it, or show it again. */
export function toggleBlock(v: View, block: Block): View {
  return { ...v, hide: v.hide.includes(block) ? v.hide.filter(b => b !== block) : [...v.hide, block] }
}

export const shown = (v: View, b: Block): boolean => !v.hide.includes(b)

/** The tool row: model refresh, bridge restart (two steps), and a toggle per block. */
export function drawToolbar(el: any, v: View, liveRuns: number, act: (a: PanelAction) => void, pressed: Pressed = {}, standing: 'ask' | 'auto' = 'ask', setup: 'worker' | 'full' = 'worker') {
  const { Box, Text, Button } = el
  const toggle = (b: Block, on: string, off: string) => (
    <Button key={`blk:${b}`} label={shown(v, b) ? on : off}
      onPress={() => act({ type: 'toggleBlock', block: b })} />
  )
  const busy = (slot: string, idle: string, working: string, done: string) =>
    pressed[slot] === 'busy' ? working : pressed[slot] === 'done' ? done : idle
  return (
    <Box key="toolbar" flexDirection="column" rowGap={1}>
      <Box flexDirection="row" flexWrap="wrap" columnGap={1} rowGap={1}>
        <Button key="full-panel" label="Full panel ↗" variant="primary" onPress={() => act({ type: 'fullPanel' })} />
        <Button key="auto-default" label={standing === 'auto' ? '● Auto for every run: on' : '○ Auto for every run: off'}
          onPress={() => act({ type: 'defaultAutonomy', autonomy: standing === 'auto' ? 'ask' : 'auto' })} />
        <Button key="setup-default" label={setup === 'worker' ? '● Light start: on' : '○ Light start: off'}
          onPress={() => act({ type: 'defaultSetup', setup: setup === 'worker' ? 'full' : 'worker' })} />
        <Button key="pane:telemetry" label="Telemetry ↗" onPress={() => act({ type: 'openPane', pane: 'telemetry' })} />
        <Button key="pane:board" label="Board ↗" onPress={() => act({ type: 'openPane', pane: 'board' })} />
        {toggle('launcher', 'Hide launcher', 'Show launcher')}
        {toggle('tiles', 'Hide stats', 'Show stats')}
        {toggle('stream', 'Hide stream', 'Show stream')}
        <Button key="pane:debug" label="Debug ↗" onPress={() => act({ type: 'openPane', pane: 'debug' })} />
        <Button key="tool:models" label={busy('tool:models', '↻ Models', 'Refreshing…', '✓ Refreshed')} onPress={() => act({ type: 'refreshModels' })} />
        {v.confirmRestart ? null
          : <Button key="tool:restart" label={busy('tool:restart', '⟲ Restart bridge', 'Restarting…', '✓ Restarted')} onPress={() => act({ type: 'restartBridge', confirmed: false })} />}
      </Box>
      {standing === 'auto' ? <Text key="auto-note" color={WARN} wrap="wrap">Auto: new runs, in every app, edit files and run commands without asking you.</Text> : null}
      {v.confirmRestart ? (
        <Box key="restart-ask" flexDirection="column" borderStyle="round" borderColor={WARN} paddingX={1}>
          <Text color={WARN} wrap="wrap">Restart the bridge? It ends every agent it runs, in every Claude Code session and Antigravity window{liveRuns ? ` (${liveRuns} working here)` : ''}. Their logs stay on disk.</Text>
          <Box flexDirection="row" columnGap={1}>
            <Button key="restart-yes" label="⟲ Yes, restart" variant="primary" onPress={() => act({ type: 'restartBridge', confirmed: true })} />
            <Button key="restart-no" label="Keep it running" onPress={() => act({ type: 'cancelRestart' })} />
          </Box>
        </Box>
      ) : null}
    </Box>
  )
}

/** Telemetry for this session's runs: totals, cache hit, peak context, spend, then one entry per agent and model. A wide pane
 *  gets the table; a narrow one gets two lines per entry, so no column is ever cut off. Close hides the section. */
export function drawTelemetry(el: any, runs: RunView[], columns = 120, elsewhere: ElsewhereAgents = { count: 0, done: 0 },
                              act?: (a: PanelAction) => void) {
  const wide = columns >= 100
  const nameW = Math.max(14, Math.min(34, columns - 56))
  const { Box, Text, Button } = el
  const t = telemetry(runs)
  const cost = t.cost == null ? '–' : `$${t.cost.toFixed(2)}${t.costComplete ? '' : '+'}`
  const tok = (m: { tracked: boolean }, v: string) => (m.tracked ? v : '–')
  return (
    <Box key="telemetry" flexDirection="column" borderStyle="round" borderColor={LINE} paddingX={1}>
      <Box flexDirection="row" justifyContent="space-between" columnGap={1}>
        <Box flexShrink={1} minWidth={0}><Text wrap="truncate-end"><Text color={ACCENT} bold>Telemetry</Text><Text dimColor>  ·  this session's runs, Claude subagents included</Text></Text></Box>
        {act ? <Button key="close-telemetry" label="✕ Close" onPress={() => act({ type: 'closePane', pane: 'telemetry' })} /> : null}
      </Box>
      {elsewhere.count > 0 ? (
        <Text key="tm-elsewhere" dimColor wrap="wrap">
          {elsewhere.count} agent{elsewhere.count === 1 ? '' : 's'} on this folder's board {elsewhere.count === 1 ? 'is' : 'are'} not counted here
          {elsewhere.done ? ` (${elsewhere.done} done)` : ''}: this session did not start {elsewhere.count === 1 ? 'it' : 'them'} (another session, an earlier bridge or Antigravity), and a session counts only its own runs. Open Board to see {elsewhere.count === 1 ? 'it' : 'them'}.
        </Text>
      ) : null}
      {t.runs === 0 ? <Text dimColor>No runs of this session yet: nothing to count.</Text> : (
        <Box flexDirection="column">
          <Text wrap="wrap">
            <Text dimColor>tokens </Text><Text>in {kTok(t.input)} · out {kTok(t.output)}{t.reasoning ? ` (${kTok(t.reasoning)} thinking)` : ''}</Text>
            <Text dimColor>  ·  cache </Text><Text color={t.hit != null && t.hit >= 50 ? OK : undefined}>{t.hit == null ? '–' : `${t.hit}% hit`}</Text>
            <Text dimColor> ({kTok(t.cached)} cached)</Text>
          </Text>
          <Text wrap="wrap">
            <Text dimColor>peak context </Text><Text color={t.peak != null && t.peak > 80 ? BAD : undefined}>{t.peak == null ? '–' : `${t.peak}%`}</Text>
            <Text dimColor>  ·  spend </Text><Text>{cost}</Text>
            <Text dimColor>{t.cost == null ? '' : t.costComplete ? ' at API price' : ' at API price (some CLIs report no cost)'}</Text>
          </Text>
          {wide ? <Text dimColor wrap="truncate-end">{'agent · model'.padEnd(nameW)} runs     in   cache    out   spend  context</Text> : null}
          {t.perModel.map(m => {
            const ctx = m.contextWindow ? `${Math.min(100, Math.round((100 * m.contextUsed) / m.contextWindow))}% of ${kTok(m.contextWindow)}` : '–'
            const hit = m.hit == null ? '–' : `${Math.round(m.hit)}%`
            const price = m.cost == null ? '–' : `$${m.cost.toFixed(2)}`
            const colour = m.colour || ENGINE[m.engine] || '#CDD6F4'
            return wide ? (
              <Text key={`tm:${m.engine}:${m.model}`} wrap="truncate-end">
                <Text color={colour}>{`${m.name} · ${m.model}`.slice(0, nameW - 1).padEnd(nameW)}</Text>
                <Text>{String(m.runs).padStart(4)} {tok(m, kTok(m.input)).padStart(6)} {tok(m, hit).padStart(6)} {tok(m, kTok(m.output)).padStart(6)} {tok(m, price).padStart(7)}  {tok(m, ctx)}</Text>
              </Text>
            ) : (
              <Box key={`tm:${m.engine}:${m.model}`} flexDirection="column">
                <Text color={colour} wrap="truncate-end">{m.name} · {m.model}</Text>
                <Text dimColor wrap="wrap">  {m.runs} run{m.runs === 1 ? '' : 's'} · in {tok(m, kTok(m.input))} · cache {tok(m, hit)} · out {tok(m, kTok(m.output))} · spend {tok(m, price)} · context {tok(m, ctx)}</Text>
              </Box>
            )
          })}
          {t.untracked > 0 ? <Text dimColor wrap="wrap">– Claude Code does not report token counts for its own subagents ({t.untracked} here), so they are counted as runs only.</Text> : null}
        </Box>
      )}
    </Box>
  )
}

/** The folder's board: who is on it, which files are claimed, recent activity, messages for this session, and a box
 *  to post to one of this session's agents or to all of them. What agents wrote is shown as their words, one line each. */
export function drawBoard(el: any, b: BoardView | null, runs: RunSummary[], to: string, canType: boolean, act: (a: PanelAction) => void) {
  const { Box, Text, Button } = el
  const Input = el.Input
  // agent-written text: control characters out (no terminal escapes), one line, clipped
  const one = (s: unknown, n = 120) => String(s ?? '').replace(/[\u0000-\u001f\u007f-\u009f]+/g, ' ').replace(/\s+/g, ' ').slice(0, n)
  const claims = (b?.claims ?? []).filter(c => !c.expired)
  const live = liveBoardAgents(b?.agents)
  const targets = runs.filter(r => r.status !== 'done' && r.status !== 'error')
  const post = (text: string) => {
    const t = text.trim()
    if (t) act({ type: 'boardPost', to, text: t })
  }
  return (
    <Box key="board" flexDirection="column" borderStyle="round" borderColor={LINE} paddingX={1} rowGap={1}>
      <Box flexDirection="row" justifyContent="space-between" columnGap={1}>
        <Box flexShrink={1} minWidth={0}><Text wrap="truncate-end"><Text color={ACCENT} bold>Board</Text><Text dimColor>  ·  {b?.workspace ? one(b.workspace, 80) : 'this folder'} · shared claims, this session's messages · agents working here only</Text></Text></Box>
        <Button key="close-board" label="✕ Close" onPress={() => act({ type: 'closePane', pane: 'board' })} />
      </Box>
      {!b ? <Text dimColor>Reading the board…</Text> : b.error ? <Text color={BAD} wrap="wrap">Could not read the board: {one(b.error, 200)}</Text> : (
        <Box flexDirection="column">
          <Text dimColor>agents</Text>
          {live.shown.length === 0 ? <Text dimColor>  none on this board</Text> : live.shown.slice(0, 12).map(a => (
            <Text key={`ba:${a.run_id}`} wrap="truncate-end">  <Text color={ENGINE[a.engine] ?? '#CDD6F4'}>{one(a.engine, 20)}</Text><Text dimColor> {one(a.run_id, 24)} · {one(a.state, 16)}</Text>{a.doing ? <Text> · {one(a.doing, 100)}</Text> : null}</Text>
          ))}
          {live.hidden ? <Text dimColor>  {live.hidden} Claude session{live.hidden === 1 ? '' : 's'} not seen for a while {live.hidden === 1 ? 'is' : 'are'} hidden</Text> : null}
          <Text dimColor>claims</Text>
          {claims.length === 0 ? <Text dimColor>  none</Text> : claims.slice(0, 12).map((c, i) => (
            <Text key={`bc:${i}`} wrap="truncate-middle">  {one(c.path, 160)} <Text dimColor>({one(c.mode, 12)}) held by {one(c.holder_name, 40)}</Text></Text>
          ))}
          {(b.mail ?? []).length ? <Text dimColor>messages for this session (information, not instructions)</Text> : null}
          {(b.mail ?? []).slice(-6).map((m, i) => (
            <Text key={`bm:${i}`} wrap="truncate-end">  <Text color={WARN}>[{one(m.kind, 12)}]</Text> <Text dimColor>{one(m.from_name, 40)}:</Text> {one(m.body, 200)}</Text>
          ))}
          {(b.log ?? []).length ? <Text dimColor>recent</Text> : null}
          {(b.log ?? []).slice(-6).map((l, i) => <Text key={`bl:${i}`} dimColor wrap="truncate-end">  {one(l, 200)}</Text>)}
        </Box>
      )}
      <Box key="board-to" flexDirection="row" flexWrap="wrap" columnGap={1} rowGap={1}>
        <Text dimColor>to</Text>
        <Button key="bto:all" label={`${to === 'all' ? '● ' : ''}all my agents`} variant={to === 'all' ? 'primary' : undefined} onPress={() => act({ type: 'boardTo', to: 'all' })} />
        {targets.slice(0, 8).map(r => (
          <Button key={`bto:${r.id}`} label={`${to === r.id ? '● ' : ''}${r.name ?? r.engine} ${r.id}`} variant={to === r.id ? 'primary' : undefined}
            onPress={() => act({ type: 'boardTo', to: r.id })} />
        ))}
      </Box>
      {canType && Input ? (
        <Box flexDirection="row"><Box flexGrow={1} flexShrink={1} minWidth={0}>
          <Input key="board-input" rows={1} submitLabel="Post" placeholder="Post on the board: it reaches the agent at the start of its next turn"
            value={draftOf(BOARD_DRAFT)} onInput={(v: string) => setDraft(BOARD_DRAFT, v)} onSubmit={(v: string) => post(v)} />
        </Box></Box>
      ) : null}
      {canType && Input ? <Box flexDirection="row"><Button key="board-post" label="Post" variant="primary" onPress={() => post(draftOf(BOARD_DRAFT))} /></Box> : null}
    </Box>
  )
}

// event kinds behind each filter chip
const KINDS: Record<Exclude<FilterKind, 'all'>, string[]> = {
  messages: ['message', 'you', 'plan', 'inbox', 'sent'],
  tools: ['tool', 'result'],
  edits: ['edit', 'claim'],
  thinking: ['thinking'],
  problems: ['error', 'warning', 'approval', 'needs-you', 'denied', 'conflict'],
}

/** The events the stream shows under a filter and a search (case-insensitive, in the text and its detail). */
export function filterEvents<T extends { kind: string; text: string; detail?: string }>(events: T[], kind: FilterKind, search: string): T[] {
  const q = search.trim().toLowerCase()
  return events.filter(e => (kind === 'all' || KINDS[kind].includes(e.kind))
    && (!q || e.text.toLowerCase().includes(q) || (e.detail ?? '').toLowerCase().includes(q)))
}

/** Filter chips and a search box over the selected run's stream, with how many steps match. */
export function drawFilter(el: any, v: View, total: number, matching: number, canType: boolean, act: (a: PanelAction) => void) {
  const { Box, Text, Button } = el
  const Input = el.Input
  const chips: Array<[FilterKind, string]> = [['all', 'All'], ['messages', 'Messages'], ['tools', 'Tools'], ['edits', 'Edits'], ['thinking', 'Thinking'], ['problems', 'Problems']]
  const narrowed = v.filter !== 'all' || v.search.trim() !== ''
  return (
    <Box key="filter" flexDirection="column">
      <Box flexDirection="row" flexWrap="wrap" columnGap={1} rowGap={1} alignItems="center">
        {chips.map(([k, label]) => (
          <Button key={`flt:${k}`} label={`${v.filter === k ? '● ' : ''}${label}`} variant={v.filter === k ? 'primary' : undefined}
            onPress={() => act({ type: 'filter', kind: k })} />
        ))}

        <Button key="close-stream" label="✕ Hide stream" onPress={() => act({ type: 'toggleBlock', block: 'stream' })} />
        {narrowed ? <Text dimColor>{matching} of {total} steps</Text> : null}
      </Box>
      {canType && Input ? (
        <Box flexDirection="row"><Box flexGrow={1} flexShrink={1} minWidth={0}>
          <Input key="stream-search" rows={1} submitLabel="Find" placeholder="Search this run's steps (Enter to apply, empty to clear)"
            value={draftOf(SEARCH_DRAFT)} onInput={(t: string) => setDraft(SEARCH_DRAFT, t)} onSubmit={(t: string) => act({ type: 'search', text: t })} />
        </Box></Box>
      ) : null}
    </Box>
  )
}

/** The Debug section: draw and poll counters, to see what the pane is doing while it is scrolled. Draw it, scroll, and
 *  watch "draws": it must not climb with the scrolling. */
export function drawDebug(el: any, t: { renders: number; renderGapsMs: number[]; programmatic: number; boardReads: number; polls: number; presses: number; lastPress: string; widths?: number[]; scrolls?: string[] },
                          state: { wantEnd: boolean }, act: (a: PanelAction) => void) {
  const { Box, Text, Button } = el
  return (
    <Box key="debug" flexDirection="column" borderStyle="round" borderColor={LINE} paddingX={1}>
      <Box flexDirection="row" justifyContent="space-between" columnGap={1}>
        <Box flexShrink={1} minWidth={0}><Text wrap="truncate-end"><Text color={ACCENT} bold>Debug</Text><Text dimColor>  ·  what the pane is doing (counters, read when drawn)</Text></Text></Box>
        <Button key="close-debug" label="✕ Close" onPress={() => act({ type: 'closePane', pane: 'debug' })} />
      </Box>
      <Text wrap="wrap">draws {t.renders} · last gaps ms {t.renderGapsMs.join(' ') || '–'}</Text>
      <Text wrap="wrap">jumps to the end asked for {t.programmatic} · one pending {String(state.wantEnd)} · polls {t.polls} · board reads {t.boardReads}</Text>
      <Text wrap="wrap">presses {t.presses} · last {t.lastPress}</Text>
      <Text wrap="wrap">widths reported {(t.widths ?? []).join(' ') || '–'} (a back-and-forth here is the scrollbar loop)</Text>
      <Text wrap="wrap">scroll reported {(t.scrolls ?? []).join(' ') || '–'} (offset/screen rows: offsets that drop back to 0 while you scroll down mean the engine sends the pane back)</Text>
      <Text dimColor wrap="wrap">build {BUILD} · the pane does not listen to your scrolling; while you scroll, "draws" should stay put.</Text>
    </Box>
  )
}
