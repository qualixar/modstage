import type { JSX } from 'preact';
import { useState } from 'preact/hooks';
import type { PendingApproval, RunSummary, StatePayload, TabId } from '../types';
import { classifyRun, LogoMark } from '../utils';
import { kpiCounts } from '../kpi';
import { wall } from '../studio';

interface TopBarProps {
  tab: TabId;
  onTab: (t: TabId) => void;
  workspaceFilter: string;
  onWorkspaceChange: (ws: string) => void;
  sessionId: string;
  onSessionChange: (sid: string) => void;
  workspaces: string[];
  state: StatePayload;
  scopedRuns: RunSummary[];
  hostSubagents: RunSummary[];
  scopedInbox: PendingApproval[];
  error: string;
  ageS: number;
  restarting?: boolean;
  onRestartBridge?: () => void;
  onRefresh?: () => void;
  statsHidden?: boolean;
  onToggleStats?: () => void;
}

export function TopBar({
  tab,
  onTab,
  workspaceFilter,
  onWorkspaceChange,
  sessionId,
  onSessionChange,
  workspaces,
  state,
  scopedRuns,
  hostSubagents,
  scopedInbox,
  error,
  ageS,
  restarting = false,
  onRestartBridge,
  onRefresh,
  statsHidden = false,
  onToggleStats,
}: TopBarProps): JSX.Element {
  const [confirmRestart, setConfirmRestart] = useState<boolean>(false);
  const classed = (r: RunSummary) => ({ ...classifyRun(r), status: r.status });
  const kpi = kpiCounts(scopedRuns.map(classed), hostSubagents.map(classed));
  const { cliWorking, subWorking, working, cliReady, failed } = kpi;
  const needsYou = scopedInbox.length;
  const mediaCount = wall(scopedRuns).length;
  const cliOpen = cliReady;
  const cliCompleted = kpi.cliFinished;
  const subCompleted = kpi.subFinished;
  const completed = kpi.finished;
  const knownCosts = scopedRuns.map((r) => r.usage?.cost_usd).filter((c): c is number => c != null);
  const scopeCost = knownCosts.length ? knownCosts.reduce((a, b) => a + b, 0) : null;
  const costComplete = scopedRuns.length > 0 && knownCosts.length === scopedRuns.length;

  const hs = state.telemetry?.host_session;
  const recentSessions = hs?.recent_sessions || [];
  const wsRunCount = state.telemetry?.scope?.workspace_run_count ?? scopedRuns.length;
  const resolvedWsLabel =
    state.telemetry?.scope?.resolved_workspace_label ||
    hs?.workspace_label ||
    (state.cwd ? state.cwd.split('/').pop() || state.cwd : '');
  const autoTitle =
    hs?.available && hs.title
      ? hs.title.length > 22
        ? `${hs.title.slice(0, 22)}…`
        : hs.title
      : '';
  const boardAgentsCount = state.board?.agents?.length || 0;
  const activeTotal = working + cliOpen;
  const pillParts: string[] = [
    working ? `${working} working` : cliOpen ? `${cliOpen} ready` : 'idle',
  ];
  if (activeTotal > 0 && working > 0 && cliOpen > 0) {
    pillParts.push(`${cliOpen} ready`);
  }
  // the pill already says "ready" for runs waiting on the next message, so "done" is the rest of the finished ones
  if (completed - cliOpen > 0) {
    pillParts.push(`${completed - cliOpen} done`);
  }
  pillParts.push(`${ageS}s`);

  return (
    <>
      <div class="card topbar">
        <div class="topbar-row">
          <div class="brand">
            <LogoMark />
            <span>ModStage</span>
            <span class={`pill ${error ? 'bad' : needsYou ? 'warn' : ''}`}>
              <span class="live-dot" aria-hidden="true" />
              {error ? 'bridge error' : pillParts.join(' · ')}
            </span>
          </div>

          <div class="tabs" role="tablist" aria-label="ModStage views">
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'stage'}
              class={`tab ${tab === 'stage' ? 'active' : ''}`}
              data-tab="stage"
              onClick={() => onTab('stage')}
            >
              Stage
              {(working > 0 || needsYou > 0) && (
                <span class="tab-badge">{needsYou > 0 ? `!${needsYou}` : working}</span>
              )}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'studio'}
              class={`tab ${tab === 'studio' ? 'active' : ''}`}
              data-tab="studio"
              onClick={() => onTab('studio')}
            >
              Studio
              {mediaCount > 0 && <span class="tab-badge">{mediaCount}</span>}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'board'}
              class={`tab ${tab === 'board' ? 'active' : ''}`}
              data-tab="board"
              onClick={() => onTab('board')}
            >
              Board
              {boardAgentsCount > 0 && <span class="tab-badge">{boardAgentsCount}</span>}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'telemetry'}
              class={`tab ${tab === 'telemetry' ? 'active' : ''}`}
              data-tab="telemetry"
              onClick={() => onTab('telemetry')}
            >
              Telemetry
            </button>
          </div>
        </div>

        <div class="scope-bar">
          <span class="muted" style="font-weight:700;letter-spacing:.04em;text-transform:uppercase;font-size:10px">Scope</span>
          <select
            id="wsSel"
            class="scope-sel"
            aria-label="Workspace scope"
            title="Filter by workspace folder (auto follows active session)"
            value={workspaceFilter}
            onChange={(e) => onWorkspaceChange((e.target as HTMLSelectElement).value)}
          >
            <option value="">
              {resolvedWsLabel ? `${resolvedWsLabel} (auto)` : 'Auto · workspace'}
            </option>
            {workspaces.length > 1 && (
              <option value="__all__">All workspaces ({workspaces.length})</option>
            )}
            {workspaces.map((w) => (
              <option key={w} value={w}>
                {w.split('/').pop() || w}
              </option>
            ))}
          </select>

          <span class="scope-sep" aria-hidden="true">›</span>

          <select
            id="sessionSel"
            class="scope-sel"
            aria-label="Session scope"
            title="Filter by Antigravity host session"
            value={sessionId}
            onChange={(e) => onSessionChange((e.target as HTMLSelectElement).value)}
          >
            <option value="">
              {autoTitle
                ? `Auto · ${autoTitle}`
                : `Auto · latest active${hs?.available && hs.short_id ? ` (${hs.short_id})` : ''}`}
            </option>
            <option value="__all__">
              All sessions{resolvedWsLabel && workspaceFilter !== '__all__' ? ` in ${resolvedWsLabel}` : ''} ({wsRunCount})
            </option>
            {recentSessions.map((rs) => {
              const dot = rs.running ? '● ' : '';
              const title = rs.title.length > 26 ? `${rs.title.slice(0, 26)}…` : rs.title;
              const childLabel = rs.child_runs ? ` · ${rs.child_runs}r` : '';
              return (
                <option key={rs.id} value={rs.id}>
                  {dot}{title} ({rs.short_id}){childLabel}
                </option>
              );
            })}
          </select>

          {onRefresh && (
            <button
              type="button"
              class="btn sm"
              id="refreshScopeBtn"
              title="Force refresh telemetry, subagents, and CLI runs for this scope"
              onClick={onRefresh}
            >
              ↻
            </button>
          )}

          {onToggleStats && (
            <button
              type="button"
              class="btn sm"
              id="toggleStatsBtn"
              style={onRefresh ? '' : 'margin-left:auto'}
              onClick={onToggleStats}
            >
              {statsHidden ? 'Show KPIs' : 'Hide KPIs'}
            </button>
          )}
        </div>
      </div>

      {(error || state.bridge_upgrade_pending) && (
        <div class={`ev ${error ? 'error' : 'warning'}`} style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">
          <span>
            {error || 'ModStage bridge update pending (live CLI runs detected). Restart when ready to activate unified telemetry.'}
          </span>
          {onRestartBridge && (
            confirmRestart ? (
              <span class="row" style="gap:4px">
                <span class="muted">Live CLI runs across sessions will stop.</span>
                <button
                  type="button"
                  class="btn danger sm"
                  disabled={restarting}
                  onClick={() => {
                    setConfirmRestart(false);
                    onRestartBridge();
                  }}
                >
                  {restarting ? 'Restarting…' : 'Confirm restart'}
                </button>
                <button type="button" class="btn sm" onClick={() => setConfirmRestart(false)}>
                  Cancel
                </button>
              </span>
            ) : (
              <button
                type="button"
                class="btn sm"
                disabled={restarting}
                onClick={() => {
                  if (cliWorking > 0 || state.bridge_upgrade_pending) {
                    setConfirmRestart(true);
                  } else {
                    onRestartBridge();
                  }
                }}
              >
                {restarting ? 'Restarting…' : 'Restart bridge'}
              </button>
            )
          )}
        </div>
      )}

      {!statsHidden && (
        <div class="stats">
          <div class="stat st-work">
            <div class="k"><span class={`dot ${working > 0 ? 'pulse' : ''}`} style="background:var(--run)" />WORKING</div>
            <div class="v">
              {working}
              {hostSubagents.length > 0 && working > 0 && (
                <span class="muted mono" style="font-size:10px;font-weight:500;margin-left:5px">
                  {cliWorking} CLI · {subWorking} sub
                </span>
              )}
            </div>
          </div>
          <div class="stat st-need">
            <div class="k"><span class="dot" style="background:var(--warn)" />NEEDS YOU</div>
            <div class="v">{needsYou}</div>
          </div>
          <div class="stat st-done">
            <div class="k"><span class="dot" style="background:var(--ok)" />FINISHED</div>
            <div class="v">
              {completed}
              {(hostSubagents.length > 0 || cliReady > 0 || failed > 0) && (
                <span class="muted mono" style="font-size:10px;font-weight:500;margin-left:5px">
                  {cliCompleted} CLI · {subCompleted} sub{cliReady + failed > 0 ? ` · incl. ${[cliReady > 0 ? `${cliReady} ready` : '', failed > 0 ? `${failed} failed` : ''].filter(Boolean).join(', ')}` : ''}
                </span>
              )}
            </div>
          </div>
          <div class="stat st-cost">
            <div class="k"><span class="dot" style="background:var(--teal)" />SPEND</div>
            <div class="v">{scopeCost != null ? `$${scopeCost.toFixed(3)}${costComplete ? '' : '+'}` : 'n/a'}</div>
          </div>
        </div>
      )}
    </>
  );
}
