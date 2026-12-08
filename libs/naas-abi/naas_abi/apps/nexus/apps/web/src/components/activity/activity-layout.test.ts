import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

// jsdom lays nothing out: the rules that let Activity (and Requests, which shares its root)
// scroll under the System frame's flush body (`overflow: hidden`, not a flex box) are pinned
// here, read from the stylesheet.
const css = readFileSync(join(__dirname, 'activity.css'), 'utf8');

function rule(selector: string): string {
  const start = css.indexOf(`\n${selector} {`);
  expect(start, `${selector} is styled`).toBeGreaterThanOrEqual(0);
  return css.slice(start, css.indexOf('}', start));
}

describe('Activity layout', () => {
  it('takes the full height of the frame, so that its main column scrolls', () => {
    expect(rule('.activity-root')).toMatch(/\n\s*height: 100%;/);
    expect(rule('.activity-main')).toMatch(/\n\s*overflow: auto;/);
  });

  it('never squeezes a tab to fit: the main column scrolls it', () => {
    expect(rule('.activity-main > *')).toMatch(/flex-shrink: 0;/);
    for (const tab of ['.activity-events', '.activity-events-db', '.activity-graph-db', '.activity-requests-db']) {
      expect(rule(tab), tab).not.toMatch(/min-height: 0;/);
      expect(rule(tab), tab).toMatch(/flex: none;/);
    }
  });
});
