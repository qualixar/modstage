import { App } from '@modelcontextprotocol/ext-apps';

declare global {
  interface Window {
    __MODSTAGE_WEB__?: { mode?: string };
  }
}

export const webMode = Boolean(window.__MODSTAGE_WEB__);
// in a browser tab nothing resizes the page to its content, so the viewport-sized floors in template.html apply there
if (webMode) document.documentElement.classList.add('web');

let mcpApp: App | null = null;

export function setMcpApp(instance: App | null) {
  mcpApp = instance;
}

export async function callTool(name: string, args: Record<string, unknown> = {}): Promise<any> {
  if (webMode) {
    const res = await fetch(`/api/${encodeURIComponent(name)}`, {
      method: 'POST',
      credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(args),
    });
    const data = await res.json();
    if (!res.ok || data.error) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }
  if (!mcpApp) throw new Error('MCP App not connected');
  const nonce = document.querySelector('meta[name="ms-nonce"]')?.getAttribute('content') || '';
  const payload = name.startsWith('app_') && nonce ? { ...args, _nonce: nonce } : args;
  const out = await mcpApp.callServerTool({ name, arguments: payload });
  if (out?.isError) {
    const scErr = out?.structuredContent && typeof out.structuredContent === 'object' ? (out.structuredContent as any).error : '';
    throw new Error(String(scErr || (out.content?.[0] as any)?.text || 'tool error'));
  }
  return out?.structuredContent ?? JSON.parse(((out?.content?.[0] as any)?.text) || '{}');
}
