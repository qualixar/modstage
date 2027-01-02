export type Usage = {
  input: number
  cached: number
  output: number
  reasoning: number
  context_used: number
  context_window: number | null
  cost_usd: number | null
}

/** One approval an agent is waiting on. No answer in time is a deny. */
export type Pending = {
  id: string
  run_id: string
  engine: string
  kind: string
  title: string
  detail: string
  warning: string
  asked_at: number
  /** set when the agent asks something instead of asking for permission */
  questions?: Question[]
}

export type Question = {
  id: string
  header: string
  text: string
  options: Array<{ label: string; value: string; description?: string }>
  /** more than one option may be picked */
  multi: boolean
  /** an answer may be typed */
  free: boolean
  type: string
  required: boolean
}

export type RunSummary = {
  id: string
  engine: string
  name?: string
  color?: string | null
  /** native = a message joins the running turn; queue = after the turn; watch = view only (Claude subagents) */
  steer?: string
  model: string | null
  label: string
  cwd: string
  status: string
  activity: string
  autonomy?: string
  elapsed_s: number
  quiet_s?: number
  stuck?: boolean
  usage: Usage
  events: number
  error: string | null
  pending?: Pending[]
  /** pictures, video, sound and 3D files the run made */
  /** false: its CLI cannot ask before a risky step, so refuses it */
  asks?: boolean
  /** how many slash commands its CLI has */
  commands?: number
  media?: Array<{ id: string; kind: string; mime: string; name: string; path: string; bytes: number }>
  /** percent of the plan used, when the CLI says (Muse Studio) */
  allowance?: { window: number | null; weekly: number | null } | null
  touched?: string[]
  owns?: string[]
  approval_note?: string
  /** the Claude Code session that started the run */
  owner?: string
  /** what the CLI refused because it could not ask (headless Antigravity); empty otherwise */
  blocked?: string
  /** messages the CLI holds until the running turn ends */
  queued?: number
  waiting_on_user?: boolean
  /** the thinking effort the run uses ('' = the CLI's own default) */
  effort?: string
}

export type RunEvent = { seq: number; ts: number; kind: string; text: string; detail?: string }

export type StageAgent = {
  id: string
  name: string
  color: string | null
  protocol: string
  steer: string
  installed: boolean
  version: string
  command: string
  /** how to install the CLI when it is missing */
  install?: string
  note: string
  asks?: boolean
  /** makes pictures, video or 3D instead of code; the launcher lists it apart */
  studio?: boolean
  /** models the CLI listed (capped); empty when it has no list command */
  models?: Array<{ id: string; label: string; provider?: string; variant?: string; efforts?: string[]; default_effort?: string }>
  /** thinking-effort levels that apply to every model of this agent (Grok), when its models list none */
  efforts?: string[]
  /** the effort the CLI uses when none is asked for, from its own config */
  default_effort?: string
  /** the model it uses when none is picked, where known */
  default_model?: string
  /** whether a model can be passed at start */
  takes_model?: boolean
  /** signed in to its CLI: true, false, or null/absent when the CLI has no fast local check */
  logged_in?: boolean | null
  /** what the sign-in check found, e.g. "Signed in (max)" */
  auth_hint?: string
  /** the command that signs in, e.g. "claude auth login" */
  login_cmd?: string
}

declare module 'claude-code' {
  interface PluginState {
    'modstage': {
      runs: RunSummary[]
      selected: string
      feed: RunEvent[]
      partial: string
      bridgeError: string
      updatedAt: number
      tick: number
      inbox: Pending[]
      agents: StageAgent[]
      claudeRuns: RunSummary[]
      claudeFeeds: Record<string, RunEvent[]>
      launchAgent: string
      launchModel: string
      /** the thinking effort picked in the launcher ('' = the CLI's own default) */
      launchEffort: string
      /** Ask or Auto picked in the launcher; back to ask after every start */
      launchAutonomy: 'ask' | 'auto'
      /** the person's standing choice for every new run, kept by the bridge */
      defaultAutonomy: 'ask' | 'auto'
      defaultSetup: 'worker' | 'full'
      /** what the panel shows: blocks hidden or opened, the stream filter and search, the restart question, the board's addressee */
      view: {
        hide: Array<'launcher' | 'tiles' | 'telemetry' | 'board'>
        open: Array<'launcher' | 'tiles' | 'telemetry' | 'board'>
        filter: 'all' | 'messages' | 'tools' | 'edits' | 'thinking' | 'problems'
        search: string
        confirmRestart: boolean
        boardTo: string
      }
      /** the folder's board as last read for its section (null until read) */
      board: { workspace?: string; agents?: Array<Record<string, any>>; claims?: Array<Record<string, any>>; log?: string[]; mail?: Array<Record<string, any>>; error?: string } | null
      /** the run whose Close asks to be confirmed ('' for none) */
      closing: string
      pressed: Record<string, 'busy' | 'done'>
      /** what the person has picked so far for an agent's question, by the question's inbox id */
      picks: Record<string, Record<string, string[]>>
      answered: Record<string, { engine: string; title: string; choice: 'allow' | 'allow_session' | 'deny' }>
      /** transcript rows the person expanded, as `runId:seq` */
      openRows: string[]
      /** how many of the newest events the transcript draws */
      shown: number
      /** the user's last own prompt: seconds since the epoch, the decision it states, and whether one decide used it (never its text) */
      userPrompt: { at: number; decision: string; used: boolean; approval: string }
      /** this session's capability at the bridge (held in host memory, never on disk) and its board peer id */
      sessionKey: { key: string; peer: string }
      /** this session's id from the classic hook envelope: the fallback when $.session.id() gives nothing */
      hookSession: string
    }
  }
}
