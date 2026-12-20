import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

// jsdom lays nothing out: the rule that keeps the unsaved-changes bar (and the batch bar, which
// shares it) out of the page's flow is pinned here, read from the stylesheet (#2067). Workspace ›
// Files, the General pages and the instance forms show it; appearing, it used to push the rows
// down, so the next click landed on the row below.
const css = readFileSync(join(__dirname, 'general.css'), 'utf8');

function rule(selector: string): string {
  const start = css.indexOf(`\n${selector} {`);
  expect(start, `${selector} is styled`).toBeGreaterThanOrEqual(0);
  return css.slice(start, css.indexOf('}', start));
}

describe('the unsaved-changes bar', () => {
  it('floats over the page, at the bottom of the window, instead of pushing the content', () => {
    const bar = rule('.org-settings-general-draft');
    expect(bar).toMatch(/\n\s*position: fixed;/);
    expect(bar).toMatch(/\n\s*bottom: /);
    // Over the content: an opaque background, above the page.
    expect(bar).toMatch(/\n\s*background-color: var\(--card-hex\);/);
    expect(bar).toMatch(/\n\s*z-index: /);
  });

  it('lifts the batch bar above the unsaved one when both show (Settings › Features)', () => {
    const lifted = rule(
      'body:has(.org-settings-general-draft:not([data-bulk-bar])) .org-settings-general-draft[data-bulk-bar]',
    );
    expect(lifted).toMatch(/\n\s*bottom: calc\(/);
  });

  it('lets the end of a settings page scroll clear of a floating bar', () => {
    const layout = readFileSync(join(__dirname, '..', 'org-settings-layout.css'), 'utf8');
    const start = layout.indexOf('\n.org-settings-layout-main:has(.org-settings-general-draft) {');
    expect(start).toBeGreaterThanOrEqual(0);
    expect(layout.slice(start, layout.indexOf('}', start))).toMatch(/padding-bottom: /);
  });
});
