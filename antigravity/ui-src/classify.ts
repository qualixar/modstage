// How one run is classified for the panel (working, needs you, ready, paused, error, completed). No JSX or DOM here,
// so the counting built on it can be tested without the UI toolkit.
import type { RunSummary } from './types';

export type RunStateKind = 'needs_you' | 'live' | 'open' | 'paused' | 'error' | 'completed';

export interface RunClassification {
  isSubagent: boolean;
  isWorking: boolean;
  isNeedsYou: boolean;
  isCompleted: boolean;
  isReadOnly: boolean;
  isOpenCli: boolean;
  kind: RunStateKind;
  glyph: string;
  label: string;
  heroLabel: string;
  cssClass: 'live' | 'open' | 'warn' | 'bad' | 'done';
  priority: number;
}

export function classifyRun(r: RunSummary): RunClassification {
  const isSubagent = r.source === 'antigravity_subagent';
  const isWorking = r.status === 'running' || r.status === 'starting';
  const isNeedsYou = !isSubagent && Boolean(r.pending?.length);
  const isReadOnly = Boolean(r.read_only || r.archived || isSubagent);
  const isCompleted = Boolean(r.archived || r.read_only || r.status === 'done' || (isSubagent && !isWorking));
  const isOpenCli = !isSubagent && !isCompleted && !isWorking && r.status !== 'error';

  if (isNeedsYou) {
    return {
      isSubagent, isWorking, isNeedsYou, isCompleted: false, isReadOnly: false, isOpenCli: false,
      kind: 'needs_you', glyph: '⚑', label: 'needs you', heroLabel: 'Needs you', cssClass: 'warn', priority: 0,
    };
  }
  if (isWorking) {
    return {
      isSubagent, isWorking, isNeedsYou: false, isCompleted: false, isReadOnly, isOpenCli: false,
      kind: 'live', glyph: '●', label: 'running', heroLabel: 'Running', cssClass: 'live', priority: 1,
    };
  }
  if (!isCompleted && r.status === 'error') {
    return {
      isSubagent, isWorking: false, isNeedsYou: false, isCompleted: false, isReadOnly, isOpenCli: false,
      kind: 'error', glyph: '×', label: 'error', heroLabel: 'Error', cssClass: 'bad', priority: 2,
    };
  }
  if (isCompleted) {
    const failed = r.status === 'error';
    return {
      isSubagent, isWorking: false, isNeedsYou: false, isCompleted: true, isReadOnly, isOpenCli: false,
      kind: 'completed', glyph: failed ? '×' : '✓', label: failed ? 'stopped' : 'completed',
      heroLabel: failed ? 'Stopped' : 'Completed', cssClass: failed ? 'bad' : 'done', priority: 5,
    };
  }
  if (r.status === 'interrupted') {
    return {
      isSubagent, isWorking: false, isNeedsYou: false, isCompleted: false, isReadOnly: false, isOpenCli: true,
      kind: 'paused', glyph: '◎', label: 'paused', heroLabel: 'Paused · Ready to reply', cssClass: 'warn', priority: 3,
    };
  }
  return {
    isSubagent, isWorking: false, isNeedsYou: false, isCompleted: false, isReadOnly: false, isOpenCli: true,
    kind: 'open', glyph: '✓', label: 'ready', heroLabel: 'Turn done · Ready to reply', cssClass: 'open', priority: 4,
  };
}
