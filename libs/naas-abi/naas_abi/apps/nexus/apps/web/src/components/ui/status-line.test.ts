// @vitest-environment jsdom
/**
 * A status line holds its line from the first render (#2067): a message ("Read all graphs: on.")
 * comes and goes inside it, so nothing below moves under the pointer.
 */
import { afterEach, describe, expect, it } from 'vitest';
import { createElement } from 'react';
import { mount, type Mounted } from '@/lib/testing/mount';
import { StatusLine } from './status-line';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

describe('StatusLine', () => {
  it('is there, one line tall, before it says anything', async () => {
    mounted = await mount(() => createElement(StatusLine, { marker: 'resource-notice' }), {});
    const line = mounted.host.querySelector('[data-status-line]');
    expect(line).not.toBeNull();
    expect(line?.getAttribute('role')).toBe('status');
    expect(line?.className).toContain('min-h-4');
    // Inside the space between its neighbours: the empty line adds none.
    expect(line?.className).toContain('!-mb-5 !mt-1');
    // The page's own marker names a message, not the empty line.
    expect(mounted.host.querySelector('[data-resource-notice]')).toBeNull();
  });

  it('says its message in the same line, under its marker', async () => {
    mounted = await mount(() => createElement(StatusLine, { marker: 'resource-notice' }, 'Read all graphs: on.'), {});
    expect(mounted.host.querySelector('[data-resource-notice]')?.textContent).toBe('Read all graphs: on.');
    expect(mounted.host.querySelectorAll('[data-status-line]')).toHaveLength(1);
  });
});
