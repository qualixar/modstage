// Small formatters shared by the text and the vector drawings of the panel.
import type { RunView } from './stage.tsx'

export const kTok = (n: number | null | undefined): string =>
  n == null ? '–' : n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${(n / 1e3).toFixed(1)}k` : String(Math.round(n))

export const elapsed = (s: number): string => (s < 60 ? `${Math.round(s)}s` : `${Math.floor(s / 60)}m ${Math.round(s % 60)}s`)

/** Percent of the context window a run uses, or null when its window is unknown. */
export const pct = (r: RunView): number | null =>
  r.usage.context_window ? Math.min(100, Math.round((100 * r.usage.context_used) / r.usage.context_window)) : null

export const shortPath = (path: string, home: string): string => {
  const p = home && path.startsWith(home) ? '~' + path.slice(home.length) : path
  return p.length > 56 ? p.slice(0, 20) + '…' + p.slice(-34) : p
}

/** How a run is steered, in the words the panel uses. */
export const steerLabel = (r: RunView): string => (r.steer === 'native' ? 'steerable' : r.steer === 'watch' ? 'watch only' : 'queued messages')

/** Whose CLI an agent is: 'grok' for Grok and for Grok Studio. */
export const makerOf = (id: unknown): string => String(id ?? '').replace(/-studio$/, '')

/** What the agent may do without asking, as a label and whether it deserves a warning colour. */
export function autonomyLabel(r: RunView): { text: string; warn: boolean } {
  if (r.autonomy === 'auto') return { text: 'autonomous', warn: true }
  if (r.steer === 'watch') return { text: 'Claude subagent', warn: false }
  if (r.asks) return { text: 'asks first', warn: false }
  if (makerOf(r.engine) === 'antigravity') return { text: 'read-only', warn: false }
  // headless qoder cannot ask: in ask mode what needs permission is refused. Headless claude asks through ModStage,
  // and a Claude Code subagent tab uses Claude Code's own prompts, so both ask first.
  if (r.engine === 'qoder' && r.steer !== 'message') return { text: 'refuses risky steps', warn: false }
  return { text: 'asks first', warn: false }
}

/** The totals the stat tiles show. */
export function totals(runs: RunView[]) {
  let working = 0, waiting = 0, finished = 0, failed = 0, usd = 0, priced = false
  for (const r of runs) {
    if (r.status === 'running' || r.status === 'starting') working++
    else if (r.status === 'error') failed++   // failed: counted, never lost between the tiles
    else finished++   // idle, done, or stopped by the person (interrupted)
    waiting += r.pending?.length ?? 0
    if (r.usage.cost_usd != null) { usd += r.usage.cost_usd; priced = true }
  }
  return { working, waiting, finished, failed, usd, priced }
}

/** Share of input tokens served from the prompt cache, 0-100 with one decimal, or null with no input. Input is inclusive
 *  (the bridge adds cached tokens into it for every engine), so cached can never exceed it. */
export function cacheHit(u: { input: number; cached: number }): number | null {
  const input = Math.max(u.cached || 0, u.input || 0)
  return input > 0 ? Math.round((1000 * (u.cached || 0)) / input) / 10 : null
}

export type ModelRow = {
  engine: string; name: string; colour: string; model: string; runs: number
  input: number; cached: number; output: number; reasoning: number
  contextUsed: number; contextWindow: number | null; cost: number | null; hit: number | null
  /** false when every run in the row is a Claude Code subagent: the host reports no token counts for those */
  tracked: boolean
}
export type Telemetry = {
  runs: number; input: number; cached: number; output: number; reasoning: number
  hit: number | null; peak: number | null; cost: number | null; costComplete: boolean; perModel: ModelRow[]
  /** runs whose tokens nobody reports (Claude Code's own subagents): counted as runs, not as zero tokens */
  untracked: number
}

/** The telemetry the Antigravity panel shows, for this session's runs: the same math as the bridge's usage_totals
 *  (telemetry_service.py), done here so Claude's own subagents count too and no extra request is needed. */
export function telemetry(runs: RunView[]): Telemetry {
  const rows = new Map<string, ModelRow>()
  let input = 0, cached = 0, output = 0, reasoning = 0, peak: number | null = null, cost = 0, priced = 0, untracked = 0
  for (const r of runs) {
    const u = r.usage
    const sub = String(r.id).startsWith('claude:')   // a Claude Code subagent tab: its usage is never reported to a mod
    const c = Math.max(0, u.cached || 0)
    const i = Math.max(c, u.input || 0)
    const o = Math.max(0, u.output || 0)
    const th = Math.max(0, u.reasoning || 0)
    if (!sub) { input += i; cached += c; output += o; reasoning += th }
    // one decimal, as the bridge's usage_totals rounds it (pct() is the card's whole number)
    const p = u.context_window ? Math.round(Math.min(1000, (1000 * (u.context_used || 0)) / u.context_window)) / 10 : null
    if (!sub && p != null) peak = peak == null ? p : Math.max(peak, p)
    if (!sub && u.cost_usd != null) { cost += u.cost_usd; priced++ }
    const key = `${r.engine}\u0000${r.model || 'default'}`
    const row = rows.get(key) ?? {
      engine: r.engine, name: r.name ?? r.engine, colour: r.color ?? '', model: r.model || 'default', runs: 0,
      input: 0, cached: 0, output: 0, reasoning: 0, contextUsed: 0, contextWindow: null, cost: null, hit: null, tracked: false,
    }
    if (sub) { untracked++; row.runs++; rows.set(key, row); continue }
    row.tracked = true
    row.runs++; row.input += i; row.cached += c; row.output += o; row.reasoning += th
    if (u.context_window) {
      row.contextUsed = Math.max(row.contextUsed, u.context_used || 0)
      row.contextWindow = Math.max(row.contextWindow ?? 0, u.context_window)
    }
    if (u.cost_usd != null) row.cost = Math.round(((row.cost ?? 0) + u.cost_usd) * 1e4) / 1e4
    rows.set(key, row)
  }
  const perModel = [...rows.values()].map(r => ({ ...r, hit: cacheHit(r) }))
    .sort((a, b) => b.input + b.output - (a.input + a.output))
  return {
    runs: runs.length, input, cached, output, reasoning, hit: cacheHit({ input, cached }), peak,
    cost: priced ? Math.round(cost * 1e4) / 1e4 : null, costComplete: runs.length > untracked && priced === runs.length - untracked, perModel, untracked,
  }
}
