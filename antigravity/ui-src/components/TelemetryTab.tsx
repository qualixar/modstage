import type { JSX } from 'preact';
import { useState } from 'preact/hooks';
import type { RunSummary, TelemetryPayload } from '../types';
import { kNum, safeHex } from '../utils';

interface TelemetryTabProps {
  telemetry?: TelemetryPayload;
  runs: RunSummary[];
  workspaces: string[];
  workspaceFilter: string;
  sessionId: string;
  onSelectWorkspace: (ws: string) => void;
  onSelectSession: (sid: string) => void;
  ageS: number;
}

export function TelemetryTab({
  telemetry,
  runs,
  workspaces,
  workspaceFilter,
  sessionId,
  onSelectWorkspace,
  onSelectSession,
  ageS,
}: TelemetryTabProps): JSX.Element {
  const [collapsed, setCollapsed] = useState<{ host: boolean; child: boolean; env: boolean }>({
    host: false,
    child: false,
    env: false,
  });

  const toggle = (k: 'host' | 'child' | 'env') =>
    setCollapsed((prev) => ({ ...prev, [k]: !prev[k] }));

  if (!telemetry) {
    return (
      <div class="card feed-wrap" id="pane-telemetry">
        <div class="muted">Loading telemetry…</div>
      </div>
    );
  }

  const hs = telemetry.host_session;
  const agg = telemetry.aggregate;
  const perModel = telemetry.per_model || [];
  const hostPct = hs?.context_pct != null ? Math.min(100, Math.round(hs.context_pct)) : 0;
  const bnPct = hs?.bottleneck_pct != null ? Math.min(100, Math.round(hs.bottleneck_pct)) : hostPct;
  const effectivePct = Math.max(hostPct, bnPct);
  const hasBottleneck = Boolean(hs?.bottleneck_window && hs?.context_window && hs.bottleneck_window < hs.context_window);
  const isOrch = Boolean(hs?.orchestrator_mode);
  const isCompacted = Boolean(hs?.compacted);
  const hostBarCol = isCompacted
    ? 'var(--teal)'
    : effectivePct >= 80
      ? 'var(--bad)'
      : effectivePct >= 55
        ? 'var(--warn)'
        : 'var(--teal)';
  const shortBnModel = (hs?.bottleneck_model || 'planner').replace(/^gemini-\d+-/, '');
  const shortLastModel = (hs?.last_model || '').replace(/^gemini-\d+-/, '');
  const compactAt = hs?.compact_at || (hs?.bottleneck_window ? Math.round(hs.bottleneck_window * 0.8) : 0);
  const childRunCount = telemetry.scope?.run_count ?? runs.length;
  const childHasTokens = (agg?.input || 0) > 0;
  const scopeLabel = telemetry.scope?.label || 'All workspaces';
  const sessionLabel =
    sessionId === '__all__'
      ? 'All sessions'
      : hs?.available
        ? `${hs.title || hs.short_id} (${hs.short_id})`
        : 'Auto';

  return (
    <div class="pane-scroll" id="pane-telemetry">
      <div class="card">
        <div class="section-head" style="margin-bottom:0">
          <div class="section-title">ModStage Session &amp; Environment Telemetry</div>
          <span class="muted" id="telFresh">
            Scope: {scopeLabel} › {sessionLabel} · Updated {ageS}s ago
          </span>
        </div>
      </div>

      <div class="pane-scroll" id="telemetryBody">
        {hs && (
          <div class="card">
            <div class="section-head" style={`margin-bottom:${collapsed.host ? '0' : '6px'}`}>
              <div class="section-title">
                Antigravity Host Session
                {hs.available && hs.short_id && <span class="pill neutral mono">{hs.short_id}</span>}
                {hs.available && hs.subagents ? (
                  <span class="pill">
                    +{hs.subagents} subagent{hs.subagents === 1 ? '' : 's'}
                    {hs.subagents_working ? ` (${hs.subagents_working} working)` : ''}
                  </span>
                ) : null}
                {hs.available && isOrch && <span class="pill neutral">Orchestrator</span>}
                {hs.available && isCompacted && <span class="pill">Compacted</span>}
                {hs.available && hs.last_cache_hit_pct != null && !isCompacted && (
                  <span class="pill">{hs.last_cache_hit_pct}% hit</span>
                )}
                {hs.available && hs.compact_recommended && (
                  <span
                    class={`pill ${bnPct >= 80 ? 'bad' : 'warn'}`}
                    title={`Tightest active model ${hs.bottleneck_model || 'planner'} is at ${bnPct}% of ${kNum(hs.bottleneck_window)}`}
                  >
                    ⚠ Compact · {shortBnModel} {bnPct}%
                  </span>
                )}
              </div>
              <button
                type="button"
                class="btn sm"
                data-collapse="host"
                onClick={() => toggle('host')}
              >
                {collapsed.host ? 'Show' : 'Hide'}
              </button>
            </div>

            {!collapsed.host && (
              hs.available ? (
                <>
                  <div style="font-weight:600;font-size:12px;margin-bottom:4px">
                    {hs.title}{' '}
                    <span class="muted mono">
                      · {hs.workspace_label || 'host'} · {hs.last_model || 'orchestrator'}
                    </span>
                  </div>
                  <div
                    class="ctx-bar"
                    style="margin-bottom:5px"
                    title={
                      isOrch && hs.bottleneck_window
                        ? `${shortBnModel} limit ${bnPct}% (${kNum(hs.context_used)}/${kNum(hs.bottleneck_window)}) · compact ~${kNum(compactAt)}${hs.context_window && hs.context_window !== hs.bottleneck_window ? ` · ${shortLastModel || 'exec'} ${hostPct}%/${kNum(hs.context_window)}` : ''}`
                        : `Host context ${hostPct}% (${kNum(hs.context_used)} / ${kNum(hs.context_window)})`
                    }
                  >
                    <div class="ctx-seg" style={`width:${effectivePct}%;background:${hostBarCol}`} />
                  </div>
                  <div class="mono muted" style="margin-bottom:6px">
                    {isCompacted ? (
                      <>
                        Post-compact ~{kNum(hs.context_used)}/{kNum(hs.context_window)} ({hostPct}%)
                      </>
                    ) : isOrch && hasBottleneck && hs.bottleneck_window ? (
                      <>
                        {shortBnModel} limit {bnPct}% ({kNum(hs.context_used)}/{kNum(hs.bottleneck_window)}) · compact ~{kNum(compactAt)}
                        {hs.context_window && hs.context_window !== hs.bottleneck_window
                          ? ` · ${shortLastModel || 'exec'} ${hostPct}%/${kNum(hs.context_window)}`
                          : ''}
                      </>
                    ) : (
                      <>
                        Ctx {hostPct}% ({kNum(hs.context_used)}/{kNum(hs.context_window)}) · compact ~{kNum(compactAt)}
                      </>
                    )}{' '}
                    · {hs.totals?.calls || 0} calls · in{' '}
                    {kNum(hs.totals?.total_in || 0)} ({kNum(hs.totals?.cache_read || 0)} cached,{' '}
                    {kNum(hs.totals?.fresh_in || 0)} fresh) · out {kNum(hs.totals?.output || 0)}
                    {hs.session_cache_hit_pct != null ? ` · avg ${hs.session_cache_hit_pct}% hit` : ''}
                    {hs.compactions ? ` · ${hs.compactions} compact${hs.compactions === 1 ? '' : 's'}` : ''}
                  </div>
                  {(hs.per_model || []).length > 0 && (
                    <div style="display:flex;flex-direction:column;gap:3px;margin-bottom:8px">
                      {(hs.per_model || []).map((hm) => {
                        const isActiveModel = hm.active !== false;
                        const mPct = hm.current_context_pct != null ? Math.min(100, Math.round(hm.current_context_pct)) : null;
                        const lastPct = hm.last_context_pct != null ? Math.min(100, Math.round(hm.last_context_pct)) : null;
                        const mCol = mPct == null ? 'var(--muted)' : mPct >= 80 ? 'var(--bad)' : mPct >= 55 ? 'var(--warn)' : 'var(--teal)';
                        return (
                          <div key={hm.model} class="kv" style={isActiveModel ? '' : 'opacity:0.72'}>
                            <span>
                              <strong class="mono">{hm.model}</strong>{' '}
                              <span class="muted">({hm.calls} calls)</span>{' '}
                              {isActiveModel ? (
                                <span class="pill" style="font-size:9px;padding:1px 5px">active</span>
                              ) : (
                                <span class="pill neutral" style="font-size:9px;padding:1px 5px">switched</span>
                              )}
                            </span>
                            <span class="mono muted">
                              {isActiveModel && mPct != null ? (
                                <>
                                  <span style={`color:${mCol};font-weight:600`}>
                                    ctx {mPct}%/{kNum(hm.context_window)}
                                  </span>{' '}
                                  ·{' '}
                                </>
                              ) : !isActiveModel && lastPct != null ? (
                                <>
                                  <span>last {lastPct}%/{kNum(hm.context_window)}</span> ·{' '}
                                </>
                              ) : null}
                              in {kNum(hm.total_in)} · {hm.cache_hit_pct != null ? `${hm.cache_hit_pct}% hit` : 'n/a'} · out{' '}
                              {kNum(hm.output)}
                            </span>
                          </div>
                        );
                      })}
                    </div>
                  )}
                  {(hs.recent_sessions || []).length > 0 && (
                    <div>
                      <div class="muted" style="font-weight:700;margin-bottom:3px">
                        Sessions in {scopeLabel} ({(hs.recent_sessions || []).length})
                      </div>
                      {(hs.recent_sessions || []).map((rs) => {
                        const isActive = rs.id === hs.conversation_id && sessionId !== '__all__';
                        return (
                          <button
                            key={rs.id}
                            type="button"
                            class={`kv-btn ${isActive ? 'active' : ''}`}
                            onClick={() => onSelectSession(rs.id)}
                          >
                            <span>
                              <strong class="mono">{rs.short_id}</strong> {rs.title}
                            </span>
                            <span class="muted mono">
                              {[
                                rs.child_runs ? `${rs.child_runs} CLI` : '',
                                rs.subagents ? `${rs.subagents} sub` : '',
                                `${rs.steps} steps`,
                              ]
                                .filter(Boolean)
                                .join(' · ')}
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  )}
                </>
              ) : (
                <div class="muted">{hs.reason || 'Host telemetry unavailable.'}</div>
              )
            )}
          </div>
        )}

        <div class="card">
          <div class="section-head" style={`margin-bottom:${collapsed.child ? '0' : '6px'}`}>
            <div class="section-title">
              ModStage Child-CLI Runs ({childRunCount})
              {childRunCount > 0 && childHasTokens && agg?.cache_hit_pct != null ? (
                <span class="pill">{agg.cache_hit_pct}% cache hit</span>
              ) : (
                <span class="pill neutral">{childRunCount === 0 ? 'no CLI runs' : 'cache n/a'}</span>
              )}
            </div>
            <button
              type="button"
              class="btn sm"
              data-collapse="child"
              onClick={() => toggle('child')}
            >
              {collapsed.child ? 'Show' : 'Hide'}
            </button>
          </div>

          {!collapsed.child && (
            <>
              <div class="mono muted">
                in {kNum(agg?.input || 0)} ({kNum(agg?.cached || 0)} cached,{' '}
                {kNum(agg?.uncached ?? Math.max(0, (agg?.input || 0) - (agg?.cached || 0)))} fresh) · out{' '}
                {kNum(agg?.output || 0)}
                {agg?.reasoning ? ` · think ${kNum(agg.reasoning)}` : ''}
                {agg?.peak_context_pct != null ? ` · peak ctx ${agg.peak_context_pct}%` : ''} ·{' '}
                {agg?.cost_usd != null ? `$${agg.cost_usd.toFixed(4)}${agg.cost_complete ? '' : '+'}` : 'cost n/a'}
              </div>
              {perModel.length > 0 && (
                <div style="margin-top:8px;display:flex;flex-direction:column;gap:4px">
                  {perModel.map((pm) => (
                    <div key={`${pm.engine}:${pm.model}`} class="kv">
                      <span>
                        <span class="dot" style={`background:${safeHex(pm.color)}`} />{' '}
                        <strong>{pm.name}</strong> <span class="mono muted">{pm.model}</span> ({pm.runs})
                      </span>
                      <span class="mono muted">
                        in {kNum(pm.input)} · {pm.cache_hit_pct != null ? `${pm.cache_hit_pct}% hit` : 'n/a'} ·{' '}
                        {pm.cost_usd != null ? `$${pm.cost_usd.toFixed(4)}` : 'n/a'}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </>
          )}
        </div>

        <div class="card">
          <div class="section-head" style={`margin-bottom:${collapsed.env ? '0' : '6px'}`}>
            <div class="section-title">Workspace &amp; Host Environment</div>
            <button
              type="button"
              class="btn sm"
              data-collapse="env"
              onClick={() => toggle('env')}
            >
              {collapsed.env ? 'Show' : 'Hide'}
            </button>
          </div>

          {!collapsed.env && (
            <div class="grid2">
              <div>
                <div class="kv">
                  <span>Instructions &amp; Rules</span>
                  <strong>{telemetry.instructions?.count || 0} files (~{kNum(telemetry.instructions?.est_tokens)} tok)</strong>
                </div>
                <div class="kv"><span>MCP Servers</span><strong>{telemetry.mcp_servers?.count || 0}</strong></div>
                <div class="kv"><span>Installed Plugins</span><strong>{telemetry.plugins?.count || 0}</strong></div>
                <div class="kv"><span>Installed Skills</span><strong>{telemetry.skills?.count || 0}</strong></div>
                <div class="kv">
                  <span>SuperLocalMemory Mesh</span>
                  <strong>{telemetry.slm?.state || 'local'}</strong>
                </div>
              </div>
              <div>
                <div class="section-title" style="margin-bottom:4px">Tracked Workspaces ({workspaces.length})</div>
                {workspaces.length > 0 ? (
                  workspaces.map((w) => (
                    <button
                      key={w}
                      type="button"
                      class={`kv-btn ${workspaceFilter === w ? 'active' : ''}`}
                      onClick={() => onSelectWorkspace(w)}
                    >
                      <span class="mono">{w.split('/').pop() || w}</span>
                      <span class="muted">
                        {runs.filter((r) => r.cwd === w || r.cwd.startsWith(`${w}/`)).length} runs
                      </span>
                    </button>
                  ))
                ) : (
                  <div class="muted">No project workspaces tracked yet.</div>
                )}
                <div class="muted mono" style="margin-top:6px">
                  Rules: {(telemetry.instructions?.files || []).join(', ') || 'none'}
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
