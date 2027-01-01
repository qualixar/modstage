import { mock } from 'claude-code/testing'

// A ModStage bridge played by test hooks (http.fetch, fs.read, session.id), for mod-level tests. Like the real
// bridge it issues each session a key (POST /sessions), reads the caller from X-ModStage-Session, lists only
// that session's runs and answers 404 for another session's run. Recorded calls carry the caller as `session`.

export type Bridge = { standing?: 'ask' | 'auto'; setup?: 'worker' | 'full'; runs: Record<string, any>; decided: any[]; session: string; toasts?: string[]; sent?: any[]; waits?: string[]
  claude?: any[]; held?: any[]; mail?: any[]; down?: boolean; failDecide?: boolean; failSend?: boolean; inboxDown?: boolean; inboxGate?: Promise<unknown>; inboxCalls?: number; clock?: any; decideFault?: 'lost-reply' | 'error-after-apply' | 'refused'; started?: any[]; agents?: any[]; calls?: string[]; roster?: any[]; boardAgents?: any[] }

export function fakeBridge(on: any, b: Bridge) {
  mock.env(on, { HOME: '/home/test' })
  b.clock = mock.clock(on)   // waits are held until a test moves the clock: nothing times out by itself
  on('prompt.submit', (_$: any, e: any) => ({ text: e.text })) // stands for the engine beneath the mod
  on('session.id', () => ({ value: b.session }))
  on('session.cwd', () => ({ value: '/home/test/demo' }))
  on('fs.read', () => ({ value: 'tok' }))
  on('ui.toast', (_$: any, e: any) => {
    b.toasts = [...(b.toasts ?? []), String(e.text)]
    return { value: undefined }
  })
  on('http.fetch', async ($: any, e: any) => {
    if (String(e.url).includes('/inbox')) {
      b.inboxCalls = (b.inboxCalls ?? 0) + 1
      if (b.inboxGate) { const g = b.inboxGate; b.inboxGate = undefined; await g }   // a test holds this read open
    }
    const url = new URL(e.url)
    const parts = url.pathname.split('/').filter(Boolean)
    b.calls = [...(b.calls ?? []), `${e.init?.method ?? 'GET'} ${url.pathname}`]
    const reply = (status: number, body: any) => ({ value: { status, ok: status < 300, headers: {}, text: JSON.stringify(body) } })
    const key = String(e.init?.headers?.['X-ModStage-Session'] ?? '')
    const who = key.startsWith('key-') ? key.slice(4) : ''
    if (parts[0] === 'agents') return reply(200, { agents: b.agents ?? [], default_autonomy: b.standing ?? 'ask', default_setup: b.setup ?? 'worker' })
    if (parts[0] === 'settings') {
      const change = JSON.parse(e.init.body)
      if (change.autonomy) b.standing = change.autonomy
      if (change.setup) b.setup = change.setup
      return reply(200, { autonomy: b.standing ?? 'ask', setup: b.setup ?? 'worker' })
    }
    if (parts[0] === 'ui') return reply(200, { url: 'http://127.0.0.1:5555/?k=once' })
    if (parts[0] === 'sessions') {
      const asked = JSON.parse(e.init?.body ?? '{}').session
      return reply(200, { key: `key-${asked}`, peer: `claude-${String(asked).slice(0, 8)}` })
    }
    if (['runs', 'inbox', 'claude'].includes(parts[0] ?? '') && !who) return reply(401, { error: 'no session', code: 'session' })
    const own = Object.values(b.runs).filter((r: any) => !r.owner || r.owner === who)
    if (parts[0] === 'runs' && parts.length === 1 && e.init?.method === 'POST') {
      b.started = [...(b.started ?? []), JSON.parse(e.init.body)]
      return reply(200, { id: 'new00001', autonomy: 'ask' })
    }
    if (parts[0] === 'runs' && parts.length === 1) return reply(200, { runs: own })
    if (parts[0] === 'inbox') {
      if (b.inboxDown) throw new Error('fetch failed: ECONNREFUSED')
      return reply(200, { pending: own.flatMap((r: any) => r.pending) })
    }
    if (parts[0] === 'claude') {
      if (b.down) return { deny: 'fetch failed: ECONNREFUSED' }   // what the engine reports when nothing listens
      const body = JSON.parse(e.init?.body ?? '{}')
      b.claude = [...(b.claude ?? []), { op: parts[1], ...body, session: who }]
      if (parts[1] === 'edit_check') return reply(200, { held: (b.held ?? []).filter((h: any) => body.path.endsWith(h.path)) })
      if (parts[1] === 'inbox') return reply(200, { messages: b.mail ?? [] })
      if (parts[1] === 'board_peek') return reply(200, { workspace: body.cwd, agents: b.roster ?? [] })
      if (parts[1] === 'board_read') return reply(200, { workspace: body.cwd, agents: b.boardAgents ?? [{ engine: 'codex', run_id: 'r1', state: 'working', doing: 'api.py' }], claims: b.held ?? [], log: [] })
      if (parts[1] === 'send') return reply(200, { message_id: 'm1' })
      return reply(200, {})
    }
    const run = b.runs[parts[1] ?? '']
    if (!run || (run.owner && run.owner !== who)) return reply(404, { error: `no run ${parts[1]} in this session` })
    if (parts[2] === 'send') {
      if (b.failSend) return reply(500, { error: 'bridge hiccup' })
      b.sent = [...(b.sent ?? []), { ...JSON.parse(e.init.body), session: who }]
      return reply(200, { ok: 'queued' })
    }
    if (parts[2] === 'wait') {
      b.waits = [...(b.waits ?? []), url.search]
      return reply(200, { ...run, new_events: [], partial: '', timed_out: false })
    }
    if (parts[2] === 'commands') return reply(200, { commands: (run.command_list ?? []).filter((c: any) => c.name.includes(url.searchParams.get('search') ?? '')) })
    if (parts[2] === 'decide') {
      if (b.failDecide) return reply(500, { error: 'bridge hiccup' })   // a 5xx: the outcome is unknown to the caller
      const body = JSON.parse(e.init.body)
      if (b.decideFault === 'refused') return reply(404, { error: 'no such pending approval' })   // the bridge looked and said no
      b.decided.push({ ...body, session: who })
      run.pending = run.pending.filter((p: any) => p.id !== body.approval_id)
      // the decision WAS applied, but the caller never learns it
      if (b.decideFault === 'lost-reply') throw new Error('fetch failed: ECONNRESET')
      if (b.decideFault === 'error-after-apply') return reply(500, { error: 'bridge hiccup' })
      return reply(200, { ok: true })
    }
    const after = Number(url.searchParams.get('after') ?? 0)
    return reply(200, { ...run, new_events: (run.events_log ?? []).filter((ev: any) => ev.seq > after), partial: run.partial_text ?? '' })
  })
}

export const ask = (id: string, title: string) => ({ id, run_id: 'r1', engine: 'codex', kind: 'command', title, detail: 'network', warning: '', asked_at: 1 })
export const runWith = (pending: any[], owner = 'sess-A') => ({
  id: 'r1', engine: 'codex', status: 'running', activity: 'waiting', owner, pending,
  usage: { input: 0, cached: 0, output: 0, reasoning: 0, context_used: 0, context_window: null, cost_usd: null },
})

/** A prompt as the engine raises it: `kind` is its origin (composer = the user typing; the kit passes it through). */
export const userSays = ($: any, text: string, kind = 'composer') => $.prompt.submit({ text, origin: { kind } } as any)
