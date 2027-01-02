// Native (non-animated) parts of the panel: they hold input and buttons, so they must never be redrawn by an animation
// clock. Inbox cards, the launcher, the message box, the setup view.
//
// Every block is one card: a round border in its own colour, one padding, a title row, then labelled rows that share one
// label column so controls line up. Text boxes are tall (several lines), full width and keep what was typed per box.
// A button that was just pressed shows what it did ("Allowing…", "✓ Allowed") for a moment, so a click is felt.
import type { StageAgent, Pending, RunSummary } from '../../types'
import { ENGINE, WARN as AMBER } from './palette.ts'
import { sectionHead } from './vector.ts'
import type { SectionIcon } from './vector.ts'

export type NativeAction =
  | { type: 'decide'; runId: string; approvalId: string; choice: 'allow' | 'allow_session' | 'deny' }
  | { type: 'pick'; runId: string; approvalId: string; question: string; value: string; multi: boolean }
  | { type: 'answer'; runId: string; approvalId: string; answers: Record<string, string[]> }
  | { type: 'send'; id: string; text: string; via?: string }
  | { type: 'interrupt'; id: string }
  | { type: 'jump'; id: string }
  | { type: 'close'; id: string }
  | { type: 'launch'; engine: string; prompt: string; autonomy: 'ask' | 'auto'; model: string; effort?: string; cwd?: string }
  | { type: 'pickAgent'; engine: string; pane?: boolean }
  | { type: 'pickAutonomy'; autonomy: 'ask' | 'auto' }
  | { type: 'autoFromHere'; runId: string; approvalId: string }
  | { type: 'confirmClose'; id: string }
  | { type: 'pickModel'; model: string }
  | { type: 'pickEffort'; effort: string }

/** What is pressed right now: a button's slot to `busy` (the bridge has not answered yet) or `done` (it did, and the
 *  button says so for a moment). A failed action never reaches `done`: its button simply returns. */
export type Pressed = Record<string, 'busy' | 'done'>

/** How long a pressed button shows its result, at least. */
export const PRESS_MS = 800
/** How long a line confirms an approval the person just answered, after its card is gone. */
export const ANSWER_MS = 1800

/** An approval answered a moment ago: kept to confirm what the click did. */
export type Answered = Record<string, { engine: string; title: string; choice: 'allow' | 'allow_session' | 'deny' }>

/** The slot of the button that performs an action: its key, and for the buttons of one run's card that run, so pressing
 *  Close on one run never marks another run's Close. */
export function pressKey(a: { type: string } & Record<string, any>): string {
  switch (a.type) {
    case 'decide': return `${a.choice === 'allow' ? 'allow' : a.choice === 'allow_session' ? 'session' : 'deny'}:${a.approvalId}`
    case 'autoFromHere': return `auto:${a.approvalId}`
    case 'answer': return `answer:${a.approvalId}`
    case 'launch': return `launch-start|${a.engine}`
    case 'send': return `${a.via ? `q:${a.via}` : 'send-btn'}|${a.id}`
    case 'interrupt': case 'close': case 'jump': return `${a.type}|${a.id}`
    case 'refreshModels': return 'tool:models'
    case 'restartBridge': return a.confirmed ? 'tool:restart' : ''
    case 'boardPost': return 'board-post'
    default: return ''
  }
}

/** The box whose draft an action empties once it has gone through. */
export function draftKeyOf(a: { type: string } & Record<string, any>): string {
  return a.type === 'send' && !a.via ? `say:${a.id}` : a.type === 'launch' ? `launch:${a.engine}` : a.type === 'boardPost' ? 'board-post' : ''
}

// What a person typed into a box and has not sent yet, per box, kept in this module so a redraw (a poll, a click on
// another tab) never empties a half-written message. No atom: typing must not redraw the pane.
const drafts = new Map<string, string>()
export const draftOf = (key: string): string => drafts.get(key) ?? ''
export const setDraft = (key: string, text: string): void => { if (text) drafts.set(key, text); else drafts.delete(key) }
export const clearDrafts = (): void => drafts.clear()
/** The `value` prop: always the draft (empty once sent), so a box that was sent is empty again and a half-written one is restored. */
const asValue = (d: string): { value: string } => ({ value: d })

/** How the cards are drawn: on the desktop (`desktop`) their title rows are vector pictures `px` wide and the engine's own
 *  text box (which already carries its Send button) is left alone; in the terminal everything is text. */
export type Look = { desktop: boolean; px: number; noFocus?: boolean }   // noFocus: never take the keyboard by itself (desktop)
const TERMINAL: Look = { desktop: false, px: 0 }

/** A card's title row: the vector one on the desktop, the given text elsewhere. */
function titleRow(el: any, look: Look, o: { key: string; title: string; sub?: string; colour: string; icon: SectionIcon; text: any }) {
  const { Svg } = el
  if (!look.desktop || !Svg || look.px < 200) return o.text
  const art = sectionHead(look.px, { title: o.title, sub: o.sub, colour: o.colour, icon: o.icon })
  return <Svg key={o.key} source={art.source} alt={art.alt} width={look.px} height={art.height} />
}

const ACCENT = '#D97757'
const WARN = AMBER
const OK = '#5FD38D'
const BAD = '#F7768E'
const LINE = '#45475A'
const LABEL_W = 9 // the shared label column of every labelled row
const MAX_CHIPS = 10
// agents whose CLI runs headless and cannot ask before a risky step (ModStage refuses those steps in Ask mode instead).
// Headless claude asks through ModStage (--permission-prompt-tool), so it is not one of them.
const HEADLESS = new Set(['antigravity', 'qoder'])  // when the bridge does not say (`asks`)
const TASK_ROWS = 4
const MESSAGE_ROWS = 3

/** Claude Code's own subagent, offered beside the external agents. It starts through the mod API
 *  ($.agent.spawn), not the bridge, so it needs no CLI. */
export const CLAUDE_AGENT: StageAgent = {
  id: 'claude', name: 'Claude', color: ENGINE.claude, protocol: 'subagent', steer: 'message',
  installed: true, version: 'subagent', command: 'built in', note: '', takes_model: true,
  default_model: 'inherits this session\'s model',
  models: [{ id: 'haiku', label: 'Haiku' }, { id: 'sonnet', label: 'Sonnet' }, { id: 'opus', label: 'Opus' },
           { id: 'claude-fable-5-2', label: 'Fable' }],
}
const ago = (t: number) => {
  const s = Math.max(0, Math.round(Date.now() / 1000 - t))
  return s < 60 ? `${s}s ago` : `${Math.floor(s / 60)}m ago`
}

/** A button that shows `busy` while the bridge has not answered and `done` once it has (a click is felt), `label` otherwise.
 *  `slot` is where its state is kept (see pressKey); the button's own key stays `key`. */
function press(el: any, p: { key: string; slot: string; label: string; busy: string; done: string; pressed: Pressed; onPress: () => void; variant?: 'primary' | 'secondary' }) {
  const { Button } = el
  const state = p.pressed[p.slot]
  return <Button key={p.key} label={state === 'done' ? p.done : state === 'busy' ? p.busy : p.label} variant={state ? 'primary' : p.variant}
    onPress={() => { if (!state) p.onPress() }} />
}

/** A labelled row: a fixed label column, then the controls. Every row of a card uses it, so they line up. */
function row(el: any, key: string, label: string, children: any) {
  const { Box, Text } = el
  return (
    <Box key={key} flexDirection="row" columnGap={1} alignItems="flex-start">
      <Box width={LABEL_W} flexShrink={0} marginTop={1}><Text dimColor>{label}</Text></Box>
      <Box flexDirection="row" columnGap={1} rowGap={1} flexWrap="wrap" flexGrow={1} flexShrink={1} minWidth={0}>{children}</Box>
    </Box>
  )
}

export type Picks = Record<string, Record<string, string[]>>

/** The answers when every needed question has one, else undefined. */
export const complete = (p: Pending, picks: Record<string, string[]>): Record<string, string[]> | undefined =>
  (p.questions ?? []).every(q => !q.required || picks[q.id]?.length) ? picks : undefined

/** An agent's question: its choices as buttons, a box when an answer may be typed. */
function drawQuestion(el: any, p: Pending, colours: Record<string, string>, act: (a: NativeAction) => void, pressed: Pressed, picks: Record<string, string[]>) {
  const { Box, Text, Button, Input } = el
  const ready = complete(p, picks)
  return (
    <Box key={`ask:${p.id}`} flexDirection="column" rowGap={1}>
      <Text wrap="wrap">
        <Text color={colours[p.engine] ?? ENGINE[p.engine] ?? '#CDD6F4'} bold>{p.engine}</Text>
        <Text dimColor> asks  {ago(p.asked_at)}</Text>
      </Text>
      {p.questions!.map(q => (
        <Box key={`q:${p.id}:${q.id}`} flexDirection="column">
          <Text wrap="wrap" bold>{q.text}{q.required ? '' : ' (optional)'}{q.multi ? ' (pick any)' : ''}</Text>
          {q.options.length ? (
            <Box flexDirection="row" columnGap={1} flexWrap="wrap">
              {q.options.map(o => {
                const on = picks[q.id]?.includes(o.value)
                return <Button key={`pick:${p.id}:${q.id}:${o.value}`} label={`${on ? '● ' : ''}${o.label}`} variant={on ? 'primary' : undefined}
                  onPress={() => act({ type: 'pick', runId: p.run_id, approvalId: p.id, question: q.id, value: o.value, multi: q.multi })} />
              })}
            </Box>
          ) : null}
          {q.free && Input ? (
            <Input key={`type:${p.id}:${q.id}`} rows={1} submitLabel="Use" placeholder={q.options.length ? 'or type your own answer, then Enter' : 'type your answer, then Enter'}
              onSubmit={(v: string) => { if (v.trim()) act({ type: 'pick', runId: p.run_id, approvalId: p.id, question: q.id, value: v.trim(), multi: q.multi }) }} />
          ) : null}
          {picks[q.id]?.some(v => !q.options.some(o => o.value === v))
            ? <Text dimColor wrap="truncate-end">your answer: {picks[q.id]!.join(', ')}</Text> : null}
        </Box>
      ))}
      <Box flexDirection="row" columnGap={1}>
        {ready ? press(el, { key: `answer:${p.id}`, slot: `answer:${p.id}`, label: 'Send answer', busy: 'Sending…', done: '✓ Answered', pressed, variant: 'primary',
          onPress: () => act({ type: 'answer', runId: p.run_id, approvalId: p.id, answers: ready }) }) : null}
        {press(el, { key: `skip:${p.id}`, slot: `deny:${p.id}`, label: 'Skip', busy: 'Skipping…', done: '✓ Skipped', pressed,
          onPress: () => act({ type: 'decide', runId: p.run_id, approvalId: p.id, choice: 'deny' }) })}
      </Box>
    </Box>
  )
}

/** Needs-you inbox: every approval any agent is waiting on, oldest first. */
export function drawInbox(el: any, items: Pending[], colours: Record<string, string>, act: (a: NativeAction) => void,
                          pressed: Pressed = {}, answered: Answered = {}, look: Look = TERMINAL, picks: Picks = {}) {
  const { Box, Text } = el
  const done = Object.entries(answered)
  if (!items.length && !done.length) return null
  return (
    <Box key="inbox" flexDirection="column" borderStyle="round" borderColor={items.length ? WARN : OK} paddingX={1} rowGap={1}>
      {titleRow(el, look, {
        key: 'inbox-head', title: items.length ? 'Needs you' : 'All answered', colour: items.length ? WARN : OK, icon: 'flag',
        sub: items.length ? `${items.length} waiting · no answer in 10 min = deny` : undefined,
        text: (
          <Text key="inbox-title">
            <Text color={items.length ? WARN : OK} bold>{items.length ? '⚑ Needs you' : '✓ All answered'}</Text>
            {items.length ? <Text dimColor>  ·  {items.length} waiting  ·  no answer in 10 min = deny</Text> : null}
          </Text>
        ),
      })}
      {done.map(([id, a]) => (
        <Text key={`done:${id}`} wrap="truncate-end">
          <Text color={a.choice === 'deny' ? BAD : OK} bold>{a.choice === 'deny' ? '✓ Denied' : a.choice === 'allow_session' ? '✓ Allowed for this run' : '✓ Allowed'}</Text>
          <Text dimColor>  ·  </Text>
          <Text color={colours[a.engine] ?? ENGINE[a.engine] ?? '#CDD6F4'} bold>{a.engine}</Text>
          <Text dimColor> {a.title}</Text>
        </Text>
      ))}
      {items.slice(0, 4).map(p => p.questions?.length ? drawQuestion(el, p, colours, act, pressed, picks[p.id] ?? {}) : (
        <Box key={`ask:${p.id}`} flexDirection="column">
          <Text wrap="truncate-end">
            <Text color={colours[p.engine] ?? ENGINE[p.engine] ?? '#CDD6F4'} bold>{p.engine}</Text>
            <Text dimColor> wants to </Text>
            <Text bold>{p.title}</Text>
            <Text dimColor>  {ago(p.asked_at)}</Text>
          </Text>
          {p.warning ? <Text color={BAD} wrap="truncate-end">⚠ {p.warning}</Text> : null}
          {p.detail ? <Text dimColor wrap="truncate-end">{p.detail.split('\n')[0]}</Text> : null}
          <Box flexDirection="row" columnGap={1} marginTop={1}>
            {press(el, { key: `allow:${p.id}`, slot: `allow:${p.id}`, label: 'Allow', busy: 'Allowing…', done: '✓ Allowed', pressed, variant: 'primary',
              onPress: () => act({ type: 'decide', runId: p.run_id, approvalId: p.id, choice: 'allow' }) })}
            {press(el, { key: `session:${p.id}`, slot: `session:${p.id}`, label: 'Allow for this run', busy: 'Allowing…', done: '✓ Allowed for this run', pressed,
              onPress: () => act({ type: 'decide', runId: p.run_id, approvalId: p.id, choice: 'allow_session' }) })}
            {press(el, { key: `auto:${p.id}`, slot: `auto:${p.id}`, label: 'Auto from here', busy: 'Switching…', done: '✓ Auto', pressed,
              onPress: () => act({ type: 'autoFromHere', runId: p.run_id, approvalId: p.id }) })}
            {press(el, { key: `deny:${p.id}`, slot: `deny:${p.id}`, label: 'Deny', busy: 'Denying…', done: '✓ Denied', pressed,
              onPress: () => act({ type: 'decide', runId: p.run_id, approvalId: p.id, choice: 'deny' }) })}
          </Box>
        </Box>
      ))}
      {items.length > 4 ? <Text dimColor>+{items.length - 4} more waiting</Text> : null}
    </Box>
  )
}

/** The hint under a text box: what Enter does, and that a pasted block stays whole. */
const boxHint = (el: any, key: string, enter: string) => {
  const { Text } = el
  return <Text key={key} dimColor wrap="truncate-end">Enter {enter} · a new line is typed as in the prompt box · paste as much text as you like</Text>
}

/** Start a run in one click: every installed agent is a button, always visible. Clicking one opens
 *  its task box right below; clicking it again (or Cancel) closes it. Runs start in safe (ask) mode. */
/** What the launcher starts a run with besides the agent, model and effort. `folder` is the session's own folder (the
 *  default); a path typed into the folder box replaces it. */
export type LaunchOpts = { autonomy?: 'ask' | 'auto'; folder?: string; onClose?: () => void; part?: 'picker' | 'form' }

/** The desktop's Start tab: the picked agent's form, in a pane of its own. In the main pane the form (text boxes, chips)
 *  made the pane flicker while scrolling and stop short of the task box, so on the desktop the main pane shows the
 *  picker alone. */
export const START_PANE = 'modstage-start'

/** Where the folder box keeps what was typed (one box, shared by every agent: the folder is the task's, not the agent's). */
export const FOLDER_DRAFT = 'launch-cwd'

export function drawLauncher(el: any, agents: StageAgent[], picked: string, model: string, canType: boolean,
                             act: (a: NativeAction) => void, effort = '', pressed: Pressed = {}, look: Look = TERMINAL,
                             opts: LaunchOpts = {}) {
  const { Box, Text, Button } = el
  const Input = el.Input
  const ready = agents.filter(a => a.installed)
  const missing = agents.filter(a => !a.installed)
  const agent = ready.find(a => a.id === picked)
  const absent = missing.find(a => a.id === picked)
  if (!agents.length) {
    return <Text key="launcher" dimColor>Looking for agent CLIs on this machine…</Text>
  }
  const submit = (a: StageAgent, v: string) => {
    const prompt = v.trim()
    if (!prompt) return
    const cwd = draftOf(FOLDER_DRAFT).trim()
    const autonomy = a.protocol === 'subagent' ? 'ask' : (opts.autonomy ?? 'ask')
    act({ type: 'launch', engine: a.id, prompt, autonomy, model, effort, ...(cwd ? { cwd } : {}) }) // the draft is emptied once it has started
  }
  const showPicker = opts.part !== 'form'
  const showForm = opts.part !== 'picker'
  if (!showPicker && !agent && !absent) {
    return <Text key="launcher" dimColor wrap="wrap">Pick an agent in the ModStage tab: its task box opens here.</Text>
  }
  return (
    <Box key="launcher" flexDirection="column" borderStyle="round" borderColor={agent?.color ?? LINE} paddingX={1} rowGap={1}>
      {titleRow(el, look, {
        key: 'launch-head', title: 'Start an agent', sub: 'pick one, describe the task, press Start', colour: agent?.color ?? ACCENT, icon: 'robot',
        text: (
          <Text key="launch-title" wrap="truncate-end">
            <Text color={ACCENT} bold>✻ Start an agent</Text>
            <Text dimColor>  ·  pick one, describe the task, press Start</Text>
          </Text>
        ),
      })}
      {opts.onClose ? (
        <Box key="launch-close-row" flexDirection="row" justifyContent="flex-end">
          <Button key="close-launcher" label="✕ Close" onPress={() => opts.onClose?.()} />
        </Box>
      ) : null}
      {!showPicker ? null : (
        row(el, 'agents', 'agent', [
        ...ready.filter(a => !a.studio).map(a => (
          <Button key={`pick:${a.id}`} label={`${a.id === picked ? '● ' : '+ '}${a.name}`}
            variant={a.id === picked ? 'primary' : undefined}
            onPress={() => act({ type: 'pickAgent', engine: a.id === picked ? '' : a.id })} />
        )),
        ...missing.filter(a => !a.studio).map(a => (
          <Button key={`pick:${a.id}`} label={`${a.id === picked ? '● ' : '○ '}${a.name} (not installed)`}
            onPress={() => act({ type: 'pickAgent', engine: a.id === picked ? '' : a.id })} />
        )),
      ]))}
      {/* studios make pictures and video on the same sign-ins; one whose CLI is missing is already in the row above */}
      {showPicker && ready.some(a => a.studio) ? row(el, 'studios', 'studio', ready.filter(a => a.studio).map(a => (
        <Button key={`pick:${a.id}`} label={`${a.id === picked ? '● ' : '+ '}${a.name}`}
          variant={a.id === picked ? 'primary' : undefined}
          onPress={() => act({ type: 'pickAgent', engine: a.id === picked ? '' : a.id })} />
      ))) : null}
      {showForm && absent ? (
        <Box key={`missing:${absent.id}`} flexDirection="column">
          <Text wrap="wrap"><Text color={WARN} bold>{absent.name} is not installed on this machine.</Text></Text>
          <Text wrap="wrap">{installLine(absent)}</Text>
          <Text dimColor wrap="wrap">Then reopen this panel, or ask Claude to run stage_agents to check.</Text>
          <Box flexDirection="row" marginTop={1}>
            <Button key="missing-close" label="Close" onPress={() => act({ type: 'pickAgent', engine: '' })} />
          </Box>
        </Box>
      ) : null}
      {showForm && agent ? (
        <Box key={`task:${agent.id}`} flexDirection="column" rowGap={1}>
          <Text wrap="truncate-end">
            <Text color={agent.color ?? '#CDD6F4'} bold>{agent.name}</Text>
            <Text dimColor>  ·  {agent.steer === 'native' ? 'you can steer it mid-turn' : 'your messages queue until its turn ends'}</Text>
          </Text>
          {signIn(el, agent)}
          {agent.note ? <Text color={WARN} wrap="wrap">⚠ {agent.note}</Text> : null}
          {drawModels(el, agent, model, act)}
          {drawEfforts(el, agent, model, effort, act)}
          {agent.protocol === 'subagent' ? null : drawAutonomy(el, agent, opts.autonomy ?? 'ask', act)}
          {canType && Input && agent.protocol !== 'subagent' ? drawFolder(el, opts.folder ?? '') : null}
          {canType && Input ? (
            <Box key={`taskbox:${agent.id}`} flexDirection="column">
              <Box flexDirection="row"><Box flexGrow={1} flexShrink={1} minWidth={0}>
                <Input key={`launch-task:${agent.id}`} rows={look.desktop ? 1 : TASK_ROWS} submitLabel="Start" {...(look.desktop || look.noFocus ? {} : { autoFocus: true })}
                  placeholder={look.desktop ? `Describe the task for ${agent.name}…` : `What should ${agent.name} do? Describe it, or paste what it needs to know.`}
                  {...asValue(draftOf(`launch:${agent.id}`))} onInput={(v: string) => setDraft(`launch:${agent.id}`, v)}
                  onSubmit={(v: string) => submit(agent, v)} />
              </Box></Box>
              {look.desktop ? null : boxHint(el, `hint:${agent.id}`, 'starts the run')}
            </Box>
          ) : <Text dimColor>Typing is not available here; ask Claude to start the run.</Text>}
          <Box flexDirection="row" columnGap={1}>
            {canType && Input && !look.desktop ? press(el, { key: 'launch-start', slot: `launch-start|${agent.id}`, label: 'Start', busy: 'Starting…', done: '✓ Started', pressed, variant: 'primary',
              onPress: () => submit(agent, draftOf(`launch:${agent.id}`)) }) : null}
            <Button key="launch-cancel" label="Cancel" onPress={() => act({ type: 'pickAgent', engine: '' })} />
          </Box>
        </Box>
      ) : null}
    </Box>
  )
}

/** One line saying whether the agent's CLI is signed in, from the bridge's own check (`claude auth status`,
 *  `qodercli status`). Nothing for CLIs that have no fast local check. */
export function signIn(el: any, a: StageAgent) {
  const { Text } = el
  if (a.logged_in === false) {
    return <Text key={`auth:${a.id}`} color={BAD} wrap="wrap">✗ {a.name} is not signed in.{a.login_cmd ? ` Run \`${a.login_cmd}\` in a terminal, then press ↻ Models.` : ''}</Text>
  }
  if (a.logged_in === true) return <Text key={`auth:${a.id}`} color={OK} wrap="truncate-end">✓ {a.auth_hint || 'signed in'}</Text>
  return null
}

/** Ask or Auto for the run. Ask is the default; Auto answers the agent's approvals itself (except edits to a file
 *  another agent holds), so it says so in the warning colour. */
function drawAutonomy(el: any, agent: StageAgent, autonomy: 'ask' | 'auto', act: (a: NativeAction) => void) {
  const { Box, Text, Button } = el
  const headless = agent.asks === undefined ? HEADLESS.has(agent.id) : !agent.asks
  const askText = headless ? 'cannot ask you: refuses what needs permission' : 'its risky steps wait for you in Needs you'
  return (
    <Box key={`autonomy:${agent.id}`} flexDirection="column">
      {row(el, `autonomy:${agent.id}`, 'mode', [
        <Button key="autonomy:ask" label={`${autonomy === 'ask' ? '● ' : ''}Ask`} variant={autonomy === 'ask' ? 'primary' : undefined}
          onPress={() => act({ type: 'pickAutonomy', autonomy: 'ask' })} />,
        <Button key="autonomy:auto" label={`${autonomy === 'auto' ? '● ' : ''}Auto`} variant={autonomy === 'auto' ? 'primary' : undefined}
          onPress={() => act({ type: 'pickAutonomy', autonomy: autonomy === 'auto' ? 'ask' : 'auto' })} />,
      ])}
      {autonomy === 'auto'
        ? <Text key="autonomy-note" color={WARN} wrap="wrap">⚠ Auto: {agent.name} runs every step without asking. Point it at a folder you can afford to change, ideally a git worktree.</Text>
        : <Text key="autonomy-note" dimColor wrap="truncate-end">Ask: {askText}</Text>}
    </Box>
  )
}

/** The folder the run works in: the session's folder unless a path is typed here. */
function drawFolder(el: any, folder: string) {
  const { Box, Input } = el
  return (
    <Box key="folder" flexDirection="row">
      <Box flexGrow={1} flexShrink={1} minWidth={0}>
        <Input key="launch-folder" rows={1} submitLabel="Set" placeholder={`folder: ${folder || "this session's folder"} (type another absolute path to change it)`}
          {...asValue(draftOf(FOLDER_DRAFT))} onInput={(v: string) => setDraft(FOLDER_DRAFT, v)} onSubmit={(v: string) => setDraft(FOLDER_DRAFT, v)} />
      </Box>
    </Box>
  )
}

/** Model chips for the picked agent: "default" first, then what its CLI listed. Claude (the
 *  orchestrator) can pass any model id through stage_start, including ones not shown here. */
function drawModels(el: any, agent: StageAgent, model: string, act: (a: NativeAction) => void) {
  const { Box, Text, Button } = el
  if (!agent.takes_model) return null
  const listed = agent.models ?? []
  const def = agent.default_model ? `default (${agent.default_model})` : 'default'
  return (
    <Box key={`models:${agent.id}`} flexDirection="column">
      {row(el, `models:${agent.id}`, 'model', [
        <Button key="model:" label={`${model ? '' : '● '}${def}`} variant={model ? undefined : 'primary'}
          onPress={() => act({ type: 'pickModel', model: '' })} />,
        ...listed.slice(0, MAX_CHIPS).map(m => (
          <Button key={`model:${m.id}`} label={`${m.id === model ? '● ' : ''}${m.label}`}
            variant={m.id === model ? 'primary' : undefined}
            onPress={() => act({ type: 'pickModel', model: m.id === model ? '' : m.id })} />
        )),
      ])}
      {listed.length > MAX_CHIPS ? (
        <Text dimColor wrap="truncate-end">+{listed.length - MAX_CHIPS} more: ask Claude to start it on any model id</Text>
      ) : !listed.length ? <Text dimColor wrap="truncate-end">this CLI lists no models; ask Claude to start it on a specific model id</Text> : null}
    </Box>
  )
}

/** The thinking levels this agent takes for the picked model (its default model when none is picked): the model's own
 *  list from its CLI, else the agent's one list. Empty means the CLI has no effort setting ModStage can apply. */
export function effortsFor(agent: StageAgent, model: string): string[] {
  const entry = (agent.models ?? []).find(m => m.id === (model || agent.default_model) || m.variant === (model || agent.default_model))
  return entry?.efforts ?? agent.efforts ?? []
}

/** Thinking-effort chips for the picked agent and model: "default" first (what its own config uses), then each level. */
function drawEfforts(el: any, agent: StageAgent, model: string, effort: string, act: (a: NativeAction) => void) {
  const { Button } = el
  const levels = effortsFor(agent, model)
  if (!levels.length) return null
  const entry = (agent.models ?? []).find(m => m.id === (model || agent.default_model))
  const fallback = entry?.default_effort || agent.default_effort || ''
  return row(el, `efforts:${agent.id}`, 'effort', [
    <Button key="effort:" label={`${effort ? '' : '● '}default${fallback ? ` (${fallback})` : ''}`} variant={effort ? undefined : 'primary'}
      onPress={() => act({ type: 'pickEffort', effort: '' })} />,
    ...levels.map(l => (
      <Button key={`effort:${l}`} label={`${l === effort ? '● ' : ''}${l}`} variant={l === effort ? 'primary' : undefined}
        onPress={() => act({ type: 'pickEffort', effort: l === effort ? '' : l })} />
    )),
  ])
}

/** The message box for the selected run. */
/** Close, in two steps for a bridge run (it ends the agent and drops its log): the first press asks, the second closes.
 *  A Claude subagent's tab only goes away, so it closes at once. */
function closeButtons(el: any, run: RunSummary, act: (a: NativeAction) => void, pressed: Pressed, confirming: string) {
  const { Button } = el
  if (run.steer === 'message') {
    return press(el, { key: 'close', slot: `close|${run.id}`, label: '✕ Close tab', busy: 'Closing…', done: '✓ Closed', pressed, onPress: () => act({ type: 'close', id: run.id }) })
  }
  if (confirming !== run.id) {
    return <Button key="close" label="✕ Close run" onPress={() => act({ type: 'confirmClose', id: run.id })} />
  }
  return [
    press(el, { key: 'close-yes', slot: `close|${run.id}`, label: '✕ Yes, end it', busy: 'Closing…', done: '✓ Closed', pressed, variant: 'primary', onPress: () => act({ type: 'close', id: run.id }) }),
    <Button key="close-keep" label="Keep it" onPress={() => act({ type: 'confirmClose', id: '' })} />,
  ]
}

export function drawComposer(el: any, run: RunSummary, canType: boolean, act: (a: NativeAction) => void, pressed: Pressed = {}, look: Look = TERMINAL, confirming = '') {
  const { Box, Text, Button } = el
  const Input = el.Input
  const colour = run.color ?? ENGINE[run.engine] ?? '#CDD6F4'
  const running = run.status === 'running' || run.status === 'starting'
  if (run.steer === 'watch') {
    return (
      <Box key="composer" borderStyle="round" borderColor={LINE} paddingX={1}>
        <Text dimColor>Claude subagent · watch only. Claude steers its own subagents; message Claude in the chat.</Text>
      </Box>
    )
  }
  const waiting = run.pending ?? []
  if (waiting.length) {
    // A message is never an approval: typing "yes" here once started a new turn over a waiting action.
    return (
      <Box key="composer" borderStyle="round" borderColor={WARN} paddingX={1} flexDirection="column" rowGap={1}>
        <Text wrap="truncate-end">
          <Text color={WARN} bold>⚑ Answer the approval above first</Text>
          <Text dimColor>  ·  {run.name ?? run.engine} is waiting on: {waiting[0]!.title}</Text>
        </Text>
        <Text dimColor wrap="truncate-end">Use Allow, Allow for this run or Deny in the Needs-you box. A message here would not answer it.</Text>
        <Box flexDirection="row" columnGap={1}>
          {running && run.steer !== 'message'
            ? press(el, { key: 'interrupt', slot: `interrupt|${run.id}`, label: '◼ Interrupt', busy: 'Interrupting…', done: '✓ Interrupted', pressed, onPress: () => act({ type: 'interrupt', id: run.id }) }) : null}
          {closeButtons(el, run, act, pressed, confirming)}
        </Box>
      </Box>
    )
  }
  const stopped = run.status === 'done' || run.status === 'error'
  const how = run.steer === 'message' ? (running ? 'reaches the subagent after its current step' : 'continues the subagent')
    : stopped ? 'agent stopped · a message restarts it with a recap of this run'
    : !running ? 'starts a follow-up turn'
    : run.steer === 'native' ? 'joins the running turn now' : 'queued until the current turn ends'
  const quick: Array<[string, string]> = [
    ['Status?', 'Give me a two-line status: what you have done and what is next.'],
    ['Wrap up', 'Stop adding scope. Finish the current step, then summarise what you changed and what is left.'],
  ]
  const draftKey = `say:${run.id}`
  const send = (text: string, via?: string) => {
    const t = text.trim()
    if (!t) return
    act({ type: 'send', id: run.id, text: t, ...(via ? { via } : {}) }) // the draft is emptied once it has been sent
  }
  return (
    <Box key="composer" borderStyle="round" borderColor={colour} paddingX={1} flexDirection="column" rowGap={1}>
      {titleRow(el, look, {
        key: 'msg-head', title: `Message ${run.name ?? run.engine}`, sub: how, colour, icon: 'robot',
        text: (
          <Text key="msg-title" wrap="truncate-end">
            <Text color={colour} bold>› message {run.name ?? run.engine}</Text>
            <Text dimColor>  ·  {how}</Text>
          </Text>
        ),
      })}
      {run.blocked && !running ? (
        <Text key="blocked" color={WARN} wrap="wrap">⛔ Turn ended blocked: {run.blocked}</Text>
      ) : null}
      {running && run.queued ? (
        <Text color={WARN} wrap="truncate-end">⇢ {run.queued} queued · runs when the turn ends{run.engine === 'antigravity' ? ' · sending now restarts agy with a recap' : ''}</Text>
      ) : null}
      {canType && Input ? (
        <Box flexDirection="column">
          <Box flexDirection="row"><Box flexGrow={1} flexShrink={1} minWidth={0}>
            <Input key={`say:${run.id}`} rows={look.desktop ? 1 : MESSAGE_ROWS} submitLabel="Send"
              placeholder={look.desktop ? `Message ${run.name ?? run.engine}…` : `Tell ${run.name ?? run.engine} what to do next… paste text, notes or a stack trace.`}
              {...asValue(draftOf(draftKey))} onInput={(v: string) => setDraft(draftKey, v)}
              onSubmit={(value: string) => send(value)} />
          </Box></Box>
          {look.desktop ? null : boxHint(el, `hint:${run.id}`, 'sends')}
        </Box>
      ) : <Text dimColor>Typing is not available on this surface; Claude can still message the run.</Text>}
      <Box flexDirection="row" justifyContent="space-between" columnGap={2}>
        <Box flexDirection="row" columnGap={1}>
          {canType && Input && !look.desktop ? press(el, { key: 'send-btn', slot: `send-btn|${run.id}`, label: 'Send', busy: 'Sending…', done: '✓ Sent', pressed, variant: 'primary', onPress: () => send(draftOf(draftKey)) }) : null}
          {quick.map(([label, msg]) => press(el, { key: `q:${label}`, slot: `q:${label}|${run.id}`, label, busy: 'Sending…', done: '✓ Sent', pressed, onPress: () => send(msg, label) }))}
          {running && run.queued
            ? press(el, { key: 'jump', slot: `jump|${run.id}`, label: 'Interrupt and send now', busy: 'Interrupting…', done: '✓ Sent', pressed, variant: 'primary', onPress: () => act({ type: 'jump', id: run.id }) }) : null}
        </Box>
        <Box flexDirection="row" columnGap={1}>
          {running && run.steer !== 'message'
            ? press(el, { key: 'interrupt', slot: `interrupt|${run.id}`, label: '◼ Interrupt', busy: 'Interrupting…', done: '✓ Interrupted', pressed, onPress: () => act({ type: 'interrupt', id: run.id }) }) : null}
          {closeButtons(el, run, act, pressed, confirming)}
        </Box>
      </Box>
    </Box>
  )
}

/** The line that tells a person how to install a missing agent's CLI. */
export function installLine(a: StageAgent): string {
  const how = a.install ?? ''
  return how ? `Install it: ${how}` : `Install it and make sure \`${a.command.split(' ')[0]}\` is on your PATH.`
}

/** Shown when there are no runs: what is plugged in and ready. */
export function drawSetup(el: any, agents: StageAgent[]) {
  const { Box, Text } = el
  if (!agents.length) return null
  return (
    <Box key="setup" flexDirection="column" borderStyle="round" borderColor={LINE} paddingX={1}>
      <Text bold>Plugged-in agents</Text>
      {agents.map(a => (
        <Text key={`ag:${a.id}`} wrap="truncate-end">
          <Text color={a.installed ? (a.color ?? ENGINE[a.id] ?? '#CDD6F4') : '#585B70'}>{a.installed ? '●' : '○'} {a.name.padEnd(19)}</Text>
          <Text dimColor> {a.installed ? (a.version || 'installed') : `not installed. ${installLine(a)}`}</Text>
          <Text dimColor>  ·  {a.steer === 'native' ? 'steerable' : 'queued messages'}</Text>
          {a.installed && a.logged_in === false ? <Text color={BAD}>  ·  not signed in{a.login_cmd ? `: run ${a.login_cmd}` : ''}</Text> : null}
          {a.note ? <Text color={WARN}>  ·  {a.note}</Text> : null}
        </Text>
      ))}
      <Text dimColor>Add any ACP agent in ~/.modstage/agents.json.</Text>
    </Box>
  )
}
