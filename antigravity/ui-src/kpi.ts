// The numbers in the top bar's tiles, from runs already classified (classifyRun in classify.ts) plus their status.
// A run that is not working and not waiting on you is finished: it completed, it is ready for the next message (idle or
// paused by the person), or it failed. None of the three may fall between the tiles.
export type Classed = { isWorking: boolean; isNeedsYou: boolean; isOpenCli: boolean; status: string };

export interface Kpi {
  working: number;
  cliWorking: number;
  subWorking: number;
  needsYou: number;
  /** completed + ready + failed, CLI runs and subagents together */
  finished: number;
  cliFinished: number;
  subFinished: number;
  /** of the finished ones: CLI runs ready for the next message, and runs that ended in an error */
  cliReady: number;
  failed: number;
}

export function kpiCounts(cli: Classed[], subagents: Classed[]): Kpi {
  const cliWorking = cli.filter((c) => c.isWorking).length;
  const subWorking = subagents.filter((c) => c.isWorking).length;
  // a run waiting on an approval is NEEDS YOU, not also finished
  const ended = (c: Classed) => !c.isWorking && !c.isNeedsYou;
  const cliFinished = cli.filter(ended).length;
  const subFinished = subagents.filter(ended).length;
  return {
    working: cliWorking + subWorking,
    cliWorking,
    subWorking,
    needsYou: cli.filter((c) => c.isNeedsYou).length,
    finished: cliFinished + subFinished,
    cliFinished,
    subFinished,
    cliReady: cli.filter((c) => ended(c) && c.isOpenCli).length,
    failed: [...cli, ...subagents].filter((c) => ended(c) && c.status === 'error').length,
  };
}
