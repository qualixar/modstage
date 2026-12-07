import type { JSX } from 'preact';
import { useState } from 'preact/hooks';
import type { BoardPayload, RunSummary } from '../types';

interface BoardTabProps {
  board?: BoardPayload;
  boardCwd: string;
  scopedRuns: RunSummary[];
  onRefresh: () => Promise<void>;
  onPost: (args: { cwd: string; to: string; kind: string; wake: boolean; body: string }) => Promise<void>;
}

export function BoardTab({
  board,
  boardCwd,
  scopedRuns,
  onRefresh,
  onPost,
}: BoardTabProps): JSX.Element {
  const [to, setTo] = useState<string>('all');
  const [kind, setKind] = useState<string>('info');
  const [wake, setWake] = useState<boolean>(true);
  const [body, setBody] = useState<string>('');
  const [posting, setPosting] = useState<boolean>(false);
  const [boardExpanded, setBoardExpanded] = useState<boolean>(false);
  const [collapsed, setCollapsed] = useState<{ roster: boolean; claims: boolean; messages: boolean; composer: boolean }>({
    roster: false,
    claims: false,
    messages: false,
    composer: false,
  });

  const toggleSec = (k: 'roster' | 'claims' | 'messages' | 'composer') =>
    setCollapsed((prev) => ({ ...prev, [k]: !prev[k] }));

  const bAgents = board?.agents || [];
  const bClaims = board?.claims || [];
  const bOpen = board?.open || [];
  const bLog = board?.log || [];

  const missingTarget = to !== 'all' && !scopedRuns.some((r) => r.id === to);
  const targetValue = to;

  const submit = async () => {
    const trimmed = body.trim();
    if (!trimmed || !boardCwd || posting || missingTarget) return;
    setPosting(true);
    try {
      await onPost({ cwd: boardCwd, to: targetValue, kind, wake, body: trimmed });
      setBody('');
    } finally {
      setPosting(false);
    }
  };

  return (
    <div class={`card feed-wrap ${boardExpanded ? 'expanded' : ''}`} id="pane-board">
      <div class="section-head">
        <div class="section-title">
          Cross-CLI Workspace Board <span class="section-sub mono">{boardCwd || 'No workspace selected'}</span>
        </div>
        <div class="row" style="gap:6px">
          <button type="button" class="btn sm" id="boardRefreshBtn" onClick={() => void onRefresh()}>
            Refresh
          </button>
          <button type="button" class="btn sm" id="boardExpandBtn" onClick={() => setBoardExpanded((v) => !v)}>
            {boardExpanded ? '⤡ Normal' : '⤢ Expand'}
          </button>
        </div>
      </div>

      <div class="feed" id="boardBody">
        <div class="row" style="justify-content:space-between">
          <div class="muted"><strong>Parent-Child Agent Roster ({bAgents.length})</strong></div>
          <button type="button" class="btn sm" data-board-toggle="roster" onClick={() => toggleSec('roster')}>
            {collapsed.roster ? 'Show' : 'Hide'}
          </button>
        </div>
        {!collapsed.roster && (
          bAgents.length > 0 ? (
            bAgents.map((a: any, i: number) => (
              <div key={`${a.run_id || i}`} class="ev">
                <strong>{a.engine}</strong> <span class="mono">{a.run_id}</span> ·{' '}
                <span class={`pill ${a.session === 'this session' ? '' : 'neutral'}`}>{a.session}</span> ·{' '}
                {a.state} {a.doing ? `— ${a.doing}` : ''}
              </div>
            ))
          ) : (
            <div class="muted">No agents on board yet.</div>
          )
        )}

        <div class="row" style="justify-content:space-between;margin-top:6px">
          <div class="muted"><strong>Active File Leases ({bClaims.length})</strong></div>
          <button type="button" class="btn sm" data-board-toggle="claims" onClick={() => toggleSec('claims')}>
            {collapsed.claims ? 'Show' : 'Hide'}
          </button>
        </div>
        {!collapsed.claims && (
          bClaims.length > 0 ? (
            bClaims.map((c: any, i: number) => (
              <div key={`${c.id || i}`} class="ev">
                <strong>{c.holder_name || c.holder}</strong> holds{' '}
                <span class="mono">{c.path || (c.paths || []).join(', ')}</span> ({c.mode})
              </div>
            ))
          ) : (
            <div class="muted">No active file claims.</div>
          )
        )}

        <div class="row" style="justify-content:space-between;margin-top:6px">
          <div class="muted"><strong>Board Messages ({bOpen.length}) &amp; Activity</strong></div>
          <button type="button" class="btn sm" data-board-toggle="messages" onClick={() => toggleSec('messages')}>
            {collapsed.messages ? 'Show' : 'Hide'}
          </button>
        </div>
        {!collapsed.messages && (
          <>
            {bOpen.map((m: any, i: number) => (
              <div key={`${m.id || i}`} class="ev message">
                <strong>{m.sender_name || m.sender || m.from_engine || m.from}</strong> → {m.recipient || m.to} [{m.kind}]: {m.body}
              </div>
            ))}
            {bLog.slice(-12).map((l: string, i: number) => (
              <div key={`log-${i}`} class="ev result">{l}</div>
            ))}
          </>
        )}
      </div>

      <div class="composer-box">
        <div class="row" style="justify-content:space-between">
          <span class="muted"><strong>Post to Board</strong></span>
          <button type="button" class="btn sm" data-board-toggle="composer" onClick={() => toggleSec('composer')}>
            {collapsed.composer ? 'Show' : 'Hide'}
          </button>
        </div>
        {!collapsed.composer && (
          <>
            <div class="row">
              <select
                id="boardToSel"
                value={targetValue}
                onChange={(e) => setTo((e.target as HTMLSelectElement).value)}
              >
                <option value="all">All agents (broadcast)</option>
                {scopedRuns.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name || r.engine} ({r.id})
                  </option>
                ))}
              </select>
              <select
                id="boardKindSel"
                value={kind}
                onChange={(e) => setKind((e.target as HTMLSelectElement).value)}
              >
                <option value="info">info</option>
                <option value="request">request</option>
                <option value="question">question</option>
                <option value="handoff">handoff</option>
              </select>
              <label class="muted" style="display:flex;align-items:center;gap:4px">
                <input
                  type="checkbox"
                  id="boardWakeChk"
                  checked={wake}
                  onChange={(e) => setWake((e.target as HTMLInputElement).checked)}
                />{' '}
                Wake idle agents
              </label>
            </div>
            <div class="composer">
              <input
                type="text"
                id="boardInp"
                placeholder="Steer all agents or a specific CLI on this board…"
                value={body}
                onInput={(e) => setBody((e.target as HTMLInputElement).value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') void submit();
                }}
              />
              <button
                type="button"
                class="btn primary sm"
                id="boardPostBtn"
                disabled={posting || !body.trim() || !boardCwd}
                onClick={() => void submit()}
              >
                {posting ? 'Sending…' : 'Send to Board'}
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
