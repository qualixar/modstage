// What keeps the pane calm while an agent works. A pane that redraws or scrolls itself every few hundred milliseconds
// swallows clicks (a button is replaced between press and release) and drags the person away from what they are reading
// (a toolbar, Telemetry and Board sit above the transcript, which is what grows). So: follow the transcript only when the
// person's last move was about the transcript, and redraw only when something the pane shows has changed.

/** Actions after which the pane jumps to the transcript's end, once. There is no standing "follow" mode: following needs to
 *  hear every scroll the person makes, and a recording with the Debug section showed the pane being redrawn on nearly every
 *  scroll event while the plugin listened (draws 640 to 1055 against scroll events 756 to 1282, 16 to 20 ms apart) and the
 *  scroll offset jumping back mid-gesture. So the plugin no longer listens to scrolls, and only jumps when the person's own
 *  move is about the transcript: starting or picking a run, sending a message, or pressing ↓ Latest. */
export const jumpsToEnd = (actionType: string): boolean => ['select', 'send', 'launch', 'follow'].includes(actionType)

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

/** What the Debug section shows: how often the pane was drawn, and how often it was asked to scroll. Counters only: reading them
 *  never writes state, so showing them cannot disturb the thing they measure. */
export type Trace = {
  renders: number; renderGapsMs: number[]; lastRenderAt: number
  programmatic: number; boardReads: number; polls: number
  presses: number; lastPress: string   // clicks that reached the plugin, and what the last one asked for
  widths: number[]                      // the last widths (columns) the host reported for the main pane
  scrolls: string[]                     // the last scroll offset/screen rows the engine reported for the main pane
}
/** How far the width may swing and still count as the scrollbar showing or going, not a resize by the person. */
export const SCROLLBAR_SWING = 4
/** The width to lay the pane out at. Claude Code's plugin panel narrows by a few columns when its scrollbar shows: a layout
 *  sized from the width then wraps differently, the scrollbar goes, the panel widens again, and the pane flickers without
 *  end (screenshot, 2.1.345; 0.0.20 did it too). Within a scrollbar-sized swing the narrower width is kept, so both states
 *  draw the same and the loop has nothing to feed on. */
export function stableCols(prev: number, next: number): number {
  if (!Number.isFinite(next) || next <= 0) return prev
  if (prev > 0 && Math.abs(next - prev) <= SCROLLBAR_SWING) return Math.min(prev, next)
  return next
}

export const newTrace = (): Trace => ({ renders: 0, renderGapsMs: [], lastRenderAt: 0, programmatic: 0, boardReads: 0, polls: 0, presses: 0, lastPress: '–', widths: [], scrolls: [] })
export function noteRender(t: Trace, nowMs: number): void {
  if (t.lastRenderAt) t.renderGapsMs = [...t.renderGapsMs, nowMs - t.lastRenderAt].slice(-8)
  t.lastRenderAt = nowMs
  t.renders += 1
}

/** Blank rows at the very end of the pane. The desktop host works out how far the pane may scroll from its own count of
 *  rows, and a pane full of pictures, wrapped button rows and text boxes is taller on screen than that count: in a recording
 *  the pane stopped scrolling with the launcher's task box and Start button still below the edge. The more is open, the
 *  larger the gap between the count and the screen, so the room grows with what is open. */
export function endPadRows(open: { sections: number; launcher: boolean; stream: boolean }): number {
  return Math.min(60, 10 + 6 * open.sections + (open.launcher ? 8 : 0) + (open.stream ? 4 : 0))
}

/** Which build of the pane this is, shown in the footer and in Debug so a screen recording says what was running. Change it with the pane. */
export const BUILD = 'side-panes-7'
