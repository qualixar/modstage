import { callTool, webMode } from './api';
import type { MediaItem } from './types';

// The panel runs in two places. In a browser tab a file is an ordinary URL, so video seeks. Inside a host (Antigravity,
// Codex) the page may load nothing but data: URLs, so the bytes come through a tool call in pieces.
export const INLINE_LIMIT = 40 * 1024 * 1024;
const CHUNK = 540_000; // bytes per upload call: under the web server's 1 MB body once in base64
const cache = new Map<string, Promise<string>>();
const MAX_CACHED = 24;

export const canShow = (m: MediaItem): boolean => m.kind !== 'model' && (webMode || m.bytes <= INLINE_LIMIT);

function toBase64(bytes: Uint8Array): string {
  let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}

function fromBase64(text: string): Uint8Array {
  const raw = atob(text);
  const out = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i += 1) out[i] = raw.charCodeAt(i);
  return out;
}

async function load(runId: string, m: MediaItem): Promise<string> {
  const parts: Uint8Array[] = [];
  let offset: number | null = 0;
  while (offset !== null) {
    const piece: any = await callTool('app_media', { run_id: runId, media_id: m.id, offset });
    parts.push(fromBase64(piece.data));
    offset = piece.next ?? null;
  }
  const whole = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0;
  for (const p of parts) {
    whole.set(p, at);
    at += p.length;
  }
  return `data:${m.mime};base64,${toBase64(whole)}`;
}

/** A URL the page may show for this file. */
export function mediaUrl(runId: string, m: MediaItem): Promise<string> {
  if (webMode) return Promise.resolve(`/media/${encodeURIComponent(runId)}/${encodeURIComponent(m.id)}`);
  const key = `${runId}/${m.id}`;
  let hit = cache.get(key);
  if (!hit) {
    hit = load(runId, m);
    hit.catch(() => cache.delete(key));
    cache.set(key, hit);
    if (cache.size > MAX_CACHED) cache.delete(cache.keys().next().value as string);
  }
  return hit;
}

/** Hand a dropped, pasted or picked file to ModStage; resolves to its path on this machine. */
export async function upload(file: File, onProgress: (share: number) => void = () => {}): Promise<string> {
  let id = '';
  let path = '';
  for (let at = 0; at === 0 || at < file.size; at += CHUNK) {
    const bytes = new Uint8Array(await file.slice(at, at + CHUNK).arrayBuffer());
    const got: any = await callTool('app_upload', { name: file.name || 'pasted.png', data: toBase64(bytes), ...(id ? { upload_id: id } : {}) });
    id = got.upload_id;
    path = got.path;
    onProgress(file.size ? Math.min(1, (at + CHUNK) / file.size) : 1);
  }
  return path;
}
