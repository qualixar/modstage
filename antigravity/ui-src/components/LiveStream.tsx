import type { JSX } from 'preact';
import { useEffect, useRef, useState } from 'preact/hooks';
import type { Command, EventRow, RunSummary } from '../types';
import { classifyRun, fmtTs, safeHex } from '../utils';
import { CommandList, useCommands } from './Ask';
import { AttachRow, MediaView, useAttachments } from './Media';

interface LiveStreamProps {
  selectedRun?: RunSummary;
  events: EventRow[];
  partial: string;
  workspaceFilter: string;
  onSend: (runId: string, text: string, now?: boolean, files?: string[]) => Promise<void>;
  onCommands: (runId: string, search: string) => Promise<Command[]>;
  onInterrupt: (runId: string) => Promise<void>;
  onCloseRun: (runId: string) => Promise<void>;
  onNewRunForEngine?: (engine: string, cwd?: string, preferredModel?: string) => void;
  expanded?: boolean;
  onToggleExpand?: () => void;
}

const FILTER_KINDS = [
  { id: 'all', label: 'All' },
  { id: 'tool', label: 'Tools' },
  { id: 'edit', label: 'Edits' },
  { id: 'thinking', label: 'Thinkings' },
  { id: 'message', label: 'Messages' },
  { id: 'media', label: 'Media' },
  { id: 'denied', label: 'Approvals' },
] as const;

function matchesFilter(ev: EventRow, filterKind: string, search: string): boolean {
  if (filterKind !== 'all') {
    if (filterKind === 'denied' && ev.kind !== 'denied' && ev.kind !== 'warning') return false;
    if (filterKind === 'message' && ev.kind !== 'message' && ev.kind !== 'you') return false;
    if (filterKind !== 'denied' && filterKind !== 'message' && ev.kind !== filterKind) return false;
  }
  if (search && !`${ev.text} ${ev.detail || ''}`.toLowerCase().includes(search)) return false;
  return true;
}

export function LiveStream({
  selectedRun,
  events,
  partial,
  workspaceFilter,
  onSend,
  onCommands,
  onInterrupt,
  onCloseRun,
  onNewRunForEngine,
  expanded = false,
  onToggleExpand,
}: LiveStreamProps): JSX.Element {
  const [filterKind, setFilterKind] = useState<string>('all');
  const [search, setSearch] = useState<string>('');
  const [draft, setDraft] = useState<string>('');
  const [sending, setSending] = useState<boolean>(false);
  const [confirmClose, setConfirmClose] = useState<boolean>(false);
  const [sizePreset, setSizePreset] = useState<'sm' | 'md' | 'lg'>('md');
  const [composerOpen, setComposerOpen] = useState<boolean>(true);
  const attach = useAttachments();
  const feedRef = useRef<HTMLDivElement>(null);
  const nearBottomRef = useRef<boolean>(true);
  const prevRunIdRef = useRef<string>('');

  const runId = selectedRun?.id || '';
  const cmds = useCommands(draft, setDraft, (search) => (selectedRun?.commands ? onCommands(runId, search) : Promise.resolve([])));

  useEffect(() => {
    if (prevRunIdRef.current !== runId) {
      prevRunIdRef.current = runId;
      nearBottomRef.current = true;
      setDraft('');
      attach.clear();
      setConfirmClose(false);
    }
  }, [runId]);

  const handleScroll = () => {
    const el = feedRef.current;
    if (!el) return;
    nearBottomRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
  };

  const filtered = events.filter((ev) => matchesFilter(ev, filterKind, search.toLowerCase()));
  const lastEvSeq = events.length ? events[events.length - 1].seq : 0;

  useEffect(() => {
    const el = feedRef.current;
    if (el && nearBottomRef.current) {
      el.scrollTop = el.scrollHeight;
    }
  }, [filtered.length, lastEvSeq, runId, partial]);

  // a picture or video grows when it loads: stay at the end if the person was there
  useEffect(() => {
    const el = feedRef.current;
    if (!el) return;
    const settle = () => {
      if (nearBottomRef.current) el.scrollTop = el.scrollHeight;
    };
    el.addEventListener('load', settle, true);
    el.addEventListener('loadedmetadata', settle, true);
    return () => {
      el.removeEventListener('load', settle, true);
      el.removeEventListener('loadedmetadata', settle, true);
    };
  }, []);

  const submit = async (text: string, now = false, keepDraft = false) => {
    if (!selectedRun || sending) return;
    const trimmed = text.trim() || (attach.files.length ? 'Look at the attached files.' : '');
    if (!trimmed || attach.busy) return;
    setSending(true);
    try {
      await onSend(selectedRun.id, trimmed, now, attach.files.map((f) => f.path));
      attach.clear();
      if (!keepDraft && (!now || draft.trim() === trimmed)) setDraft('');
      nearBottomRef.current = true;
    } finally {
      setSending(false);
    }
  };

  const emptyMsg = selectedRun
    ? 'No matching events yet.'
    : workspaceFilter
      ? 'No runs in this workspace yet.'
      : 'Pick an agent above to start a run.';

  const runCls = selectedRun ? classifyRun(selectedRun) : null;
  const isRunning = Boolean(runCls?.isWorking);
  const isReadOnly = Boolean(runCls?.isReadOnly);
  const isCompletedCli = Boolean(selectedRun && !runCls?.isSubagent && (selectedRun.archived || selectedRun.status === 'done'));
  const streamTitle =
    runCls?.isSubagent
      ? 'Antigravity Subagent Stream'
      : isCompletedCli
        ? 'Completed CLI Stream'
        : 'Live CLI Stream';

  return (
    <div class={`card feed-wrap ${expanded ? 'expanded' : ''}`}>
      <div class="section-head" style="margin-bottom:4px">
        <div class="section-title">
          {streamTitle}
          {selectedRun && (isReadOnly || runCls?.isCompleted) && (
            <span class="pill neutral">Read-only</span>
          )}
          {selectedRun && (
            <span class="section-sub mono">
              {selectedRun.name || selectedRun.engine} · {selectedRun.id.length > 16 ? selectedRun.id.slice(0, 12) : selectedRun.id}
            </span>
          )}
        </div>
        <div class="row" style="gap:4px">
          {!expanded && (['sm', 'md', 'lg'] as const).map((sz) => (
            <button
              key={sz}
              type="button"
              class={`fchip ${sizePreset === sz ? 'active' : ''}`}
              id={`streamSz_${sz}`}
              title={`Stream height: ${sz.toUpperCase()}`}
              onClick={() => setSizePreset(sz)}
            >
              {sz === 'sm' ? 'S' : sz === 'md' ? 'M' : 'L'}
            </button>
          ))}
          {onToggleExpand && (
            <button type="button" class="btn sm" id="expandStreamBtn" onClick={onToggleExpand}>
              {expanded ? '⤡ Normal view' : '⤢ Expand stream'}
            </button>
          )}
        </div>
      </div>

      <div class="filters">
        {FILTER_KINDS.map((fk) => (
          <button
            key={fk.id}
            type="button"
            class={`fchip ${filterKind === fk.id ? 'active' : ''}`}
            data-fk={fk.id}
            onClick={() => setFilterKind(fk.id)}
          >
            {fk.label}
          </button>
        ))}
        <input
          type="text"
          id="filterSearch"
          placeholder="Search logs…"
          value={search}
          onInput={(e) => setSearch((e.target as HTMLInputElement).value)}
          style="flex:1;min-width:110px;padding:3px 7px;font-size:11px"
        />
      </div>

      <div class={`feed sz-${sizePreset}`} id="feedBox" ref={feedRef} onScroll={handleScroll}>
        {filtered.length > 0 ? (
          filtered.map((ev) => {
            const cls = ev.kind === 'status' && ev.text.includes('allow') ? 'approval' : ev.kind;
            const icon =
              ev.kind === 'you' ? '›' :
              ev.kind === 'tool' ? '●' :
              ev.kind === 'result' ? '⎿' :
              ev.kind === 'denied' ? '⚑' :
              ev.kind === 'edit' ? '✎' :
              ev.kind === 'thinking' ? '✻' :
              ev.kind === 'media' ? '▣' :
              ev.kind === 'message' ? '◆' : '•';
            const label = ev.kind === 'you' ? 'you' : ev.kind === 'message' ? 'reply' : ev.kind;
            const detailLines = ev.detail ? ev.detail.split('\n').length : 0;
            return (
              <div key={ev.seq} class={`ev ${cls}`} data-seq={ev.seq}>
                <div class="ev-head">
                  <span>
                    <strong>{icon} {label}</strong> {ev.text}
                  </span>
                  <span class="ev-ts">{fmtTs(ev.ts)}</span>
                </div>
                {ev.media && selectedRun && <MediaView runId={selectedRun.id} item={ev.media} />}
                {ev.detail && !ev.media && (
                  <details>
                    <summary>⎿ {detailLines} line{detailLines === 1 ? '' : 's'}</summary>
                    <pre>{ev.detail}</pre>
                  </details>
                )}
              </div>
            );
          })
        ) : (
          <div class="muted">{emptyMsg}</div>
        )}
      </div>

      {isRunning && selectedRun && (
        <div class="ev thinking" style="margin-top:6px">
          ✻ {partial ? `writing: ${partial.slice(-240)}` : `${selectedRun.activity} · ${selectedRun.elapsed_s}s`}
        </div>
      )}

      {selectedRun && isReadOnly && (() => {
        const launchEngine = runCls?.isSubagent ? 'antigravity' : selectedRun.engine;
        const launchLabel = runCls?.isSubagent ? 'Antigravity' : (selectedRun.name || selectedRun.engine);
        const headline = runCls?.isSubagent
          ? (isRunning
            ? '● Live Mirror · Read-only'
            : selectedRun.status === 'error'
              ? '× Stopped Subagent · Read-only'
              : '✓ Finished Subagent · Read-only')
          : (selectedRun.status === 'error'
            ? '× Ended with error · Read-only'
            : '✓ Completed CLI · Read-only');
        const subline = runCls?.isSubagent
          ? (isRunning
            ? 'Managed by your active Antigravity chat. Steer there, or launch an independent CLI run.'
            : 'Completed Antigravity subagent transcript (read-only).')
          : 'This CLI process is closed and can no longer receive messages. Start a new run to continue.';
        return (
          <div class="composer-box readonly">
            <div class="readonly-row">
              <div class="readonly-copy">
                <strong>{headline}</strong>
                <span class="muted">{subline}</span>
              </div>
              <div class="row" style="gap:6px">
                {onNewRunForEngine && launchEngine && (
                  <button
                    type="button"
                    class="btn primary sm"
                    id="newEngineRunBtn"
                    onClick={() => onNewRunForEngine(launchEngine, selectedRun.cwd, selectedRun.model || undefined)}
                  >
                    + New {launchLabel} run
                  </button>
                )}
                {selectedRun.archived && (
                  <button type="button" class="btn sm" onClick={() => void onCloseRun(selectedRun.id)}>
                    Dismiss
                  </button>
                )}
              </div>
            </div>
          </div>
        );
      })()}

      {selectedRun && !isReadOnly && (
        <div class="composer-box" style={`border-color:${safeHex(selectedRun.color)}`}>
          {selectedRun.status === 'done' && (
            <div class="readonly-row" style="padding-bottom:4px;border-bottom:1px dashed var(--bd)">
              <span class="muted">Process exited — send a message to resume with recap, or start fresh.</span>
              {onNewRunForEngine && (
                <button
                  type="button"
                  class="btn sm"
                  id="newEngineRunBtn"
                  onClick={() => onNewRunForEngine(selectedRun.engine, selectedRun.cwd, selectedRun.model || undefined)}
                >
                  + New {selectedRun.name || selectedRun.engine} run
                </button>
              )}
            </div>
          )}
          <div class="row" style="justify-content:space-between">
            <span class="muted">
              <strong>Message {selectedRun.name || selectedRun.engine}</strong> ·{' '}
              {selectedRun.steer === 'native' ? 'joins running turn now' : 'queues or interrupts'}
            </span>
            <div class="row">
              {composerOpen && (
                <>
                  <button type="button" class="btn sm" onClick={() => void submit('Give a brief status update.', false, true)}>
                    Status?
                  </button>
                  <button type="button" class="btn sm" onClick={() => void submit('Wrap up and summarize.', false, true)}>
                    Wrap up
                  </button>
                  <button type="button" class="btn danger sm" onClick={() => void onInterrupt(selectedRun.id)}>
                    ■ Interrupt
                  </button>
                  <button
                    type="button"
                    class={`btn sm ${confirmClose ? 'danger' : ''}`}
                    onClick={() => {
                      if (!confirmClose) {
                        setConfirmClose(true);
                        return;
                      }
                      setConfirmClose(false);
                      void onCloseRun(selectedRun.id);
                    }}
                  >
                    {confirmClose ? 'Confirm close?' : '× Close'}
                  </button>
                </>
              )}
              <button
                type="button"
                class="btn sm"
                id="toggleComposerBtn"
                onClick={() => setComposerOpen((v) => !v)}
              >
                {composerOpen ? 'Hide' : 'Show'}
              </button>
            </div>
          </div>
          {composerOpen && <AttachRow a={attach} />}
          {composerOpen && <CommandList c={cmds} />}
          {composerOpen && (
            <div class="composer" {...attach.on}>
              <input
                type="text"
                id="compInp"
                placeholder={`Steer ${selectedRun.name || selectedRun.engine}…${selectedRun.commands ? ` or type / for its ${selectedRun.commands} commands` : ''}`}
                autocomplete="off"
                value={draft}
                onInput={(e) => setDraft((e.target as HTMLInputElement).value)}
                onKeyDown={(e) => {
                  if (!cmds.onKey(e) && e.key === 'Enter') void submit(draft, false);
                }}
              />
              <button
                type="button"
                class="btn primary sm"
                id="sendBtn"
                disabled={sending}
                onClick={() => void submit(draft, false)}
              >
                Send
              </button>
              <button
                type="button"
                class="btn sm"
                id="sendNowBtn"
                disabled={sending}
                onClick={() => void submit(draft || 'Continue with queued instructions.', true)}
              >
                Interrupt &amp; send
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
