import type { JSX } from 'preact';
import { useEffect, useRef, useState } from 'preact/hooks';
import type { AgentInfo, Autonomy, Command, EventRow, PendingApproval, RunSummary, StatePayload } from '../types';
import { codersOf, makesText, studiosOf } from '../studio';
import { classifyRun, kNum, RobotAvatar, safeHex, usageMetrics } from '../utils';
import { QuestionCard } from './Ask';
import { LiveStream } from './LiveStream';
import { AttachRow, useAttachments } from './Media';

interface StageTabProps {
  state: StatePayload;
  scopedRuns: RunSummary[];
  hostSubagents: RunSummary[];
  scopedInbox: PendingApproval[];
  selectedRunId: string;
  onSelectRun: (runId: string) => void;
  onCloseView?: () => void;
  events: EventRow[];
  partial: string;
  workspaceFilter: string;
  sessionId: string;
  scopePending?: boolean;
  onShowAllSessionRuns: () => void;
  onShowAllWorkspaces?: () => void;
  onStartRun: (args: {
    engine: string;
    prompt: string;
    cwd?: string;
    model?: string;
    effort?: string;
    autonomy: 'ask' | 'auto';
    files?: string[];
  }) => Promise<void>;
  onSend: (runId: string, text: string, now?: boolean, files?: string[]) => Promise<void>;
  onInterrupt: (runId: string) => Promise<void>;
  onCloseRun: (runId: string) => Promise<void>;
  onDecide: (runId: string, approvalId: string, choice: 'allow' | 'allow_session' | 'deny') => Promise<void>;
  onAnswer: (runId: string, approvalId: string, answers: Record<string, string[]>) => Promise<void>;
  onCommands: (runId: string, search: string) => Promise<Command[]>;
  onDefaultAutonomy: (autonomy: Autonomy) => Promise<void>;
  onDefaultSetup: (setup: 'worker' | 'full') => Promise<void>;
  onAutonomy: (runId: string, autonomy: Autonomy) => Promise<void>;
  onRefreshModels: () => Promise<void>;
  streamExpanded?: boolean;
  onToggleExpandStream?: () => void;
  onExitExpand?: () => void;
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
  onCloseView,
  events,
  partial,
  workspaceFilter,
  sessionId,
  scopePending = false,
  onShowAllSessionRuns,
  onShowAllWorkspaces,
  onStartRun,
  onSend,
  onInterrupt,
  onCloseRun,
  onDecide,
  onAnswer,
  onCommands,
  onDefaultAutonomy,
  onDefaultSetup,
  onAutonomy,
  onRefreshModels,
  streamExpanded = false,
  onToggleExpandStream,
  onExitExpand,
}: StageTabProps): JSX.Element {
  const [launcherOpen, setLauncherOpen] = useState<boolean>(true);
  const [userToggledLauncher, setUserToggledLauncher] = useState<boolean>(false);
  const [runsOpen, setRunsOpen] = useState<boolean>(true);
  const [completedOpen, setCompletedOpen] = useState<boolean>(false);
  const [completedFilter, setCompletedFilter] = useState<'all' | 'cli' | 'antigravity'>('all');
  const [detailsOpen, setDetailsOpen] = useState<boolean>(true);
  const [pickedAgent, setPickedAgent] = useState<string>('');
  const [model, setModel] = useState<string>('');
  const [effort, setEffort] = useState<string>('');
  const standing: Autonomy = state.default_autonomy === 'auto' ? 'auto' : 'ask';
  const [pickedAutonomy, setAutonomy] = useState<Autonomy | ''>('');
  const autonomy = pickedAutonomy || standing;
  const [cwdDraft, setCwdDraft] = useState<string>('');
  const [prompt, setPrompt] = useState<string>('');
  const [starting, setStarting] = useState<boolean>(false);
  const [refreshingModels, setRefreshingModels] = useState<boolean>(false);
  const [decidingId, setDecidingId] = useState<string>('');
  const [confirmCloseId, setConfirmCloseId] = useState<string>('');
  const attach = useAttachments();
  const promptRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    setCwdDraft('');
  }, [workspaceFilter]);

  const allUnified = [...scopedRuns, ...hostSubagents];
  const activeItems = allUnified
    .filter((r) => !classifyRun(r).isCompleted)
    .sort((a, b) => {
      const ca = classifyRun(a);
      const cb = classifyRun(b);
      if (ca.priority !== cb.priority) return ca.priority - cb.priority;
      return (b.started_at ?? 0) - (a.started_at ?? 0);
    });
  const completedItems = allUnified
    .filter((r) => classifyRun(r).isCompleted)
    .sort((a, b) => (b.ended_at ?? b.started_at ?? 0) - (a.ended_at ?? a.started_at ?? 0));
  const completedCli = completedItems.filter((r) => r.source !== 'antigravity_subagent');
  const completedSubs = completedItems.filter((r) => r.source === 'antigravity_subagent');
  const archivedCli = completedCli.filter((r) => Boolean(r.archived));
  const filteredCompleted =
    completedFilter === 'cli'
      ? completedCli
      : completedFilter === 'antigravity'
        ? completedSubs
        : completedItems;
  const otherWsLiveCount = state.telemetry?.scope?.session_other_workspace_count ?? 0;

  useEffect(() => {
    if (!userToggledLauncher && activeItems.length > 0 && launcherOpen) {
      setLauncherOpen(false);
    }
  }, [activeItems.length, userToggledLauncher, launcherOpen]);

  useEffect(() => {
    if (completedFilter === 'cli' && completedCli.length === 0 && completedItems.length > 0) {
      setCompletedFilter('all');
    } else if (completedFilter === 'antigravity' && completedSubs.length === 0 && completedItems.length > 0) {
      setCompletedFilter('all');
    }
  }, [completedFilter, completedCli.length, completedSubs.length, completedItems.length]);

  const handleNewRunForEngine = (engine: string, cwd?: string, preferredModel?: string) => {
    if (streamExpanded) onExitExpand?.();
    const targetSpec = state.agents.find((a) => a.id === engine);
    setUserToggledLauncher(true);
    setLauncherOpen(true);
    setPickedAgent(engine);
    setCwdDraft(cwd || '');
    const validModel =
      preferredModel && targetSpec?.models?.some((m) => m.id === preferredModel) ? preferredModel : '';
    setModel(validModel);
    setEffort('');
    requestAnimationFrame(() => {
      promptRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
      promptRef.current?.focus();
    });
  };

  const effectiveCwd = cwdDraft || workspaceFilter || state.cwd || state.telemetry?.host_session?.workspace || '';
  const spec = state.agents.find((a) => a.id === pickedAgent);
  const { efforts, def: defaultEffort } = getEffortsFor(spec, model);
  const wsRunCount = state.telemetry?.scope?.workspace_run_count ?? 0;

  const selRun = selectedRunId
    ? scopedRuns.find((r) => r.id === selectedRunId) ||
      hostSubagents.find((r) => r.id === selectedRunId) ||
      (state.detail?.run && state.detail.run.id === selectedRunId ? state.detail.run : undefined)
    : undefined;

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
    if (!spec || !prompt.trim() || starting || attach.busy) return;
    setStarting(true);
    try {
      await onStartRun({
        engine: spec.id,
        prompt: prompt.trim(),
        cwd: effectiveCwd.trim() || undefined,
        model: model.trim() || undefined,
        effort: effort.trim() || undefined,
        autonomy,
        ...(attach.files.length ? { files: attach.files.map((f) => f.path) } : {}),
      });
      setPrompt('');
      attach.clear();
      setPickedAgent('');
    } finally {
      setStarting(false);
    }
  };

  return (
    <div class={`stage-layout ${streamExpanded ? 'expanded' : ''}`}>
      <div class="stage-side">
      {scopedInbox.map((p) => p.questions?.length ? (
        <QuestionCard
          key={p.id}
          item={p}
          busy={scopePending || decidingId === p.id}
          onAnswer={(answers) => {
            setDecidingId(p.id);
            void onAnswer(p.run_id, p.id, answers).catch(() => {}).finally(() => setDecidingId(''));
          }}
          onSkip={() => {
            setDecidingId(p.id);
            void onDecide(p.run_id, p.id, 'deny').catch(() => {}).finally(() => setDecidingId(''));
          }}
        />
      ) : (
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
              class="btn sm"
              title="Allow this and stop asking for the rest of this run"
              disabled={scopePending || decidingId === p.id}
              onClick={() => {
                setDecidingId(p.id);
                void onAutonomy(p.run_id, 'auto').catch(() => {}).finally(() => setDecidingId(''));
              }}
            >
              Auto from here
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
            <label class="auto-switch">
              <input
                type="checkbox"
                id="autoDefault"
                checked={standing === 'auto'}
                onChange={(e) => {
                  const on = (e.target as HTMLInputElement).checked;
                  setAutonomy('');
                  void onDefaultAutonomy(on ? 'auto' : 'ask').catch(() => {});
                }}
              />
              <span>
                <strong>Auto for every new run, in every app</strong>{' '}
                {standing === 'auto'
                  ? 'On: agents edit files and run commands without asking you.'
                  : 'Off: risky steps wait for you. On, agents edit files and run commands without asking.'}
              </span>
            </label>
            <label class="auto-switch">
              <input
                type="checkbox"
                id="setupDefault"
                checked={state.default_setup === 'worker'}
                onChange={(e) => {
                  void onDefaultSetup((e.target as HTMLInputElement).checked ? 'worker' : 'full').catch(() => {});
                }}
              />
              <span>
                <strong>Light start for every new run</strong>{' '}
                {state.default_setup === 'worker'
                  ? 'On: Claude, Codex, Antigravity and Grok load only what the task needs. Your permission rules and guards stay.'
                  : 'Off: each agent first loads all your skills, memory and tools. On, a run costs far fewer tokens.'}
              </span>
            </label>
            <div class="agents-grid" id="agentsGrid">
              {[...codersOf(state.agents), ...studiosOf(state.agents)].map((a) => {
                const activeRun = scopedRuns.find(
                  (r) => r.engine === a.id && (r.status === 'running' || r.status === 'starting'),
                );
                const st = !a.installed ? 'ended' : activeRun ? 'working' : 'idle';
                return (
                  <button
                    key={a.id}
                    type="button"
                    class={`agent-btn ${pickedAgent === a.id ? 'picked' : ''} ${st === 'working' ? 'working-bot' : ''} ${!a.installed ? 'absent' : ''}`}
                    data-pick={a.id}
                    onClick={() => handlePickAgent(a.id)}
                  >
                    <RobotAvatar colour={a.color || '#8E9AAF'} state={st} size={32} />
                    <span class="agent-name">{a.name}</span>
                    <span class={`agent-sub ${st === 'working' ? 'pulse' : ''}`} style={st === 'working' ? 'color:var(--run);font-weight:700' : ''}>
                      {a.installed ? (activeRun ? '● running' : a.studio ? makesText(a) : 'ready') : 'missing'}
                    </span>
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
                    ref={promptRef}
                    id="promptInp"
                    placeholder={`Describe the task for ${spec.name}…`}
                    value={prompt}
                    onInput={(e) => setPrompt((e.target as HTMLTextAreaElement).value)}
                    {...attach.on}
                  />
                  <AttachRow a={attach} />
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

      {otherWsLiveCount > 0 && workspaceFilter && workspaceFilter !== '__all__' && onShowAllWorkspaces && (
        <div class="ev warning" style="display:flex;align-items:center;justify-content:space-between;gap:8px">
          <span>
            {otherWsLiveCount} live run{otherWsLiveCount === 1 ? '' : 's'} in this session running in another folder.
          </span>
          <button type="button" class="btn sm" onClick={onShowAllWorkspaces}>
            Show all workspaces
          </button>
        </div>
      )}

      {activeItems.length > 0 ? (() => {
        const workingCount = activeItems.filter((r) => classifyRun(r).isWorking).length;
        const openCount = activeItems.filter((r) => classifyRun(r).isOpenCli).length;
        const needsCount = activeItems.filter((r) => classifyRun(r).isNeedsYou).length;
        const errCount = activeItems.filter((r) => classifyRun(r).kind === 'error').length;
        const subParts: string[] = [];
        if (workingCount > 0) subParts.push(`${workingCount} running`);
        if (needsCount > 0) subParts.push(`${needsCount} needs you`);
        if (openCount > 0) subParts.push(`${openCount} ready`);
        if (errCount > 0) subParts.push(`${errCount} error`);
        return (
          <div class="card" style="padding:8px 10px">
            <div class="section-head" style={`margin-bottom:${runsOpen ? '6px' : '0'}`}>
              <div class="section-title" style="font-size:12px">
                Active Stage ({activeItems.length})
                {subParts.length > 0 && <span class="section-sub mono">· {subParts.join(' · ')}</span>}
                {!runsOpen && selRun && !classifyRun(selRun).isCompleted && (
                  <span class="section-sub mono">
                    · {selRun.name || selRun.engine} ({classifyRun(selRun).label})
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
                {activeItems.map((r) => {
                  const c = classifyRun(r);
                  const wsName = r.cwd.split('/').pop() || r.cwd;
                  const originTag = c.isSubagent ? `Agy · ${r.agent_type || 'sub'}` : wsName;
                  return (
                    <div
                      key={r.id}
                      class={`run-chip ${c.isWorking ? 'running-chip' : ''} ${r.id === selectedRunId ? 'active' : ''}`}
                      style={`border-left-color:${safeHex(r.color)}`}
                    >
                      <button
                        type="button"
                        class="run-chip-btn"
                        data-selrun={r.id}
                        onClick={() => onSelectRun(r.id)}
                      >
                        <span class={`state-glyph ${c.cssClass} ${c.isWorking ? 'pulse' : ''}`}>{c.glyph}</span>
                        <span class="run-chip-name">{r.name || r.engine}</span>
                        <span class={`state-tag ${c.cssClass} ${c.isWorking ? 'pulse' : ''}`}>{c.label}</span>
                        <span class="ws-tag">{originTag}</span>
                        <span class="muted">{r.steps ? `${r.steps}st` : `${r.elapsed_s}s`}</span>
                      </button>
                      {!c.isSubagent && (
                        c.isWorking && confirmCloseId === r.id ? (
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
                            title="End session & move to Completed"
                            aria-label={`End ${r.name || r.engine} session and archive to Completed`}
                            onClick={() => {
                              if (c.isWorking) {
                                setConfirmCloseId(r.id);
                              } else {
                                void onCloseRun(r.id);
                              }
                            }}
                          >
                            ×
                          </button>
                        )
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        );
      })() : (
        wsRunCount > 0 && sessionId !== '__all__' && completedItems.length === 0 ? (
          <div class="ev" style="display:flex;align-items:center;justify-content:space-between;gap:8px">
            <span class="muted">
              No active runs in this session yet ({wsRunCount} in other sessions under {state.telemetry?.scope?.label || 'folder'}).
            </span>
            <button type="button" class="btn sm" onClick={onShowAllSessionRuns}>
              Show all {wsRunCount} runs in {state.telemetry?.scope?.label || 'folder'}
            </button>
          </div>
        ) : completedItems.length > 0 && !launcherOpen ? (
          <div class="ev" style="display:flex;align-items:center;justify-content:space-between;gap:8px">
            <span class="muted">No active runs — click + New Run above or inspect Completed below.</span>
          </div>
        ) : null
      )}

      {completedItems.length > 0 && (
        <div class="card" id="completedCard" style="padding:8px 10px">
          <div class="section-head" style={`margin-bottom:${completedOpen ? '6px' : '0'}`}>
            <div class="section-title" style="font-size:12px">
              Completed ({completedItems.length})
              <span class="section-sub mono">
                · {completedCli.length} CLI · {completedSubs.length} Antigravity
                {!completedOpen && selRun && classifyRun(selRun).isCompleted && ` · viewing: ${selRun.name || selRun.engine}`}
              </span>
            </div>
            <div class="row" style="gap:4px">
              {archivedCli.length > 0 && (
                <button
                  type="button"
                  class="btn sm"
                  onClick={() => {
                    for (const ar of archivedCli) {
                      void onCloseRun(ar.id);
                    }
                  }}
                >
                  Clear CLI
                </button>
              )}
              <button
                type="button"
                class="btn sm"
                id="toggleCompletedBtn"
                onClick={() => setCompletedOpen((v) => !v)}
              >
                {completedOpen ? 'Hide' : 'Show'}
              </button>
            </div>
          </div>
          {completedOpen && (
            <>
              {completedCli.length > 0 && completedSubs.length > 0 && (
                <div class="filters" style="margin-bottom:6px">
                  <button
                    type="button"
                    class={`fchip ${completedFilter === 'all' ? 'active' : ''}`}
                    data-cfilter="all"
                    onClick={() => setCompletedFilter('all')}
                  >
                    All ({completedItems.length})
                  </button>
                  <button
                    type="button"
                    class={`fchip ${completedFilter === 'cli' ? 'active' : ''}`}
                    data-cfilter="cli"
                    onClick={() => setCompletedFilter('cli')}
                  >
                    CLIs ({completedCli.length})
                  </button>
                  <button
                    type="button"
                    class={`fchip ${completedFilter === 'antigravity' ? 'active' : ''}`}
                    data-cfilter="antigravity"
                    onClick={() => setCompletedFilter('antigravity')}
                  >
                    Antigravity ({completedSubs.length})
                  </button>
                </div>
              )}
              <div class="runs-strip completed-strip" id="completedStrip">
                {filteredCompleted.map((r) => {
                  const c = classifyRun(r);
                  const wsName = r.cwd.split('/').pop() || r.cwd;
                  const originTag = c.isSubagent ? `Agy · ${r.agent_type || 'sub'}` : wsName;
                  return (
                    <div
                      key={r.id}
                      class={`run-chip completed ${r.id === selectedRunId ? 'active' : ''}`}
                      style={`border-left-color:${safeHex(r.color)}`}
                    >
                      <button
                        type="button"
                        class="run-chip-btn"
                        data-selrun={r.id}
                        onClick={() => onSelectRun(r.id)}
                      >
                        <span class={`state-glyph ${c.cssClass}`}>{c.glyph}</span>
                        <span class="run-chip-name">{r.name || r.engine}</span>
                        <span class="ws-tag">{originTag}</span>
                        <span class="muted">{r.steps ? `${r.steps}st` : `${r.elapsed_s}s`}</span>
                      </button>
                      {r.archived && (
                        <button
                          type="button"
                          class="run-close"
                          aria-label={`Dismiss archived ${r.name || r.engine} run`}
                          onClick={() => void onCloseRun(r.id)}
                        >
                          ×
                        </button>
                      )}
                    </div>
                  );
                })}
              </div>
            </>
          )}
        </div>
      )}

      {selRun && (() => {
        const sc = classifyRun(selRun);
        const rSt =
          selRun.status === 'error'
            ? 'failed'
            : sc.isNeedsYou
              ? 'waiting'
              : sc.isWorking
                ? 'working'
                : sc.isCompleted
                  ? 'ended'
                  : 'idle';
        const heroPillCls =
          sc.kind === 'live'
            ? 'live'
            : sc.kind === 'needs_you' || sc.kind === 'paused'
              ? 'warn'
              : sc.kind === 'error' || selRun.status === 'error'
                ? 'bad'
                : sc.isCompleted
                  ? 'neutral'
                  : '';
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
                  <span class={`pill ${heroPillCls} ${sc.isWorking ? 'pulse' : ''}`}>
                    {sc.glyph} {sc.heroLabel} · {selRun.steps ? `${selRun.steps}st` : `${selRun.elapsed_s}s`}
                  </span>
                  {sc.isCompleted && activeItems.length > 0 && (
                    <button
                      type="button"
                      class="btn sm"
                      onClick={() => onSelectRun(activeItems[0].id)}
                    >
                      ← Active
                    </button>
                  )}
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
                  {onCloseView && (
                    <button
                      type="button"
                      class="btn sm"
                      id="closeViewBtn"
                      title="Hide this stream panel (does not stop running agents)"
                      onClick={onCloseView}
                    >
                      × Close view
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

      {selRun && (
        <div class="stage-main">
          <LiveStream
          onCommands={onCommands}
            selectedRun={selRun}
            events={events}
            partial={partial}
            workspaceFilter={workspaceFilter}
            onSend={onSend}
            onInterrupt={onInterrupt}
            onCloseRun={onCloseRun}
            onNewRunForEngine={handleNewRunForEngine}
            expanded={streamExpanded}
            onToggleExpand={onToggleExpandStream}
          />
        </div>
      )}
    </div>
  );
}
