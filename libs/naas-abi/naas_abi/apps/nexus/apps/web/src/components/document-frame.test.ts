// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { act, createElement } from 'react';
import { mount, type Mounted } from '@/lib/testing/mount';
import { PREVIEW_DOCUMENT, PREVIEW_FRAME_PATH, PREVIEW_FRAME_READY } from '@/lib/preview-frame';
import { DocumentFrame } from './document-frame';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

function Frame(props: { html: string }) {
  return createElement(DocumentFrame, { html: props.html, title: 'Preview', sandbox: 'allow-scripts' });
}

describe('DocumentFrame (#904, review round 1)', () => {
  it('loads the preview frame, never a srcdoc, and gives it no nonce', async () => {
    mounted = await mount(Frame, { html: '<script>deck()</script>' });
    const frame = mounted.host.querySelector('iframe')!;
    expect(frame.getAttribute('src')).toBe(PREVIEW_FRAME_PATH);
    expect(frame.hasAttribute('srcdoc')).toBe(false);
    expect(frame.getAttribute('sandbox')).toBe('allow-scripts');
    expect(mounted.host.innerHTML).not.toMatch(/nonce/i);
  });

  it('sends the document to its own frame once it is ready, and to no other', async () => {
    mounted = await mount(Frame, { html: '<p>deck</p>' });
    const frame = mounted.host.querySelector('iframe')!;
    const sent: unknown[] = [];
    const win = frame.contentWindow!;
    win.postMessage = ((data: unknown) => sent.push(data)) as typeof win.postMessage;
    await act(async () => {
      window.dispatchEvent(new MessageEvent('message', { data: { type: PREVIEW_FRAME_READY }, source: window }));
    });
    expect(sent).toEqual([]);
    await act(async () => {
      window.dispatchEvent(new MessageEvent('message', { data: { type: PREVIEW_FRAME_READY }, source: win }));
    });
    expect(sent).toEqual([{ type: PREVIEW_DOCUMENT, html: '<p>deck</p>' }]);
  });
});
