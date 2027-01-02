import { App, applyDocumentTheme, applyHostStyleVariables } from '@modelcontextprotocol/ext-apps';
import { render } from 'preact';
import { useCallback, useEffect, useMemo, useRef, useState } from 'preact/hooks';
import { callTool, setMcpApp, webMode } from './api';
import { BoardTab } from './components/BoardTab';
import { StageTab } from './components/StageTab';
import { StudioTab } from './components/StudioTab';
import { TelemetryTab } from './components/TelemetryTab';
import { TopBar } from './components/TopBar';
import type { EventRow, StatePayload, TabId } from './types';
import { classifyRun } from './utils';

function ModStageApp() {
  const [tab, setTab] = useState<TabId>('stage');
  const [workspaceFilter, setWorkspaceFilter] = useState<string>('');
  const [sessionId, setSessionId] = useState<string>('');
  const [selectedRun, setSelectedRun] = useState<string>('');
  const [events, setEvents] = useState<EventRow[]>([]);
  const [state, setState] = useState<StatePayload>({ agents: [], runs: [], inbox: [] });
  const [error, setError] = useState<string>('');
  const [actionError, setActionError] = useState<string>('');
  const [lastOkAt, setLastOkAt] = useState<number>(0);
  const [scopePending, setScopePending] = useState<boolean>(false);
  const [restartingBridge, setRestartingBridge] = useState<boolean>(false);
  const [statsHidden, setStatsHidden] = useState<boolean>(false);
  const [streamExpanded, setStreamExpanded] = useState<boolean>(false);

  const pollGenRef = useRef<number>(0);
  const inFlightRef = useRef<boolean>(false);
  const pendingResetRef = useRef<boolean>(false);
  const hydratedRef = useRef<boolean>(false);
  const lastSeqRef = useRef<number>(0);
  const resetCountRef = useRef<number>(0);
  const userSelectedRef = useRef<boolean>(false);
  const userDismissedRef = useRef<boolean>(false);
  const paramsRef = useRef({
    cwd: '',
    workspace: '',
    sessionId: '',
    selectedRun: '',
  });
  paramsRef.current.workspace = workspaceFilter;
  paramsRef.current.sessionId = sessionId;
  paramsRef.current.selectedRun = selectedRun;

  const refresh = useCallback(async (resetEvents = false) => {
    if (inFlightRef.current) {
      if (resetEvents) pendingResetRef.current = true;
      return;
    }
    inFlightRef.current = true;
    const myGen = pollGenRef.current;
    const reqAfter = resetEvents ? 0 : lastSeqRef.current;
    const { cwd, workspace, sessionId: reqSess, selectedRun: reqRun } = paramsRef.current;
    try {
      const data: StatePayload = await callTool('app_state', {
        cwd: cwd || undefined,
        workspace: workspace || undefined,
        conversation_id: reqSess || undefined,
        run_id: reqRun || undefined,
        after_seq: reqAfter,
      });
      if (myGen !== pollGenRef.current) return;

      if (paramsRef.current.workspace && !paramsRef.current.cwd && data.cwd) {
        paramsRef.current.cwd = data.cwd;
      }

      const visibleRuns =
        data.scoped_runs ??
        (workspace && workspace !== '__all__' ? data.runs.filter((r) => r.cwd === workspace) : data.runs);
      const visibleSubs = data.host_subagents ?? [];
      const activeCli = visibleRuns.filter((r) => !classifyRun(r).isCompleted);
      const activeSub = visibleSubs.filter((r) => classifyRun(r).isWorking);
      const bestActive =
        activeCli.find((r) => classifyRun(r).isNeedsYou) ||
        activeCli.find((r) => classifyRun(r).isWorking) ||
        activeSub[0] ||
        activeCli[activeCli.length - 1];
      const allSelectable = [...visibleRuns, ...visibleSubs];
      let nextRun = reqRun;
      const curSelObj = allSelectable.find((r) => r.id === nextRun);
      if (!nextRun && !userDismissedRef.current && (visibleRuns.length || visibleSubs.length)) {
        nextRun = (
          bestActive ||
          visibleRuns[visibleRuns.length - 1] ||
          visibleSubs[0]
        ).id;
        paramsRef.current.selectedRun = nextRun;
        lastSeqRef.current = 0;
        setSelectedRun(nextRun);
        setEvents([]);
      } else if (!userSelectedRef.current && !userDismissedRef.current && bestActive && curSelObj && classifyRun(curSelObj).isCompleted) {
        nextRun = bestActive.id;
        paramsRef.current.selectedRun = nextRun;
        lastSeqRef.current = 0;
        setSelectedRun(nextRun);
        setEvents([]);
      } else if (nextRun && !allSelectable.some((r) => r.id === nextRun)) {
        userSelectedRef.current = false;
        userDismissedRef.current = false;
        nextRun =
          bestActive?.id ||
          visibleRuns[visibleRuns.length - 1]?.id ||
          visibleSubs[0]?.id ||
          '';
        paramsRef.current.selectedRun = nextRun;
        lastSeqRef.current = 0;
        setSelectedRun(nextRun);
        setEvents([]);
      }

      const detailRunId = data.detail?.run?.id || '';
      const detailAfter = data.detail?.after ?? 0;
      const rawDetail: any = data.detail;
      const fresh: EventRow[] = Array.isArray(rawDetail?.events)
        ? rawDetail.events
        : Array.isArray(rawDetail?.new_events)
          ? rawDetail.new_events
          : [];

      if (nextRun && detailRunId === nextRun) {
        if (detailAfter === 0 && (resetEvents || lastSeqRef.current === 0)) {
          lastSeqRef.current = fresh.length ? fresh[fresh.length - 1].seq : 0;
          resetCountRef.current = 0;
          setEvents(fresh);
        } else if (detailAfter === lastSeqRef.current && fresh.length) {
          const added = fresh.filter((e) => e.seq > lastSeqRef.current);
          if (added.length) {
            lastSeqRef.current = added[added.length - 1].seq;
            resetCountRef.current = 0;
            setEvents((prev) => [...prev, ...added]);
          }
        }
      } else if (nextRun && detailRunId !== nextRun && resetCountRef.current < 3) {
        resetCountRef.current += 1;
        pendingResetRef.current = true;
      }

      setState(data);
      hydratedRef.current = true;
      setError(data.bridge_error || '');
      setLastOkAt(Date.now());
      setScopePending(false);
    } catch (e: any) {
      if (myGen === pollGenRef.current) {
        setError(String(e?.message || e));
        setScopePending(false);
      }
    } finally {
      inFlightRef.current = false;
      if (pendingResetRef.current) {
        pendingResetRef.current = false;
        void refresh(true);
      }
    }
  }, []);

  useEffect(() => {
    let alive = true;
    const init = async () => {
      if (!webMode) {
        const app = new App({ name: 'ModStage', version: '0.4.0' }, {});
        setMcpApp(app);
        app.ontoolresult = (result: any) => {
          if (!alive) return;
          if (hydratedRef.current || paramsRef.current.workspace || paramsRef.current.sessionId) return;
          if (result?.structuredContent?.agents && Array.isArray(result.structuredContent.scoped_runs)) {
            const sc = result.structuredContent as StatePayload;
            if (!paramsRef.current.cwd && sc.cwd) paramsRef.current.cwd = sc.cwd;
            setState(sc);
          }
        };
        app.onhostcontextchanged = (ctx: any) => {
          if (ctx?.theme) {
            document.documentElement.dataset.theme = ctx.theme;
            applyDocumentTheme(ctx.theme);
          }
          if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
        };
        await app.connect();
        const ctx = app.getHostContext();
        if (ctx?.theme) {
          document.documentElement.dataset.theme = ctx.theme;
          applyDocumentTheme(ctx.theme);
        }
        if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
      }
      if (alive) await refresh(true);
    };
    void init();
    const timer = setInterval(() => void refresh(false), 1600);
    const onWake = () => {
      if (alive && !document.hidden) void refresh(false);
    };
    document.addEventListener('visibilitychange', onWake);
    window.addEventListener('focus', onWake);
    return () => {
      alive = false;
      clearInterval(timer);
      document.removeEventListener('visibilitychange', onWake);
      window.removeEventListener('focus', onWake);
    };
  }, [refresh]);

  const workspaces = useMemo(() => {
    return Array.from(
      new Set(
        [
          ...(state.sessions || []).map((x) => x.cwd),
          ...(state.telemetry?.host_session?.workspaces || []).map((w) => w.cwd),
          ...state.runs.map((r) => r.cwd),
          ...(state.cwd ? [state.cwd] : []),
        ].filter(Boolean),
      ),
    );
  }, [state]);

  const scopedRuns = useMemo(() => {
    if (state.scoped_runs) return state.scoped_runs;
    return workspaceFilter && workspaceFilter !== '__all__'
      ? state.runs.filter((r) => r.cwd === workspaceFilter || r.cwd.startsWith(`${workspaceFilter}/`))
      : state.runs;
  }, [state.scoped_runs, state.runs, workspaceFilter]);

  const hostSubagents = useMemo(() => state.host_subagents || [], [state.host_subagents]);

  const scopedInbox = useMemo(() => {
    if (state.scoped_inbox) return state.scoped_inbox;
    const ids = new Set(scopedRuns.map((r) => r.id));
    return state.inbox.filter((p) => ids.has(p.run_id));
  }, [state.scoped_inbox, state.inbox, scopedRuns]);

  const handleWorkspaceChange = (ws: string) => {
    pollGenRef.current += 1;
    lastSeqRef.current = 0;
    userSelectedRef.current = false;
    userDismissedRef.current = false;
    paramsRef.current.cwd = ws && ws !== '__all__' ? ws : '';
    paramsRef.current.workspace = ws;
    paramsRef.current.sessionId = '';
    paramsRef.current.selectedRun = '';
    setScopePending(true);
    setWorkspaceFilter(ws);
    setSessionId('');
    setSelectedRun('');
    setEvents([]);
    setState((prev) => ({ ...prev, scoped_runs: [], host_subagents: [], detail: null }));
    void refresh(true);
  };

  const handleSessionChange = (sid: string) => {
    pollGenRef.current += 1;
    lastSeqRef.current = 0;
    userSelectedRef.current = false;
    userDismissedRef.current = false;
    if (sid && sid !== '__all__') {
      const matched = (state.telemetry?.host_session?.recent_sessions || []).find((rs) => rs.id === sid);
      const sessWs = matched?.workspace_path || '';
      if (sessWs && workspaceFilter && workspaceFilter !== '__all__' && workspaceFilter !== sessWs) {
        paramsRef.current.workspace = sessWs;
        paramsRef.current.cwd = sessWs;
        setWorkspaceFilter(sessWs);
      }
    }
    paramsRef.current.sessionId = sid;
    paramsRef.current.selectedRun = '';
    setScopePending(true);
    setSessionId(sid);
    setSelectedRun('');
    setEvents([]);
    setState((prev) => ({ ...prev, scoped_runs: [], host_subagents: [], detail: null }));
    void refresh(true);
  };

  const handleSelectRun = (rid: string) => {
    if (rid === selectedRun && !userDismissedRef.current) return;
    pollGenRef.current += 1;
    lastSeqRef.current = 0;
    userSelectedRef.current = true;
    userDismissedRef.current = false;
    paramsRef.current.selectedRun = rid;
    setSelectedRun(rid);
    setEvents([]);
    void refresh(true);
  };

  const handleCloseView = () => {
    pollGenRef.current += 1;
    lastSeqRef.current = 0;
    userSelectedRef.current = false;
    userDismissedRef.current = true;
    paramsRef.current.selectedRun = '';
    setSelectedRun('');
    setStreamExpanded(false);
    setEvents([]);
  };

  const runSafely = async (fn: () => Promise<void>) => {
    try {
      setActionError('');
      await fn();
    } catch (e: any) {
      setActionError(String(e?.message || e));
      throw e;
    }
  };

  const handleRestartBridge = async () => {
    setRestartingBridge(true);
    try {
      const res: any = await callTool('app_restart_bridge', {});
      if (res?.error) {
        setError(String(res.error));
        return;
      }
      setError('');
      await refresh(true);
    } catch (e: any) {
      setError(String(e?.message || e));
    } finally {
      setRestartingBridge(false);
    }
  };

  const ageS = lastOkAt ? Math.max(0, Math.round((Date.now() - lastOkAt) / 1000)) : 0;

  return (
    <div class="shell">
      <TopBar
        tab={tab}
        onTab={setTab}
        workspaceFilter={workspaceFilter}
        onWorkspaceChange={handleWorkspaceChange}
        sessionId={sessionId}
        onSessionChange={handleSessionChange}
        workspaces={workspaces}
        state={state}
        scopedRuns={scopedRuns}
        hostSubagents={hostSubagents}
        scopedInbox={scopedInbox}
        error={error}
        ageS={ageS}
        restarting={restartingBridge}
        onRestartBridge={handleRestartBridge}
        onRefresh={() => {
          pollGenRef.current += 1;
          lastSeqRef.current = 0;
          void refresh(true);
        }}
        statsHidden={statsHidden || streamExpanded}
        onToggleStats={() => setStatsHidden((v) => !v)}
      />

      {actionError && (
        <div class="ev error" style="display:flex;align-items:center;justify-content:space-between;gap:8px">
          <span>{actionError}</span>
          <button type="button" class="btn sm" onClick={() => setActionError('')}>Dismiss</button>
        </div>
      )}

      {tab === 'stage' && (
        <StageTab
          state={state}
          scopedRuns={scopedRuns}
          hostSubagents={hostSubagents}
          scopedInbox={scopedInbox}
          selectedRunId={selectedRun}
          onSelectRun={handleSelectRun}
          onCloseView={handleCloseView}
          events={events}
          partial={state.detail?.partial || ''}
          workspaceFilter={workspaceFilter}
          sessionId={sessionId}
          scopePending={scopePending}
          onShowAllSessionRuns={() => handleSessionChange('__all__')}
          onShowAllWorkspaces={() => handleWorkspaceChange('__all__')}
          onStartRun={(args) =>
            runSafely(async () => {
              const effectiveHostSid =
                sessionId && sessionId !== '__all__' ? sessionId : state.active_session_id || undefined;
              const started = await callTool('app_start', {
                ...args,
                ...(effectiveHostSid ? { host_session_id: effectiveHostSid } : {}),
              });
              pollGenRef.current += 1;
              lastSeqRef.current = 0;
              userSelectedRef.current = true;
              userDismissedRef.current = false;
              paramsRef.current.selectedRun = started.id || '';
              setSelectedRun(started.id || '');
              setEvents([]);
              await refresh(true);
            })
          }
          onSend={(runId, text, now = false, files = []) =>
            runSafely(async () => {
              const conv = sessionId || state.active_session_id || undefined;
              await callTool('app_send', { run_id: runId, text, now, ...(files.length ? { files } : {}), ...(conv ? { conversation_id: conv } : {}) });
              await refresh(false);
            })
          }
          onInterrupt={(runId) =>
            runSafely(async () => {
              const conv = sessionId || state.active_session_id || undefined;
              await callTool('app_interrupt', { run_id: runId, ...(conv ? { conversation_id: conv } : {}) });
              await refresh(false);
            })
          }
          onCloseRun={(runId) =>
            runSafely(async () => {
              const conv = sessionId || state.active_session_id || undefined;
              await callTool('app_close', { run_id: runId, ...(conv ? { conversation_id: conv } : {}) });
              pollGenRef.current += 1;
              lastSeqRef.current = 0;
              await refresh(true);
            })
          }
          onDecide={(runId, approvalId, choice) =>
            runSafely(async () => {
              const conv = sessionId || state.active_session_id || undefined;
              await callTool('app_decide', { run_id: runId, approval_id: approvalId, choice, ...(conv ? { conversation_id: conv } : {}) });
              await refresh(false);
            })
          }
          onAnswer={(runId, approvalId, answers) =>
            runSafely(async () => {
              const conv = sessionId || state.active_session_id || undefined;
              await callTool('app_decide', { run_id: runId, approval_id: approvalId, answers, ...(conv ? { conversation_id: conv } : {}) });
              await refresh(false);
            })
          }
          onDefaultAutonomy={(autonomy) =>
            runSafely(async () => {
              await callTool('app_settings', { autonomy });
              await refresh(false);
            })
          }
          onDefaultSetup={(setup) =>
            runSafely(async () => {
              await callTool('app_settings', { setup });
              await refresh(false);
            })
          }
          onAutonomy={(runId, autonomy) =>
            runSafely(async () => {
              const conv = sessionId || state.active_session_id || undefined;
              await callTool('app_autonomy', { run_id: runId, autonomy, ...(conv ? { conversation_id: conv } : {}) });
              await refresh(false);
            })
          }
          onCommands={async (runId, search) => {
            const conv = sessionId || state.active_session_id || undefined;
            return (await callTool('app_commands', { run_id: runId, search, ...(conv ? { conversation_id: conv } : {}) })).commands || [];
          }}
          onRefreshModels={() =>
            runSafely(async () => {
              await callTool('app_refresh_agents', {});
              await new Promise((r) => setTimeout(r, 400));
              await refresh(false);
            })
          }
          streamExpanded={streamExpanded}
          onToggleExpandStream={() => setStreamExpanded((v) => !v)}
          onExitExpand={() => setStreamExpanded(false)}
        />
      )}

      {tab === 'studio' && (
        <StudioTab
          state={state}
          scopedRuns={scopedRuns}
          workspaceFilter={workspaceFilter}
          onStart={async (args) => {
            const sid = sessionId && sessionId !== '__all__' ? sessionId : state.active_session_id || undefined;
            await callTool('app_start', { ...args, ...(sid ? { host_session_id: sid } : {}) });
            await refresh(false);
          }}
          onSend={async (runId, text) => {
            const conv = sessionId || state.active_session_id || undefined;
            await callTool('app_send', { run_id: runId, text, ...(conv ? { conversation_id: conv } : {}) });
            await refresh(false);
          }}
          onOpenRun={(runId) => {
            handleSelectRun(runId);
            setTab('stage');
          }}
        />
      )}

      {tab === 'board' && (
        <BoardTab
          board={state.board}
          boardCwd={(workspaceFilter && workspaceFilter !== '__all__' ? workspaceFilter : '') || state.cwd || ''}
          scopedRuns={scopedRuns}
          onRefresh={() => runSafely(() => refresh(false))}
          onPost={(args) =>
            runSafely(async () => {
              await callTool('app_board_post', args);
              await refresh(false);
            })
          }
        />
      )}

      {tab === 'telemetry' && (
        <TelemetryTab
          telemetry={state.telemetry}
          runs={state.runs}
          workspaces={workspaces}
          workspaceFilter={workspaceFilter}
          sessionId={sessionId}
          onSelectWorkspace={handleWorkspaceChange}
          onSelectSession={handleSessionChange}
          ageS={ageS}
        />
      )}

      <footer class="brand-footer">
        <span><strong>Qualixar</strong> ModStage · AI Reliability Engineering</span>
        <span>© 2026 Varun Pratap Bhardwaj · MIT</span>
      </footer>
    </div>
  );
}

render(<ModStageApp />, document.getElementById('root')!);
