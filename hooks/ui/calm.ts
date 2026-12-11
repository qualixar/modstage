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

/** How often the "last heard from the bridge" time is written: it only feeds a 10 s resolution "stalled" label. */
export const SEEN_EVERY_MS = 5000
