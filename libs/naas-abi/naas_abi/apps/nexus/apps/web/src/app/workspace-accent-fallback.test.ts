import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

// Until the workspace is known its accent is unset (`shellBrandColors`, #2063): what reads it
// falls back to the platform's primary color, never to Nexus's own green.
const css = readFileSync(join(__dirname, 'globals.css'), 'utf8');

describe('the workspace accent before the workspace is known', () => {
  it("falls back to the platform's primary", () => {
    // Any fallback chain of the workspace's colors, however nested.
    expect(css).not.toMatch(/var\(--workspace-(accent|primary)[^;]*#22c55e/);
    expect(css).toContain('var(--workspace-accent, hsl(var(--primary)))');
  });
});
