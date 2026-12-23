// @vitest-environment node
import { JSDOM } from 'jsdom';
import { describe, expect, it } from 'vitest';
import {
  SLIDES_SLOT_BRIDGE_SCRIPT,
  violationText,
  type SlotEditState,
} from './slides-slot-bridge';

const SLIDES = `
<section class="slide" data-slide-id="s1" data-layout="cover" data-role="cover">
  <div class="slot" data-slot="title" data-kind="title" data-fit><h1 class="el-display" data-fill>Q3 <strong>review</strong></h1></div>
  <div class="slot" data-slot="subtitle" data-kind="subtitle" data-fit data-empty><p class="el-lead" data-fill></p></div>
  <footer data-chrome="footer"><span data-fill>Confidential</span></footer>
</section>
<section class="slide" data-slide-id="s2" data-layout="one-column" data-role="content">
  <div class="slot" data-slot="body" data-kind="text" data-fit><div class="el-text" data-fill><p>One <em>line</em></p><ul><li>first</li><li>second</li></ul></div></div>
  <div class="slot" data-slot="points" data-kind="bullets" data-fit><ul><li data-fill>a</li><li data-fill>b</li></ul></div>
</section>
<section class="slide" data-slide-id="s3" data-layout="workflow" data-role="content">
  <div class="slot" data-slot="steps" data-kind="items" data-preset="row-3">
    <div data-item="1"><div data-field="label" data-fit><p data-fill>Plan</p></div><div data-field="text" data-fit data-empty><p data-fill></p></div></div>
  </div>
</section>
<section class="slide" data-slide-id="s4" data-layout="agenda" data-role="agenda">
  <div class="slot" data-slot="items" data-kind="bullets" data-fit><ol><li><span data-fill>Results</span></li></ol></div>
</section>`;

const STATE: SlotEditState = {
  enabled: true,
  labels: { title: 'Add a title', subtitle: 'Add a subtitle', field: 'Add text' },
  slides: {
    s1: { slots: { title: { kind: 'title', capacity: 41, editable: true }, subtitle: { kind: 'subtitle', capacity: 80, editable: true } } },
    s2: { slots: { body: { kind: 'text', capacity: 480, editable: true }, points: { kind: 'bullets', capacity: 50, editable: true } } },
    s3: { slots: { steps: { kind: 'items', editable: true, fields: { label: 26, text: 87 } } } },
    s4: { slots: { items: { kind: 'bullets', editable: false } } },
  },
};

function frame() {
  const dom = new JSDOM(`<!doctype html><html><body><main class="deck">${SLIDES}</main>${SLIDES_SLOT_BRIDGE_SCRIPT}</body></html>`, {
    runScripts: 'dangerously',
    pretendToBeVisual: true,
  });
  const { window } = dom;
  const sent: Array<Record<string, unknown>> = [];
  window.parent.postMessage = ((message: Record<string, unknown>) => sent.push(message)) as typeof window.postMessage;
  const send = (data: Record<string, unknown>) =>
    window.dispatchEvent(new window.MessageEvent('message', { data: { source: 'nexus-slides-preview', ...data } }));
  return { window, document: window.document, sent, send };
}

function edit(win: JSDOM['window'], fill: Element, html: string) {
  (fill as HTMLElement).focus();
  fill.dispatchEvent(new win.FocusEvent('focusin', { bubbles: true }));
  fill.innerHTML = html;
  fill.dispatchEvent(new win.Event('input', { bubbles: true }));
  fill.dispatchEvent(new win.FocusEvent('focusout', { bubbles: true }));
}

describe('the slot bridge', () => {
  it('makes only the slots, items and fields editable: not the chrome, nor the agenda', () => {
    const { document, send } = frame();
    send({ type: 'set-slot-edit', ...STATE });
    const editable = [...document.querySelectorAll('[contenteditable="true"]')].map((el) => el.textContent);
    expect(editable).toEqual(['Q3 review', '', 'One linefirstsecond', 'a', 'b', 'Plan', '']);
    expect(document.querySelector('[data-chrome] [data-fill]')?.hasAttribute('contenteditable')).toBe(false);
    expect(document.querySelector('[data-slide-id="s4"] [data-fill]')?.hasAttribute('contenteditable')).toBe(false);
    expect(document.querySelector('[data-slot="subtitle"] [data-fill]')?.getAttribute('data-nexus-placeholder')).toBe(
      'Add a subtitle',
    );
  });

  it('posts what was typed as Markdown of the subset, never HTML', () => {
    const { window, document, sent, send } = frame();
    send({ type: 'set-slot-edit', ...STATE });
    const title = document.querySelector('[data-slot="title"] [data-fill]')!;
    edit(window, title, 'Q3 <b>review</b> *final* <span style="color:red">2026</span>');
    const commit = sent.find((m) => m.type === 'slot-commit') as { target: Record<string, unknown>; value: unknown };
    expect(commit.target).toMatchObject({ slide: 's1', slot: 'title', kind: 'title', item: null, field: null });
    expect(commit.value).toBe('Q3 **review** \\*final\\* 2026');

    sent.length = 0;
    const body = document.querySelector('[data-slot="body"] [data-fill]')!;
    edit(window, body, '<p>Intro with a <a href="https://example.org">link</a></p><div>1. not a list</div><ul><li>one</li><li><i>two</i></li></ul>');
    expect(sent.find((m) => m.type === 'slot-commit')?.value).toBe(
      'Intro with a [link](https://example.org)\n\n1\\. not a list\n\n- one\n- *two*',
    );

    sent.length = 0;
    const step = document.querySelector('[data-item="1"] [data-field="text"] [data-fill]')!;
    edit(window, step, 'A short note');
    expect(sent.find((m) => m.type === 'slot-commit')).toMatchObject({
      target: { slide: 's3', slot: 'steps', kind: 'items', item: '1', field: 'text' },
      value: 'A short note',
    });

    sent.length = 0;
    const bullet = document.querySelectorAll('[data-slot="points"] [data-fill]')[1];
    edit(window, bullet, 'b changed');
    expect(sent.find((m) => m.type === 'slot-commit')).toMatchObject({
      target: { slot: 'points', kind: 'bullets', index: 1 },
      value: ['a', 'b changed'],
    });
  });

  it('shows a discreet counter against the capacity while typing, in the box over it', () => {
    const { window, document, send } = frame();
    send({ type: 'set-slot-edit', ...STATE });
    const title = document.querySelector('[data-slot="title"] [data-fill]')! as HTMLElement;
    title.focus();
    title.dispatchEvent(new window.FocusEvent('focusin', { bubbles: true }));
    const counter = () => document.querySelector('.nexus-slot-counter');
    expect(counter()?.textContent).toBe('9 / 41');
    title.innerHTML = '**' + 'x'.repeat(50);
    title.dispatchEvent(new window.Event('input', { bubbles: true }));
    // Over its capacity, the box keeps to its bounds: its count in its corner, its end faded,
    // and nothing drawn below it.
    const box = document.querySelector('[data-slot="title"]')!;
    expect(box.hasAttribute('data-nexus-over')).toBe(true);
    expect(box.getAttribute('data-nexus-count')).toBe('52 / 41');
    expect(box.hasAttribute('data-nexus-below')).toBe(true);
    expect(counter()).toBeNull();
    title.dispatchEvent(new window.FocusEvent('focusout', { bubbles: true }));
    expect(box.getAttribute('data-nexus-count')).toBe('52 / 41');
    title.focus();
    title.dispatchEvent(new window.FocusEvent('focusin', { bubbles: true }));
    title.innerHTML = 'Fits';
    title.dispatchEvent(new window.Event('input', { bubbles: true }));
    expect(box.hasAttribute('data-nexus-over')).toBe(false);
    expect(box.hasAttribute('data-nexus-count')).toBe(false);
    expect(counter()?.textContent).toBe('4 / 41');
    title.dispatchEvent(new window.FocusEvent('focusout', { bubbles: true }));
    expect(counter()).toBeNull();
  });

  it('draws no note over the slide for a box over its capacity: its count says it', () => {
    const { window, document, send } = frame();
    send({ type: 'set-slot-edit', ...STATE });
    const title = document.querySelector('[data-slot="title"] [data-fill]')! as HTMLElement;
    edit(window, title, 'x'.repeat(52));
    send({
      type: 'set-report',
      violations: [{ slide: 's1', slot: 'title', item: null, message: 'slide s1, slot title: 52 characters, capacity 41' }],
    });
    const box = document.querySelector('[data-slot="title"]')!;
    expect(box.hasAttribute('data-nexus-violation')).toBe(true);
    expect(document.querySelector('.nexus-violation-note')).toBeNull();
    expect(box.getAttribute('title')).toBe('slide s1, slot title: 52 characters, capacity 41');
    edit(window, title, 'Fits');
    send({ type: 'set-report', violations: [] });
    expect(box.hasAttribute('title')).toBe(false);
  });

  it('places the report at the box of each violation, else on the slide', () => {
    const { document, send } = frame();
    send({ type: 'set-slot-edit', ...STATE });
    send({
      type: 'set-report',
      violations: [
        { slide: 's2', slot: 'body', item: null, message: 'slide s2, slot body: 612 characters, capacity 480' },
        { slide: 's3', slot: 'steps', item: 1, message: 'slide s3, slot steps, item 1: label is required' },
        { slide: 's1', slot: null, item: null, message: 'slide s1: titles must be unique' },
      ],
    });
    expect(document.querySelector('[data-slot="body"]')?.hasAttribute('data-nexus-violation')).toBe(true);
    expect(document.querySelector('[data-item="1"]')?.hasAttribute('data-nexus-violation')).toBe(true);
    expect(document.querySelector('[data-slide-id="s1"]')?.hasAttribute('data-nexus-violation')).toBe(true);
    const notes = [...document.querySelectorAll('.nexus-violation-note')].map((n) => n.textContent).sort();
    expect(notes).toEqual([
      'slide s1: titles must be unique',
      'slide s2, slot body: 612 characters, capacity 480',
      'slide s3, slot steps, item 1: label is required',
    ]);
    send({ type: 'set-report', violations: [] });
    expect(document.querySelectorAll('.nexus-violation-note')).toHaveLength(0);
    expect(document.querySelectorAll('[data-nexus-violation]')).toHaveLength(0);
  });

  it('reads the words of a violation without the head the box already says', () => {
    expect(violationText('slide s4, slot body: 612 characters, capacity 480')).toBe('612 characters, capacity 480');
    expect(violationText('slide s3, slot steps, item 2: label is required')).toBe('label is required');
    expect(violationText('slide s1: exactly one cover')).toBe('exactly one cover');
  });
});
