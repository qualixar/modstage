import type { JSX } from 'preact';
import { useState } from 'preact/hooks';
import { briefFor, makesText, studiosOf, studioStates, wall, wants } from '../studio';
import type { RunSummary, StatePayload } from '../types';
import { RobotAvatar, safeHex } from '../utils';
import { AttachRow, MediaView, useAttachments } from './Media';

const PAGE = 12; // a clip in a host arrives through tool calls, so the wall loads a page at a time
const KINDS: [string, string][] = [['any', 'Anything'], ['image', 'Pictures'], ['video', 'Video'], ['3d', '3D']];

interface StudioTabProps {
  state: StatePayload;
  scopedRuns: RunSummary[];
  workspaceFilter: string;
  onStart: (args: { engine: string; prompt: string; cwd?: string; files?: string[] }) => Promise<void>;
  onSend: (runId: string, text: string) => Promise<void>;
  onOpenRun: (runId: string) => void;
}

/** One brief to several studios, and everything they make on one wall. */
export function StudioTab({ state, scopedRuns, workspaceFilter, onStart, onSend, onOpenRun }: StudioTabProps): JSX.Element {
  const [kind, setKind] = useState<string>('any');
  const [picked, setPicked] = useState<string[]>([]);
  const [prompt, setPrompt] = useState<string>('');
  const [cwdDraft, setCwdDraft] = useState<string>('');
  const [starting, setStarting] = useState<boolean>(false);
  const [problem, setProblem] = useState<string>('');
  const [shown, setShown] = useState<number>(PAGE);
  const [changing, setChanging] = useState<string>('');
  const [change, setChange] = useState<string>('');
  const attach = useAttachments();

  const studios = studiosOf(state.agents);
  const ids = new Set(studios.map((s) => s.id));
  const able = studios.filter((s) => s.installed && wants(s, kind));
  const chosen = able.filter((s) => picked.includes(s.id));
  const cwd = cwdDraft || (workspaceFilter !== '__all__' ? workspaceFilter : '') || state.cwd || '';
  const runs = scopedRuns.filter((r) => ids.has(r.engine) || r.media?.length);
  const { waiting, busy, empty } = studioStates(scopedRuns, ids);
  const items = wall(runs, kind);

  const toggle = (id: string) => {
    setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));
  };

  const start = async () => {
    if (!prompt.trim() || !chosen.length || starting || attach.busy) return;
    setStarting(true);
    setProblem('');
    const files = attach.files.map((f) => f.path);
    const results = await Promise.allSettled(
      chosen.map((s) => onStart({ engine: s.id, prompt: briefFor(s, prompt.trim(), chosen.length > 1), cwd: cwd || undefined, ...(files.length ? { files } : {}) })),
    );
    const failed = results.flatMap((r, i) => (r.status === 'rejected' ? [`${chosen[i].name}: ${String(r.reason?.message || r.reason)}`] : []));
    setProblem(failed.join(' · '));
    if (!failed.length) {
      setPrompt('');
      attach.clear();
    }
    setStarting(false);
  };

  const sendChange = async (runId: string) => {
    if (!change.trim()) return;
    setProblem('');
    try {
      await onSend(runId, change.trim());
      setChanging('');
      setChange('');
    } catch (e: any) {
      setProblem(String(e?.message || e));
    }
  };

  return (
    <div class="studio">
      <div class="card">
        <div class="section-head">
          <div class="section-title">Studio <span class="section-sub">one brief, as many studios as you like, each on your own plan</span></div>
          <div class="filters" style="margin:0">
            {KINDS.map(([id, label]) => (
              <button key={id} type="button" class={`fchip ${kind === id ? 'active' : ''}`} data-kind={id} aria-pressed={kind === id}
                onClick={() => { setKind(id); setShown(PAGE); }}>{label}</button>
            ))}
          </div>
        </div>
        <div class="studio-picks">
          {studios.map((s) => {
            const can = s.installed && wants(s, kind);
            const on = chosen.some((c) => c.id === s.id);
            const working = busy.some((r) => r.engine === s.id);
            return (
              <button key={s.id} type="button" class={`studio-pick ${on ? 'picked' : ''}`} data-studio={s.id} aria-pressed={on} disabled={!can}
                title={s.installed ? s.note : s.install} style={`--c:${safeHex(s.color)}`} onClick={() => toggle(s.id)}>
                <RobotAvatar colour={s.color || '#8E9AAF'} state={!s.installed ? 'ended' : working ? 'working' : 'idle'} size={34} />
                <span class="studio-pick-text">
                  <strong>{s.name}</strong>
                  <span>{!s.installed ? 'not installed' : working ? 'making it now' : makesText(s)}</span>
                </span>
              </button>
            );
          })}
        </div>
        {chosen.filter((s) => s.note?.includes('needs')).map((s) => (
          <div key={s.id} class="muted">{s.name} {s.note}</div>
        ))}
        <textarea id="studioPrompt" placeholder="Describe the picture or the shot…" value={prompt}
          onInput={(e) => setPrompt((e.target as HTMLTextAreaElement).value)} {...attach.on} />
        <AttachRow a={attach} />
        <div class="row">
          <input type="text" id="studioCwd" aria-label="Folder to save in" value={cwd} placeholder="Folder to save in" style="flex:1;min-width:160px"
            onInput={(e) => setCwdDraft((e.target as HTMLInputElement).value)} />
          <button type="button" class="btn primary" id="studioStart" disabled={starting || !prompt.trim() || !chosen.length} onClick={() => void start()}>
            {starting ? 'Starting…' : chosen.length > 1 ? `Make it in ${chosen.length} studios` : chosen.length ? `Make it in ${chosen[0].name}` : 'Pick a studio'}
          </button>
        </div>
        {problem && <div class="ev error">{problem}</div>}
      </div>

      <div class="wall" id="studioWall">
        {waiting.map((r) => (
          <button key={r.id} type="button" class="wall-card making" style="--c:var(--warn)" onClick={() => onOpenRun(r.id)}>
            <RobotAvatar colour={r.color || '#8E9AAF'} state="waiting" size={56} />
            <strong>{r.name} needs you</strong>
            <span class="muted">{r.pending?.[0]?.title || 'It asked a question'} · press to answer</span>
          </button>
        ))}
        {busy.map((r) => (
          <button key={r.id} type="button" class="wall-card making" style={`--c:${safeHex(r.color)}`} onClick={() => onOpenRun(r.id)}>
            <RobotAvatar colour={r.color || '#8E9AAF'} state="working" size={56} />
            <strong>{r.name}</strong>
            <span class="muted">{r.activity || 'working'} · {r.elapsed_s}s</span>
          </button>
        ))}
        {empty.map((r) => (
          <button key={r.id} type="button" class="wall-card none" style={`--c:${safeHex(r.color)}`} onClick={() => onOpenRun(r.id)}>
            <strong>{r.name} made no file</strong>
            <span class="muted">{r.error || `${r.label}: open the run to read why.`}</span>
          </button>
        ))}
        {items.slice(0, shown).map(({ run, item }) => (
          <div key={`${run.id}/${item.id}`} class="wall-card" style={`--c:${safeHex(run.color)}`} data-wall={item.id}>
            <div class="wall-head">
              <strong>{run.name || run.engine}</strong>
              <span class="muted" title={run.label}>{run.label}</span>
            </div>
            <MediaView runId={run.id} item={item} />
            <div class="row">
              <button type="button" class="btn sm" onClick={() => onOpenRun(run.id)}>Open run</button>
              {!run.archived && !run.read_only && (
                <button type="button" class="btn sm" onClick={() => { setChanging(changing === item.id ? '' : item.id); setChange(''); }}>Ask for a change</button>
              )}
            </div>
            {changing === item.id && (
              <div class="composer">
                <input type="text" aria-label={`Change ${item.name}`} placeholder="Make it sunset…" value={change}
                  onInput={(e) => setChange((e.target as HTMLInputElement).value)}
                  onKeyDown={(e) => { if (e.key === 'Enter') void sendChange(run.id); }} />
                <button type="button" class="btn sm primary" disabled={!change.trim()} onClick={() => void sendChange(run.id)}>Send</button>
              </div>
            )}
          </div>
        ))}
        {!items.length && !busy.length && !waiting.length && !empty.length && (
          <div class="wall-empty">Nothing made yet. Pick one or more studios above, write what you want, and every picture and clip appears here.</div>
        )}
      </div>
      {items.length > shown && (
        <button type="button" class="btn" onClick={() => setShown((n) => n + PAGE)}>Show {Math.min(PAGE, items.length - shown)} more</button>
      )}
    </div>
  );
}
