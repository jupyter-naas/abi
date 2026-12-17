import { readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it, vi } from 'vitest';

import { GET } from '@/app/preview-frame/route';
import { isPagePath } from './security-headers';
import {
  PREVIEW_DOCUMENT,
  PREVIEW_FRAME_LOADER,
  PREVIEW_FRAME_PATH,
  PREVIEW_FRAME_READY,
} from './preview-frame';

/** `directive -> sources` of a policy. */
function directives(policy: string): Record<string, string[]> {
  const out: Record<string, string[]> = {};
  for (const part of policy.split(';')) {
    const [name, ...sources] = part.trim().split(/\s+/);
    if (name) out[name] = sources;
  }
  return out;
}

describe('the preview frame (#904, G4/G3, review round 1)', () => {
  it('is its own page, outside the page policy', () => {
    expect(isPagePath(PREVIEW_FRAME_PATH)).toBe(false);
  });

  it('runs what it shows in an opaque origin, under a policy of its own, with no page nonce', async () => {
    const response = GET();
    const csp = directives(response.headers.get('content-security-policy') ?? '');
    expect(csp.sandbox).toContain('allow-scripts');
    expect(csp.sandbox).not.toContain('allow-same-origin');
    expect(csp.sandbox).not.toContain('allow-top-navigation');
    expect(csp['frame-ancestors']).toEqual(["'self'"]);
    // A deck or an HTML file may link its CDN styles, fonts and scripts, and load more.
    expect(csp['default-src']).toEqual(expect.arrayContaining(['*', 'data:', 'blob:', "'unsafe-inline'"]));
    const body = await response.text();
    expect(body).not.toMatch(/nonce/i);
    expect(body).toContain(PREVIEW_FRAME_LOADER);
    expect(response.headers.get('content-type')).toContain('text/html');
    expect(response.headers.get('x-content-type-options')).toBe('nosniff');
  });
});

/** Run the loader against a fake frame; return what it did. */
function runLoader(opts: { framed: boolean }) {
  const listeners: ((event: { source: unknown; data: unknown }) => void)[] = [];
  const posted: unknown[] = [];
  const written: string[] = [];
  const parent = { postMessage: (data: unknown) => posted.push(data) };
  const win: Record<string, unknown> = {
    addEventListener: (type: string, fn: (event: { source: unknown; data: unknown }) => void) => {
      if (type === 'message') listeners.push(fn);
    },
    removeEventListener: vi.fn(),
  };
  win.parent = opts.framed ? parent : win;
  const doc = { open: vi.fn(), write: (html: string) => written.push(html), close: vi.fn() };
  new Function('window', 'document', PREVIEW_FRAME_LOADER)(win, doc);
  const send = (source: unknown, data: unknown) => listeners.forEach((fn) => fn({ source, data }));
  return { posted, written, parent, send, doc };
}

describe('the preview frame loader', () => {
  it('says it is ready, then writes the one document its parent sends', () => {
    const run = runLoader({ framed: true });
    expect(run.posted).toEqual([{ type: PREVIEW_FRAME_READY }]);
    run.send({ other: 'window' }, { type: PREVIEW_DOCUMENT, html: '<p>from elsewhere</p>' });
    run.send(run.parent, { type: 'other', html: '<p>x</p>' });
    expect(run.written).toEqual([]);
    run.send(run.parent, { type: PREVIEW_DOCUMENT, html: '<script>deck()</script>' });
    expect(run.written).toEqual(['<script>deck()</script>']);
    expect(run.doc.close).toHaveBeenCalled();
    run.send(run.parent, { type: PREVIEW_DOCUMENT, html: '<p>second</p>' });
    expect(run.written).toHaveLength(1);
  });

  it('does nothing when opened on its own', () => {
    const run = runLoader({ framed: false });
    expect(run.posted).toEqual([]);
  });
});

/** Every .tsx file under src. */
function sources(dir: string): string[] {
  const out: string[] = [];
  for (const name of readdirSync(dir)) {
    const full = path.join(dir, name);
    if (statSync(full).isDirectory()) out.push(...sources(full));
    else if (name.endsWith('.tsx') && !name.includes('.test.')) out.push(full);
  }
  return out;
}

describe('no srcdoc frame runs script on the web origin', () => {
  it('keeps srcDoc to frames that run nothing (sandbox="")', () => {
    const src = path.resolve(path.dirname(new URL(import.meta.url).pathname), '..');
    const offenders: string[] = [];
    for (const file of sources(src)) {
      const text = readFileSync(file, 'utf8');
      for (const match of text.matchAll(/<iframe\b[\s\S]*?\/>/g)) {
        if (/srcDoc=/.test(match[0]) && !/sandbox=""/.test(match[0])) offenders.push(path.relative(src, file));
      }
    }
    // A srcdoc frame inherits the page's policy: one that runs script would need the
    // page nonce. Script-running previews use DocumentFrame (/preview-frame) instead.
    expect(offenders).toEqual([]);
  });
});
