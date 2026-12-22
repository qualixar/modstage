import type { JSX } from 'preact';
import { useEffect, useRef, useState } from 'preact/hooks';
import type { Command, PendingApproval } from '../types';

/** A question an agent asks: pick, type, or skip. The answers go back only when every needed one is there. */
export function QuestionCard({ item, busy, onAnswer, onSkip }: {
  item: PendingApproval;
  busy: boolean;
  onAnswer: (answers: Record<string, string[]>) => void;
  onSkip: () => void;
}): JSX.Element {
  const [picked, setPicked] = useState<Record<string, string[]>>({});
  const [typed, setTyped] = useState<Record<string, string>>({});
  const questions = item.questions || [];

  const answers: Record<string, string[]> = {};
  for (const q of questions) {
    const own = (typed[q.id] || '').trim();
    const all = q.multi ? [...(picked[q.id] || []), ...(own ? [own] : [])] : own ? [own] : picked[q.id] || [];
    if (all.length) answers[q.id] = all;
  }
  const ready = questions.every((q) => !q.required || answers[q.id]);

  const pick = (qid: string, value: string, multi: boolean) => {
    setPicked((prev) => {
      const now = prev[qid] || [];
      const next = now.includes(value) ? now.filter((v) => v !== value) : multi ? [...now, value] : [value];
      return { ...prev, [qid]: next };
    });
    if (!multi) setTyped((prev) => ({ ...prev, [qid]: '' }));
  };

  return (
    <form
      class="inbox-card"
      onSubmit={(e) => {
        e.preventDefault();
        if (ready && !busy) onAnswer(answers);
      }}
    >
      <strong>? {item.engine} asks</strong>
      {questions.length !== 1 && <div>{item.title}</div>}
      {questions.map((q) => (
        <fieldset key={q.id} class="ask">
          <legend>{q.text}{q.required ? '' : ' (optional)'}</legend>
          <div class="row" style="flex-wrap:wrap;gap:6px">
            {q.options.map((o) => {
              const on = (picked[q.id] || []).includes(o.value);
              return (
                <button key={o.value} type="button" class={`btn sm ${on ? 'primary' : ''}`} aria-pressed={on} title={o.description} onClick={() => pick(q.id, o.value, q.multi)}>
                  {o.label}
                </button>
              );
            })}
          </div>
          {q.free && (
            <input
              {...(q.type === 'number' || q.type === 'integer' ? { type: 'number' as const, step: q.type === 'integer' ? 1 : 'any' } : { type: 'text' as const })}
              aria-label={q.text}
              placeholder={q.options.length ? 'or type your own answer' : 'Your answer'}
              value={typed[q.id] || ''}
              onInput={(e) => {
                const v = (e.target as HTMLInputElement).value;
                setTyped((prev) => ({ ...prev, [q.id]: v }));
                if (v && !q.multi) setPicked((prev) => ({ ...prev, [q.id]: [] }));
              }}
            />
          )}
        </fieldset>
      ))}
      <div class="row">
        <button type="submit" class="btn ok sm" disabled={!ready || busy}>Answer</button>
        <button type="button" class="btn sm" disabled={busy} onClick={onSkip}>Skip</button>
      </div>
    </form>
  );
}

/** The commands that fit what is typed after a slash. Arrow keys move, Enter or Tab takes one, Escape closes. */
export function useCommands(draft: string, setDraft: (v: string) => void, load: (search: string) => Promise<Command[]>) {
  const typing = /^\/([\w:.\-]*)$/.exec(draft);
  const word = typing ? typing[1] : null;
  const [rows, setRows] = useState<Command[]>([]);
  const [at, setAt] = useState<number>(0);
  const [closed, setClosed] = useState<string>('');
  const loadRef = useRef(load);
  loadRef.current = load;

  useEffect(() => {
    if (word === null) {
      setRows([]);
      return;
    }
    let alive = true;
    const t = setTimeout(() => {
      loadRef.current(word).then(
        (got) => {
          if (!alive) return;
          setRows(got.slice(0, 40));
          setAt(0);
        },
        () => alive && setRows([]),
      );
    }, 80);
    return () => {
      alive = false;
      clearTimeout(t);
    };
  }, [word]);

  const open = word !== null && rows.length > 0 && closed !== draft;
  const take = (c: Command) => setDraft(`/${c.name} `);
  const onKey = (e: KeyboardEvent): boolean => {
    if (!open) return false;
    if (e.key === 'ArrowDown') setAt((v) => (v + 1) % rows.length);
    else if (e.key === 'ArrowUp') setAt((v) => (v - 1 + rows.length) % rows.length);
    else if (e.key === 'Escape') setClosed(draft);
    else if (e.key === 'Tab' || (e.key === 'Enter' && rows[at].name !== word)) take(rows[at]);
    else return false;
    e.preventDefault();
    return true;
  };
  return { open, rows, at, take, onKey };
}

export function CommandList({ c }: { c: ReturnType<typeof useCommands> }): JSX.Element | null {
  const list = useRef<HTMLUListElement>(null);
  useEffect(() => {
    list.current?.children[c.at]?.scrollIntoView({ block: 'nearest' });
  }, [c.at, c.open]);
  if (!c.open) return null;
  return (
    <ul class="cmds" role="listbox" id="cmdList" ref={list}>
      {c.rows.map((r, i) => (
        <li key={r.name} role="option" aria-selected={i === c.at} class={i === c.at ? 'on' : ''} onMouseDown={(e) => { e.preventDefault(); c.take(r); }}>
          <strong>/{r.name}</strong>{r.hint && <em> {r.hint}</em>} <span>{r.description}</span>
        </li>
      ))}
    </ul>
  );
}
