import type { JSX } from 'preact';
import { useEffect, useRef, useState } from 'preact/hooks';
import { canShow, mediaUrl, upload } from '../media';
import type { MediaItem } from '../types';

const size = (n: number) => (n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);

/** One picture, clip or sound a run made, with its path to copy. */
export function MediaView({ runId, item }: { runId: string; item: MediaItem }): JSX.Element {
  const [url, setUrl] = useState<string>('');
  const [problem, setProblem] = useState<string>('');
  const [big, setBig] = useState<boolean>(false);
  const [copied, setCopied] = useState<boolean>(false);
  const show = canShow(item);

  useEffect(() => {
    let alive = true;
    setUrl('');
    setProblem('');
    if (show) {
      mediaUrl(runId, item).then(
        (u) => alive && setUrl(u),
        (e) => alive && setProblem(String(e?.message || e)),
      );
    }
    return () => {
      alive = false;
    };
  }, [runId, item.id, show]);

  const failed = () => setProblem('This file cannot be shown here.');
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(item.path);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      setProblem('Copying is blocked here: select the path below.');
    }
  };

  return (
    <figure class={`media ${big ? 'big' : ''}`} data-media={item.id}>
      {url && !problem && item.kind === 'image' && (
        <button type="button" class="media-pic" aria-label={`${big ? 'Shrink' : 'Enlarge'} ${item.name}`} onClick={() => setBig((v) => !v)}>
          <img src={url} alt={item.name} onError={failed} />
        </button>
      )}
      {url && !problem && item.kind === 'video' && <video src={url} controls playsInline preload="metadata" onError={failed} />}
      {url && !problem && item.kind === 'audio' && <audio src={url} controls preload="metadata" onError={failed} />}
      {show && !url && !problem && <div class="media-wait">Loading {item.name}…</div>}
      {(problem || !show) && <div class="media-wait">{problem || `${item.kind === 'model' ? '3D file' : 'Large file'}: open it from its path.`}</div>}
      <figcaption>
        <span title={item.path}>{item.name} · {size(item.bytes)}</span>
        <button type="button" class="btn sm" onClick={() => void copy()}>{copied ? '✓ Copied' : 'Copy path'}</button>
      </figcaption>
      {problem && <code class="media-path">{item.path}</code>}
    </figure>
  );
}

export type Attached = { name: string; path: string };

/** Files to hand over with a message: picked with the button, or taken from a paste or drop on the box beside it. */
export function useAttachments() {
  const [files, setFiles] = useState<Attached[]>([]);
  const [busy, setBusy] = useState<string>('');
  const [problem, setProblem] = useState<string>('');

  const add = async (list: FileList | File[] | null | undefined) => {
    setProblem('');
    for (const f of Array.from(list || [])) {
      try {
        setBusy(`${f.name || 'picture'} 0%`);
        const path = await upload(f, (p) => setBusy(`${f.name || 'picture'} ${Math.round(p * 100)}%`));
        setFiles((prev) => [...prev, { name: f.name || 'picture', path }]);
      } catch (e: any) {
        setProblem(String(e?.message || e));
      }
    }
    setBusy('');
  };

  return {
    files,
    busy,
    problem,
    add,
    remove: (path: string) => setFiles((prev) => prev.filter((f) => f.path !== path)),
    clear: () => {
      setFiles([]);
      setProblem('');
    },
    on: {
      onPaste: (e: ClipboardEvent) => {
        if (e.clipboardData?.files.length) {
          e.preventDefault();
          void add(e.clipboardData.files);
        }
      },
      onDragOver: (e: DragEvent) => e.preventDefault(),
      onDrop: (e: DragEvent) => {
        e.preventDefault();
        void add(e.dataTransfer?.files);
      },
    },
  };
}

export function AttachRow({ a }: { a: ReturnType<typeof useAttachments> }): JSX.Element {
  const pick = useRef<HTMLInputElement>(null);
  return (
    <div class="row attach-row">
      <button type="button" class="btn sm" disabled={Boolean(a.busy)} onClick={() => pick.current?.click()}>
        {a.busy ? `Adding ${a.busy}` : '+ Files'}
      </button>
      <input
        ref={pick}
        type="file"
        multiple
        hidden
        onChange={(e) => {
          const el = e.target as HTMLInputElement;
          void a.add(el.files).then(() => {
            el.value = '';
          });
        }}
      />
      {a.files.map((f) => (
        <span key={f.path} class="pill neutral" title={f.path}>
          {f.name}
          <button type="button" class="pill-x" aria-label={`Remove ${f.name}`} onClick={() => a.remove(f.path)}>×</button>
        </span>
      ))}
      {!a.files.length && !a.busy && <span class="muted">or paste / drop pictures, video, sound, PDFs</span>}
      {a.problem && <span class="ev error">{a.problem}</span>}
    </div>
  );
}
