import type { AgentInfo, MediaItem, RunSummary } from './types';

/** One file on the studio wall, with the run that made it. */
export type WallItem = { run: RunSummary; item: MediaItem };

const KIND: Record<string, string> = { image: 'pictures', video: 'video', '3d': '3D', audio: 'sound' };

export const studiosOf = (agents: AgentInfo[]): AgentInfo[] => agents.filter((a) => a.studio);
export const codersOf = (agents: AgentInfo[]): AgentInfo[] => agents.filter((a) => !a.studio);

/** "pictures, video and 3D" */
export function makesText(a: { makes?: string[] }): string {
  const words = (a.makes || []).map((m) => KIND[m] || m);
  return words.length > 1 ? `${words.slice(0, -1).join(', ')} and ${words[words.length - 1]}` : words[0] || '';
}

export const wants = (a: AgentInfo, kind: string): boolean => kind === 'any' || Boolean(a.makes?.includes(kind));

/** What a run has to show: the files it left in the working folder, or, when it left none there, all it made. Several makers
 *  first write to a folder of their own and then copy or convert the file to yours, which would show one picture twice. */
function kept(run: RunSummary): MediaItem[] {
  const all = run.media || [];
  const inFolder = all.filter((m) => m.path.startsWith(`${run.cwd.replace(/\/$/, '')}/`));
  return inFolder.length ? inFolder : all;
}

/** Every picture, clip and sound of these runs, newest first, each file once. */
export function wall(runs: RunSummary[], kind = 'any'): WallItem[] {
  const seen = new Set<string>();
  const out: WallItem[] = [];
  const asked = kind === '3d' ? 'model' : kind;
  for (const run of [...runs].sort((a, b) => (b.started_at ?? 0) - (a.started_at ?? 0))) {
    for (const item of [...kept(run)].reverse()) {
      if (seen.has(item.path) || (kind !== 'any' && item.kind !== asked)) continue;
      seen.add(item.path);
      out.push({ run, item });
    }
  }
  return out;
}

/** The same brief for each studio, with a file name of its own so no studio writes over another. */
export function briefFor(studio: AgentInfo, prompt: string, many: boolean): string {
  if (!many) return prompt;
  const tag = studio.id.replace(/-studio$/, '');
  return `${prompt}\n\nOther studios are making their own version of this at the same time. Begin your file name with "${tag}-".`;
}
