import type { JSX } from 'preact';
import { useEffect, useState } from 'preact/hooks';
import type { AgentInfo, EventRow, PendingApproval, RunSummary, StatePayload } from '../types';
import { kNum, RobotAvatar, safeHex, usageMetrics } from '../utils';
import { LiveStream } from './LiveStream';

interface StageTabProps {
  state: StatePayload;
  scopedRuns: RunSummary[];
  hostSubagents: RunSummary[];
  scopedInbox: PendingApproval[];
  selectedRunId: string;
  onSelectRun: (runId: string) => void;
  events: EventRow[];
  partial: string;
  workspaceFilter: string;
  sessionId: string;
  scopePending?: boolean;
  onShowAllSessionRuns: () => void;
  onStartRun: (args: {
    engine: string;
    prompt: string;
    cwd?: string;
    model?: string;
    effort?: string;
    autonomy: 'ask' | 'auto';
  }) => Promise<void>;
  onSend: (runId: string, text: string, now?: boolean) => Promise<void>;
  onInterrupt: (runId: string) => Promise<void>;
  onCloseRun: (runId: string) => Promise<void>;
  onDecide: (runId: string, approvalId: string, choice: 'allow' | 'allow_session' | 'deny') => Promise<void>;
  onRefreshModels: () => Promise<void>;
  streamExpanded?: boolean;
  onToggleExpandStream?: () => void;
}

function getEffortsFor(spec: AgentInfo | undefined, modelId: string): { efforts: string[]; def: string } {
  if (!spec) return { efforts: [], def: 'default' };
  const mSpec = spec.models?.find((m) => m.id === modelId);
  const efforts = (mSpec?.efforts?.length ? mSpec.efforts : spec.efforts) || [];
  const def = mSpec?.default_effort || spec.default_effort || 'default';
  return { efforts, def };
}

export function StageTab({
  state,
  scopedRuns,
  hostSubagents,
  scopedInbox,
  selectedRunId,
  onSelectRun,
  events,
  partial,
  workspaceFilter,
  sessionId,
  scopePending = false,
  onShowAllSessionRuns,
  onStartRun,
  onSend,
  onInterrupt,
  onCloseRun,
  onDecide,
  onRefreshModels,
  streamExpanded = false,
  onToggleExpandStream,
}: StageTabProps): JSX.Element {
  const [launcherOpen, setLauncherOpen] = useState<boolean>(true);
  const [userToggledLauncher, setUserToggledLauncher] = useState<boolean>(false);
  const [runsOpen, setRunsOpen] = useState<boolean>(true);
  const [subsOpen, setSubsOpen] = useState<boolean>(true);
  const [detailsOpen, setDetailsOpen] = useState<boolean>(true);
  const [pickedAgent, setPickedAgent] = useState<string>('');
  const [model, setModel] = useState<string>('');
  const [effort, setEffort] = useState<string>('');
  const [autonomy, setAutonomy] = useState<'ask' | 'auto'>('ask');
  const [cwdDraft, setCwdDraft] = useState<string>('');
  const [prompt, setPrompt] = useState<string>('');
  const [starting, setStarting] = useState<boolean>(false);
  const [refreshingModels, setRefreshingModels] = useState<boolean>(false);
  const [decidingId, setDecidingId] = useState<string>('');
  const [confirmCloseId, setConfirmCloseId] = useState<string>('');

  useEffect(() => {
    setCwdDraft('');
  }, [workspaceFilter]);

  useEffect(() => {
    if (!userToggledLauncher && scopedRuns.length > 0 && launcherOpen) {
      setLauncherOpen(false);
    }
  }, [scopedRuns.length, userToggledLauncher, launcherOpen]);

  const effectiveCwd = cwdDraft || workspaceFilter || state.cwd || state.telemetry?.host_session?.workspace || '';
  const spec = state.agents.find((a) => a.id === pickedAgent);
  const { efforts, def: defaultEffort } = getEffortsFor(spec, model);
  const wsRunCount = state.telemetry?.scope?.workspace_run_count ?? 0;

  const selRun =
    scopedRuns.find((r) => r.id === selectedRunId) ||
    hostSubagents.find((r) => r.id === selectedRunId) ||
    (state.detail?.run &&
    (scopedRuns.some((r) => r.id === state.detail!.run.id) || hostSubagents.some((r) => r.id === state.detail!.run.id))
      ? state.detail.run
      : undefined);

  const handlePickAgent = (id: string) => {
    if (pickedAgent === id) {
      setPickedAgent('');
      return;
    }
    setPickedAgent(id);
    setModel('');
    setEffort('');
  };

  const handleStart = async () => {
    if (!spec || !prompt.trim() || starting) return;
    setStarting(true);
    try {
      await onStartRun({
        engine: spec.id,
        prompt: prompt.trim(),
        cwd: effectiveCwd.trim() || undefined,
        model: model.trim() || undefined,
        effort: effort.trim() || undefined,
        autonomy,
      });
      setPrompt('');
      setPickedAgent('');
    } finally {
      setStarting(false);
    }
  };

  return (
    <div class={`stage-layout ${streamExpanded ? 'expanded' : ''}`}>
      <div class="stage-side">
      {scopedInbox.map((p) => (
        <div key={p.id} class="inbox-card">
          <div class="row" style="justify-content:space-between">
            <strong>⚑ Needs you · {p.engine} ({p.kind})</strong>
            <span class="muted mono">{p.run_id}</span>
          </div>
          <div class="mono">{p.title}</div>
          {p.detail && <div class="muted mono">{p.detail}</div>}
          <div class="row">
            <button
              type="button"
              class="btn ok sm"
              disabled={scopePending || decidingId === p.id}
              onClick={() => {
                setDecidingId(p.id);
                void onDecide(p.run_id, p.id, 'allow').finally(() => setDecidingId(''));
              }}
            >
              Allow
            </button>
            <button
              type="button"
              class="btn sm"
              disabled={scopePending || decidingId === p.id}
              onClick={() => {
                setDecidingId(p.id);
                void onDecide(p.run_id, p.id, 'allow_session').finally(() => setDecidingId(''));
              }}
            >
              Allow for run
            </button>
            <button
              type="button"
              class="btn danger sm"
              disabled={scopePending || decidingId === p.id}
              onClick={() => {
                setDecidingId(p.id);
                void onDecide(p.run_id, p.id, 'deny').finally(() => setDecidingId(''));
              }}
            >
              Deny
            </button>
          </div>
        </div>
      ))}

      {!streamExpanded && (
        <div class="card">
        <div class="section-head" style={`margin-bottom:${launcherOpen ? '8px' : '0'}`}>
          <div class="section-title">
            Start an agent <span class="section-sub">pick one, describe the task, press Start</span>
          </div>
          <div class="row">
            <button
              type="button"
              class="btn sm"
              id="refreshModelsBtn"
              title="Refresh dynamic CLI model lists"
              onClick={() => {
                setRefreshingModels(true);
                void onRefreshModels().finally(() => setRefreshingModels(false));
              }}
            >
              {refreshingModels ? '↻ …' : '↻ Models'}
            </button>
            <button
              type="button"
              class="btn sm"
              id="toggleLauncherBtn"
              onClick={() => {
                setUserToggledLauncher(true);
                setLauncherOpen((v) => !v);
              }}
            >
              {launcherOpen ? 'Hide' : '+ New Run'}
            </button>
          </div>
        </div>

        {launcherOpen && (
          <div id="launcherBody">
            <div class="agents-grid" id="agentsGrid">
              {state.agents.map((a) => {
                const activeRun = scopedRuns.find(
                  (r) => r.engine === a.id && (r.status === 'running' || r.status === 'starting'),
                );
                const st = !a.installed ? 'ended' : activeRun ? 'working' : 'idle';
                return (
                  <button
                    key={a.id}
                    type="button"
                    class={`agent-btn ${pickedAgent === a.id ? 'picked' : ''} ${!a.installed ? 'absent' : ''}`}
                    data-pick={a.id}
                    onClick={() => handlePickAgent(a.id)}
                  >
                    <RobotAvatar colour={a.color || '#8E9AAF'} state={st} size={32} />
                    <span class="agent-name">{a.name}</span>
                    <span class="agent-sub">{a.installed ? (activeRun ? 'working' : 'ready') : 'missing'}</span>
                  </button>
                );
              })}
            </div>

            {spec && (
              spec.installed ? (
                <div class="form">
                  <div class="row" style="justify-content:space-between">
                    <span>
                      <strong class="agent-tint" style={`color:${safeHex(spec.color)}`}>{spec.name}</strong>{' '}
                      <span class="muted">· {spec.steer === 'native' ? 'steers live' : 'queues mid-turn'}</span>
                    </span>
                    {spec.auth_hint && (
                      <span class={`pill ${spec.logged_in === false ? 'warn' : ''}`}>{spec.auth_hint}</span>
                    )}
                  </div>
                  {spec.logged_in === false && spec.login_cmd && (
                    <div class="ev warning">
                      Sign in first in terminal: <span class="mono">{spec.login_cmd}</span>
                    </div>
                  )}
                  {spec.note && <div class="muted">⚠ {spec.note}</div>}
                  <div class="row">
                    {spec.models?.length ? (
                      <select
                        id="modelSel"
                        value={model}
                        onChange={(e) => {
                          setModel((e.target as HTMLSelectElement).value);
                          setEffort('');
                        }}
                      >
                        <option value="">Default ({spec.default_model || 'CLI default'})</option>
                        {spec.models.map((m) => (
                          <option key={m.id} value={m.id}>{m.label || m.id}</option>
                        ))}
                      </select>
                    ) : (
                      <input
                        type="text"
                        id="modelSel"
                        placeholder="Model (optional)"
                        value={model}
                        onInput={(e) => setModel((e.target as HTMLInputElement).value)}
                        style="width:150px"
                      />
                    )}
                    {efforts.length > 0 && (
                      <select
                        id="effortSel"
                        value={effort}
                        onChange={(e) => setEffort((e.target as HTMLSelectElement).value)}
                      >
                        <option value="">Effort ({defaultEffort})</option>
                        {efforts.map((ef) => (
                          <option key={ef} value={ef}>{ef}</option>
                        ))}
                      </select>
                    )}
                    <select
                      id="autonomySel"
                      value={autonomy}
                      onChange={(e) => setAutonomy((e.target as HTMLSelectElement).value as 'ask' | 'auto')}
                    >
                      <option value="ask">Ask before risky</option>
                      <option value="auto">Auto</option>
                    </select>
                    <input
                      type="text"
                      id="cwdInp"
                      value={effectiveCwd}
                      onInput={(e) => setCwdDraft((e.target as HTMLInputElement).value)}
                      placeholder="Working folder"
                      style="flex:1;min-width:140px"
                    />
                  </div>
                  <textarea
                    id="promptInp"
                    placeholder={`Describe the task for ${spec.name}…`}
                    value={prompt}
                    onInput={(e) => setPrompt((e.target as HTMLTextAreaElement).value)}
                  />
                  <div class="row" style="justify-content:flex-end">
                    <button
                      type="button"
                      class="btn primary"
                      id="startBtn"
                      disabled={starting || !prompt.trim()}
                      onClick={() => void handleStart()}
                    >
                      {starting ? 'Starting…' : `Start ${spec.name}`}
                    </button>
                  </div>
                </div>
              ) : (
                <div class="form">
                  <strong>{spec.name}</strong> not installed.{' '}
                  <span class="mono muted">{spec.install || ''}</span>
                </div>
              )
            )}
          </div>
        )}
      </div>
      )}

      {scopedRuns.length > 0 ? (
        <div class="card" style="padding:8px 10px">
          <div class="section-head" style={`margin-bottom:${runsOpen ? '6px' : '0'}`}>
            <div class="section-title" style="font-size:12px">
              Runs ({scopedRuns.length})
              {!runsOpen && selRun && (
                <span class="section-sub mono">
                  · {selRun.name || selRun.engine} ({selRun.status})
                </span>
              )}
            </div>
            <button
              type="button"
              class="btn sm"
              id="toggleRunsBtn"
              onClick={() => setRunsOpen((v) => !v)}
            >
              {runsOpen ? 'Hide' : 'Show'}
            </button>
          </div>
          {runsOpen && (
            <div class="runs-strip" id="runsStrip">
          {scopedRuns.map((r) => {
            const isRun = r.status === 'running' || r.status === 'starting';
            const wsName = r.cwd.split('/').pop() || r.cwd;
            const glyph = r.pending?.length ? '⚑' : isRun ? '●' : r.status === 'error' ? '×' : '✓';
            return (
              <div
                key={r.id}
                class={`run-chip ${r.id === selectedRunId ? 'active' : ''}`}
                style={`border-left-color:${safeHex(r.color)}`}
              >
                <button
                  type="button"
                  style="display:inline-flex;align-items:center;gap:6px;background:none;border:0;color:inherit;font:inherit;cursor:pointer;padding:0"
                  data-selrun={r.id}
                  onClick={() => onSelectRun(r.id)}
                >
                  <span class={isRun ? 'pulse' : ''} style={`color:${safeHex(r.color)}`}>{glyph}</span>
                  <span>{r.name || r.engine}</span>
                  <span class="ws-tag">{wsName}</span>
                  <span class="muted">{r.elapsed_s}s</span>
                </button>
                {isRun && confirmCloseId === r.id ? (
                  <span class="row" style="gap:3px">
                    <button
                      type="button"
                      class="btn danger sm"
                      style="padding:1px 5px;font-size:10px"
                      onClick={() => {
                        setConfirmCloseId('');
                        void onCloseRun(r.id);
                      }}
                    >
                      Stop?
                    </button>
                    <button
                      type="button"
                      class="run-close"
                      aria-label="Cancel close"
                      onClick={() => setConfirmCloseId('')}
                    >
                      ↩
                    </button>
                  </span>
                ) : (
                  <button
                    type="button"
                    class="run-close"
                    aria-label={`Close ${r.name || r.engine} run`}
                    onClick={() => {
                      if (isRun) {
                        setConfirmCloseId(r.id);
                      } else {
                        void onCloseRun(r.id);
                      }
                    }}
                  >
                    ×
                  </button>
                )}
              </div>
            );
          })}
            </div>
          )}
        </div>
      ) : (
        wsRunCount > 0 && sessionId !== '__all__' && (
          <div class="ev" style="display:flex;align-items:center;justify-content:space-between;gap:8px">
            <span class="muted">
              No CLI runs in this session yet ({wsRunCount} in other sessions under {state.telemetry?.scope?.label || 'folder'}).
            </span>
            <button type="button" class="btn sm" onClick={onShowAllSessionRuns}>
              Show all {wsRunCount} runs in {state.telemetry?.scope?.label || 'folder'}
            </button>
          </div>
        )
      )}

      {hostSubagents.length > 0 && (
        <div class="card" style="padding:8px 10px">
          <div class="section-head" style={`margin-bottom:${subsOpen ? '6px' : '0'}`}>
            <div class="section-title" style="font-size:12px">
              Antigravity Subagents ({hostSubagents.length})
              <span class="section-sub mono">
                · {hostSubagents.filter((s) => s.status === 'running').length} working ·{' '}
                {hostSubagents.filter((s) => s.status === 'idle' || s.status === 'done').length} finished
              </span>
            </div>
            <button
              type="button"
              class="btn sm"
              id="toggleSubsBtn"
              onClick={() => setSubsOpen((v) => !v)}
            >
              {subsOpen ? 'Hide' : 'Show'}
            </button>
          </div>
          {subsOpen && (
            <div class="runs-strip" id="subagentsStrip">
              {hostSubagents.map((s) => {
                const isRun = s.status === 'running' || s.status === 'starting';
                const glyph = isRun ? '●' : s.status === 'error' ? '×' : '✓';
                return (
                  <div
                    key={s.id}
                    class={`run-chip ${s.id === selectedRunId ? 'active' : ''}`}
                    style={`border-left-color:${safeHex(s.color)}`}
                  >
                    <button
                      type="button"
                      style="display:inline-flex;align-items:center;gap:6px;background:none;border:0;color:inherit;font:inherit;cursor:pointer;padding:0"
                      data-selrun={s.id}
                      onClick={() => onSelectRun(s.id)}
                    >
                      <span class={isRun ? 'pulse' : ''} style={`color:${safeHex(s.color)}`}>{glyph}</span>
                      <span>{s.name || s.id}</span>
                      {s.agent_type && <span class="ws-tag">{s.agent_type}</span>}
                      <span class="muted">{s.steps ? `${s.steps}st` : `${s.elapsed_s}s`}</span>
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {selRun && (() => {
        const rSt =
          selRun.status === 'error'
            ? 'failed'
            : selRun.pending?.length
              ? 'waiting'
              : selRun.status === 'running' || selRun.status === 'starting'
                ? 'working'
                : 'idle';
        const m = usageMetrics(selRun.usage);
        const hitLabel = m.hitPct != null ? `${m.hitPct}% cache hit` : 'cache n/a';
        const costStr = selRun.usage.cost_usd != null ? `$${selRun.usage.cost_usd.toFixed(4)}` : 'cost n/a';
        const win = selRun.usage.context_window;
        const used = Math.max(0, selRun.usage.context_used || 0);
        const pct = win ? Math.min(100, Math.round((used / win) * 100)) : 0;
        const fillCol = pct >= 80 ? 'var(--bad)' : pct >= 55 ? 'var(--warn)' : 'var(--teal)';
        const compactHero = streamExpanded || !detailsOpen;
        return (
          <div class="card hero" style={`border-color:${safeHex(selRun.color)};${compactHero ? 'padding:7px 10px;align-items:center' : ''}`}>
            <RobotAvatar colour={selRun.color || '#8E9AAF'} state={rSt} size={compactHero ? 24 : 44} />
            <div class="hero-body">
              <div class="row" style="justify-content:space-between">
                <div>
                  <strong class="agent-tint" style={`color:${safeHex(selRun.color)}`}>
                    {selRun.name || selRun.engine}
                  </strong>{' '}
                  <span class="muted mono">{selRun.model || 'default'}</span>
                  {compactHero && win ? <span class="muted mono"> · Ctx {pct}%</span> : null}
                </div>
                <div class="row" style="gap:6px">
                  <span class={`pill ${selRun.status === 'error' ? 'bad' : ''}`}>
                    ● {selRun.status} · {selRun.elapsed_s}s
                  </span>
                  {!streamExpanded && (
                    <button
                      type="button"
                      class="btn sm"
                      id="toggleDetailsBtn"
                      onClick={() => setDetailsOpen((v) => !v)}
                    >
                      {detailsOpen ? 'Hide details' : 'Details'}
                    </button>
                  )}
                </div>
              </div>
              {!compactHero && (
                <>
                  <div style="font-weight:600;font-size:12.5px">{selRun.label}</div>
                  <div class="row">
                    {selRun.source === 'antigravity_subagent' ? (
                      <>
                        <span class="pill neutral">Antigravity subagent</span>
                        <span class="pill neutral">read-only mirror</span>
                        {selRun.agent_type && <span class="pill neutral">{selRun.agent_type}</span>}
                      </>
                    ) : selRun.archived ? (
                      <>
                        <span class="pill neutral">archived run</span>
                        <span class="pill neutral">read-only history</span>
                      </>
                    ) : (
                      <>
                        <span class="pill neutral">{selRun.steer === 'native' ? 'steerable' : 'queues'}</span>
                        <span class="pill neutral">{selRun.autonomy === 'auto' ? 'auto' : 'asks first'}</span>
                      </>
                    )}
                    {selRun.pending && selRun.pending.length > 0 && (
                      <span class="pill warn">● {selRun.pending.length} waiting on you</span>
                    )}
                    {selRun.blocked && <span class="pill warn">{selRun.blocked}</span>}
                    <span class="muted mono">{selRun.cwd}</span>
                  </div>
                  {win ? (
                    <>
                      <div class="ctx-bar" title={`Current turn context ${pct}% (${kNum(used)} / ${kNum(win)})`}>
                        <div class="ctx-seg" style={`width:${pct}%;background:${fillCol}`} />
                      </div>
                      <div class="row" style="justify-content:space-between">
                        <span class="muted mono">
                          Ctx {pct}% ({kNum(used)}/{kNum(win)}) · in {kNum(m.totalIn)} ({kNum(m.cached)} cached, {kNum(m.uncached)} fresh) · out {kNum(m.out)}
                          {m.reasoning ? ` · think ${kNum(m.reasoning)}` : ''} · {costStr}
                        </span>
                        <span class="pill">{hitLabel}</span>
                      </div>
                    </>
                  ) : (
                    <div class="muted mono">
                      Context window: n/a · in {kNum(m.totalIn)} ({kNum(m.cached)} cached, {kNum(m.uncached)} fresh) · out {kNum(m.out)} · {hitLabel} · {costStr}
                    </div>
                  )}
                </>
              )}
            </div>
          </div>
        );
      })()}
      </div>

      <div class="stage-main">
        <LiveStream
          selectedRun={selRun}
          events={events}
          partial={partial}
          workspaceFilter={workspaceFilter}
          onSend={onSend}
          onInterrupt={onInterrupt}
          onCloseRun={onCloseRun}
          expanded={streamExpanded}
          onToggleExpand={onToggleExpandStream}
        />
      </div>
    </div>
  );
}
