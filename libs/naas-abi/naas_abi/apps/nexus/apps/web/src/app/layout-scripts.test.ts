import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

/**
 * The CSP allows an inline script only with the page's nonce (#912,
 * lib/security-headers.ts). A script of the root layout without it is blocked on
 * every page: main's brand-colour boot script was (#904 QA). Each one carries
 * `nonce={nonce}` and `suppressHydrationWarning` (the browser hides the nonce from
 * the DOM once the script ran).
 */
const layout = readFileSync(join(dirname(fileURLToPath(import.meta.url)), 'layout.tsx'), 'utf8');
const scripts = [...layout.matchAll(/<script\b[\s\S]*?\/>/g)].map((m) => m[0]);

describe('the root layout scripts', () => {
  it('are found', () => {
    expect(scripts.length).toBeGreaterThanOrEqual(4);
    expect(scripts.some((s) => s.includes('nexus-brand-colors-boot'))).toBe(true);
  });

  it.each(scripts.map((s) => [s.match(/id="([^"]+)"|src="([^"]+)"/)?.slice(1).find(Boolean) ?? s, s]))(
    '%s carries the page nonce',
    (_name, script) => {
      expect(script).toContain('nonce={nonce}');
      expect(script).toContain('suppressHydrationWarning');
    },
  );
});
