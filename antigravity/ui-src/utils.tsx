import type { JSX } from 'preact';
import type { RunSummary, Usage } from './types';

export { classifyRun } from './classify';
export type { RunClassification, RunStateKind } from './classify';

export const safeHex = (c: unknown, fb = '#8E9AAF'): string =>
  typeof c === 'string' && /^#[0-9a-fA-F]{3,8}$/.test(c) ? c : fb;

export const kNum = (n: number | null | undefined): string => {
  if (n == null) return '0';
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1000) return `${(n / 1000).toFixed(1)}k`;
  return String(n);
};

export const fmtTs = (ts?: number): string =>
  ts ? new Date(ts * 1000).toTimeString().slice(0, 8) : '';

export function usageMetrics(u: Usage) {
  const cached = Math.max(0, u.cached || 0);
  const totalIn = Math.max(cached, u.input || 0);
  const uncached = Math.max(0, totalIn - cached);
  const hitPct = totalIn > 0 ? Math.round((cached / totalIn) * 100) : null;
  return { cached, totalIn, uncached, out: u.output || 0, reasoning: u.reasoning || 0, hitPct };
}

export function LogoMark(): JSX.Element {
  return (
    <svg width="24" height="24" viewBox="0 0 512 512" aria-hidden="true">
      <rect width="512" height="512" rx="104" fill="#0B1221" />
      <rect x="176" y="104" width="162" height="150" rx="36" fill="#C28AE9" />
      <rect x="40" y="206" width="172" height="140" rx="36" fill="#6A9CF8" />
      <rect x="300" y="206" width="172" height="140" rx="36" fill="#DEAB60" />
      <rect x="145" y="272" width="222" height="200" rx="36" fill="#E47756" />
    </svg>
  );
}

export function RobotAvatar({
  colour,
  state,
  size = 34,
}: {
  colour: string;
  state: 'working' | 'waiting' | 'idle' | 'ended' | 'failed';
  size?: number;
}): JSX.Element {
  const c = safeHex(colour);
  const ink = '#0F1530';
  const ball = state === 'failed' ? '#F7768E' : state === 'waiting' ? '#F5B93A' : c;
  return (
    <svg width={size} height={size} viewBox="0 0 48 48" aria-hidden="true" class={state === 'working' ? 'bot-running-svg' : ''}>
      <rect x="2.2" y="24" width="4.6" height="9" rx="2.3" fill={c} stroke={ink} stroke-width="2" />
      <rect x="41.2" y="24" width="4.6" height="9" rx="2.3" fill={c} stroke={ink} stroke-width="2" />
      <path d="M24 15.5V9" stroke={ink} stroke-width="2.4" stroke-linecap="round" />
      <circle
        cx="24"
        cy="6.6"
        r="3.4"
        fill={ball}
        stroke={ink}
        stroke-width="2"
        class={state === 'working' || state === 'waiting' ? 'pulse' : ''}
      />
      <rect x="6" y="15" width="36" height="28" rx="10" fill={c} stroke={ink} stroke-width="2.4" />
      {state === 'ended' ? (
        <path d="M14 28.5q3.5-3.2 7 0M27 28.5q3.5-3.2 7 0" stroke={ink} stroke-width="2.2" stroke-linecap="round" fill="none" />
      ) : state === 'failed' ? (
        <path d="M14.5 24l6 6M20.5 24l-6 6M27.5 24l6 6M33.5 24l-6 6" stroke={ink} stroke-width="2.2" stroke-linecap="round" />
      ) : (
        <>
          <circle cx="17.5" cy="27" r="3.6" fill={ink} />
          <circle cx="30.5" cy="27" r="3.6" fill={ink} />
        </>
      )}
      {state === 'failed' ? (
        <path d="M20 37q4-3 8 0" stroke={ink} stroke-width="2" stroke-linecap="round" fill="none" />
      ) : state === 'ended' ? (
        <path d="M21 36.5h6" stroke={ink} stroke-width="2" stroke-linecap="round" />
      ) : (
        <path d="M20 35.5q4 3.4 8 0" stroke={ink} stroke-width="2" stroke-linecap="round" fill="none" />
      )}
    </svg>
  );
}
