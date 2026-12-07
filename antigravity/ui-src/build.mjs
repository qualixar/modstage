import { build } from 'esbuild';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const root = join(__dirname, '..');

const bundled = await build({
  entryPoints: [join(__dirname, 'index.tsx')],
  bundle: true,
  minify: true,
  format: 'iife',
  jsx: 'automatic',
  jsxImportSource: 'preact',
  write: false,
  platform: 'browser',
  target: ['es2022'],
});

const js = bundled.outputFiles[0].text;
const template = readFileSync(join(__dirname, 'template.html'), 'utf-8');
const html = template.replace('/*__MODSTAGE_BUNDLE__*/', () => js);

mkdirSync(root, { recursive: true });
writeFileSync(join(root, 'panel.html'), html, 'utf-8');
console.log(`Built ${join(root, 'panel.html')} (${(Buffer.byteLength(html) / 1024).toFixed(1)} KiB)`);
