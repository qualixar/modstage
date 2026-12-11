// What keeps the pane calm while an agent works. A pane that redraws or scrolls itself every few hundred milliseconds
// swallows clicks (a button is replaced between press and release) and drags the person away from what they are reading
// (a toolbar, Telemetry and Board sit above the transcript, which is what grows). So: follow the transcript only when the
// person's last move was about the transcript, and redraw only when something the pane shows has changed.

/** Actions that leave the pane following the transcript's end: they are about the transcript itself or start a run. Every
 *  other press (a block toggle, a filter, the launcher, the board, Models, Restart) is the person working near the top
 *  of the pane, so the pane stops following until they press ↓ Latest, scroll to the end or pick a run. */
const KEEPS_FOLLOWING = new Set(['select', 'send', 'jump', 'interrupt', 'decide', 'launch', 'toggle', 'confirmClose', 'close', 'follow'])
export const releasesPane = (actionType: string): boolean => !KEEPS_FOLLOWING.has(actionType)

/** A run list's identity for redraw purposes: elapsed time moves in 15 s steps (the head shows it in coarser steps still),
 *  everything else exactly. A poll that brings the same signature changes nothing on screen, so it is not written. */
export const runsSig = (list: Array<{ elapsed_s?: number }>): string =>
  JSON.stringify(list.map(r => ({ ...r, elapsed_s: Math.floor((r.elapsed_s || 0) / 15) })))

/** Whether the redraw clock should tick: only for the terminal's own text spinner. The desktop head is one still picture
 *  and an animated terminal head runs its own client; neither needs the pane redrawn four times a second. */
export const clockWanted = (animated: boolean, drawsVector: boolean): boolean => !animated && !drawsVector

/** How often the "last heard from the bridge" time is written: it only feeds the live / stalled label. */
export const SEEN_EVERY_MS = 5000
/** The header says "live" while the bridge was heard from this recently. Must stay above SEEN_EVERY_MS plus a poll, or a
 *  healthy bridge would read as stalled between two writes. */
export const LIVE_WITHIN_S = 12

/** What a scroll the person made means for following, and whether anything has to be written for it. A host sends these
 *  many times a second while a trackpad moves; a write per event redraws the pane per event, and a redraw puts the scroll
 *  position back where the draw began, so the pane can then never be scrolled. Only a change of state is written. */
export function scrollDecision(now: { following: boolean; lastOffset: number },
                               e: { offset?: number; bodyRows?: number; contentRows?: number }): { following: boolean; lastOffset: number; write: boolean } {
  const has = typeof e.offset === 'number'
  const up = has && (e.offset as number) < now.lastOffset
  const lastOffset = has ? (e.offset as number) : now.lastOffset
  const atEnd = !up && ((e.contentRows ?? 0) <= (e.bodyRows ?? 0) || (e.offset ?? 0) + (e.bodyRows ?? 0) >= (e.contentRows ?? 0))
  return { following: atEnd, lastOffset, write: atEnd !== now.following }
}

/** A board's identity for redraw purposes: what the Board section shows. Not the agents' heartbeat times: reading the board
 *  moves this session's own heartbeat, so every read would otherwise look like a change and redraw the pane. */
export function boardSig(b: { workspace?: string; agents?: Array<Record<string, any>>; claims?: Array<Record<string, any>>; log?: string[]; mail?: Array<Record<string, any>>; error?: string }): string {
  return JSON.stringify({
    w: b.workspace, e: b.error,
    a: (b.agents ?? []).map(a => [a.run_id, a.engine, a.state, a.doing, a.label, a.session, a.via]),
    c: (b.claims ?? []).map(c => [c.path, c.mode, c.holder_name, c.expired]),
    l: b.log, m: (b.mail ?? []).map(m => [m.kind, m.from_name, m.body]),
  })
}

/** What the Debug section shows: how often the pane was drawn and scrolled, and by whom. Counters only: reading them
 *  never writes state, so showing them cannot disturb the thing they measure. */
export type Trace = {
  renders: number; renderGapsMs: number[]; lastRenderAt: number
  scrollEvents: number; byOrigin: Record<string, number>; lastScrolls: string[]
  programmatic: number; boardReads: number; polls: number
}
export const newTrace = (): Trace => ({ renders: 0, renderGapsMs: [], lastRenderAt: 0, scrollEvents: 0, byOrigin: {}, lastScrolls: [], programmatic: 0, boardReads: 0, polls: 0 })
export function noteRender(t: Trace, nowMs: number): void {
  if (t.lastRenderAt) t.renderGapsMs = [...t.renderGapsMs, nowMs - t.lastRenderAt].slice(-8)
  t.lastRenderAt = nowMs
  t.renders += 1
}
export function noteScroll(t: Trace, e: { origin?: { kind?: string }; offset?: number; bodyRows?: number; contentRows?: number }): void {
  const kind = String(e.origin?.kind ?? 'none')
  t.scrollEvents += 1
  t.byOrigin = { ...t.byOrigin, [kind]: (t.byOrigin[kind] ?? 0) + 1 }
  t.lastScrolls = [...t.lastScrolls, `${kind} @${e.offset ?? '?'} body ${e.bodyRows ?? '?'} content ${e.contentRows ?? '?'}`].slice(-6)
}

/** Blank rows at the very end of the pane. The desktop host works out how far the pane may scroll from its own count of
 *  rows, and a pane full of pictures, wrapped button rows and text boxes is taller on screen than that count: in a recording
 *  the pane stopped scrolling with the launcher's task box and Start button still below the edge. The more is open, the
 *  larger the gap between the count and the screen, so the room grows with what is open. */
export function endPadRows(open: { sections: number; launcher: boolean; stream: boolean }): number {
  return Math.min(60, 10 + 6 * open.sections + (open.launcher ? 8 : 0) + (open.stream ? 4 : 0))
}
