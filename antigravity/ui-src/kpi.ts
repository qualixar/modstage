// The four numbers in the top bar's tiles, from runs already classified (see classifyRun in utils.tsx).
// A run that is not working is counted as finished: it completed, it is ready for the next message, or it failed.
// None of the three may fall between the tiles.
export type Kind = 'needs_you' | 'live' | 'open' | 'paused' | 'error' | 'completed';
export type Classed = { isWorking: boolean; isNeedsYou: boolean; kind: Kind };

export interface Kpi {
  working: number;
  cliWorking: number;
  subWorking: number;
  needsYou: number;
  /** completed + ready + failed, CLI runs and subagents together */
  finished: number;
  cliFinished: number;
  subFinished: number;
  /** of the finished ones: CLI runs ready for the next message, and runs that failed */
  cliReady: number;
  failed: number;
}

export function kpiCounts(cli: Classed[], subagents: Classed[]): Kpi {
  const cliWorking = cli.filter((c) => c.isWorking).length;
  const subWorking = subagents.filter((c) => c.isWorking).length;
  // a run waiting on an approval is counted in NEEDS YOU, not twice
  const idle = (c: Classed) => !c.isWorking && !c.isNeedsYou;
  const cliFinished = cli.filter(idle).length;
  const subFinished = subagents.filter(idle).length;
  return {
    working: cliWorking + subWorking,
    cliWorking,
    subWorking,
    needsYou: cli.filter((c) => c.isNeedsYou).length,
    finished: cliFinished + subFinished,
    cliFinished,
    subFinished,
    cliReady: cli.filter((c) => idle(c) && c.kind === 'open').length,
    failed: [...cli, ...subagents].filter((c) => idle(c) && c.kind === 'error').length,
  };
}
