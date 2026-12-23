import type { Page } from '@playwright/test';

/**
 * What the responsive spec measures in a page (#2103), the checks the mobile audit of #2114 ran
 * by hand. `auditPage` runs in the browser (`page.evaluate`): it must stay self-contained, with
 * no import and no closure.
 */

export interface AuditLimits {
  /** A field under this size makes iOS zoom the page on focus. */
  minFieldPx: number;
  /** A kit control's hit area on a touch screen (`touch-target`). */
  minTargetPx: number;
  /** How far a control may pass the end edge of its header or toolbar (its right, its left right to left). */
  clipSlackPx: number;
  /** A title row's text, squeezed by its actions under this width, wraps word by word (#2098). */
  minTitleTextPx: number;
}

export const LIMITS: AuditLimits = { minFieldPx: 16, minTargetPx: 40, clipSlackPx: 4, minTitleTextPx: 160 };

export interface Audit {
  /** `(pointer: coarse)`: the field and target checks run only there. */
  coarse: boolean;
  smallFields: string[];
  smallTargets: string[];
  clipped: string[];
  squeezed: string[];
  /** How many fields, kit controls and bars were measured: a check that finds none proves nothing. */
  measured: { fields: number; targets: number; bars: number };
}

export function auditPage(limits: AuditLimits): Audit {
  const width = window.innerWidth;
  const height = window.innerHeight;
  const coarse = window.matchMedia('(pointer: coarse)').matches;

  const name = (element: Element): string => {
    const label =
      element.getAttribute('aria-label') ||
      element.getAttribute('placeholder') ||
      element.getAttribute('name') ||
      (element.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 40);
    return `${element.tagName.toLowerCase()}${label ? ` "${label}"` : ''}`;
  };
  const shown = (element: Element): boolean => {
    if (element.closest('[aria-hidden="true"], [inert], nextjs-portal')) return false;
    if (!element.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) return false;
    const box = element.getBoundingClientRect();
    return box.width > 0 && box.height > 0;
  };
  const onScreen = (box: DOMRect): boolean => box.bottom > 0 && box.top < height && box.right > 0 && box.left < width;

  // Fields: 16 px on a touch screen (the `pointer: coarse` rule of app/globals.css). Rich-text
  // editors (contenteditable) keep their sizes there, by design.
  const FIELDS =
    'input:not([type=checkbox], [type=radio], [type=range], [type=color], [type=file], [type=button], ' +
    '[type=submit], [type=reset], [type=image], [type=hidden]), textarea, select';
  const fields = [...document.querySelectorAll(FIELDS)].filter(
    (field) => shown(field) && onScreen(field.getBoundingClientRect()),
  );
  const smallFields = coarse
    ? fields
        .map((field) => ({ field, size: parseFloat(getComputedStyle(field).fontSize) }))
        .filter(({ size }) => size < limits.minFieldPx)
        .map(({ field, size }) => `${name(field)}: ${size}px`)
    : [];

  // Kit controls carry `touch-target`: on a touch screen its ::after is a hit area of at least
  // 40 px around a control that keeps its look.
  const targets = [...document.querySelectorAll('.touch-target')].filter(
    (control) => shown(control) && onScreen(control.getBoundingClientRect()),
  );
  const smallTargets = coarse
    ? targets
        .map((control) => {
          const box = control.getBoundingClientRect();
          const area = getComputedStyle(control, '::after');
          const drawn = area.content !== 'none' && area.position === 'absolute';
          return {
            control,
            w: Math.max(box.width, drawn ? parseFloat(area.width) || 0 : 0),
            h: Math.max(box.height, drawn ? parseFloat(area.height) || 0 : 0),
          };
        })
        .filter(({ w, h }) => Math.min(w, h) < limits.minTargetPx - 0.5)
        .map(({ control, w, h }) => `${name(control)}: ${Math.round(w)}×${Math.round(h)}px`)
    : [];

  // Headers and toolbars wrap or fold, never clip (#2098). A bar is a `header`, a toolbar, a tab
  // list, or a heading's title row: the nearest ancestor of an h1/h2 that also holds a control.
  const CONTROLS =
    'button, a[href], input, select, textarea, [role=button], [role=tab], [role=menuitem], [role=combobox], [role=switch]';
  const bars = new Set<Element>(document.querySelectorAll('header, [role=toolbar], [role=tablist]'));
  // A title row's text side (the row's child that holds the heading) beside its controls.
  const titleTexts = new Map<Element, Element>();
  for (const heading of document.querySelectorAll('h1, h2')) {
    if (!shown(heading)) continue;
    let row = heading.parentElement;
    for (let depth = 0; row && row !== document.body && depth < 5; depth += 1, row = row.parentElement) {
      // A whole pane is not a title row, nor is anything around it.
      if (row.getBoundingClientRect().height > 240) break;
      const holdsControl = [...row.querySelectorAll(CONTROLS)].some(
        (control) => !heading.contains(control) && shown(control),
      );
      if (holdsControl) {
        bars.add(row);
        let text: Element = heading;
        while (text.parentElement && text.parentElement !== row) text = text.parentElement;
        titleTexts.set(heading, text);
        break;
      }
    }
  }
  const clipped = new Set<string>();
  let measuredBars = 0;
  for (const bar of bars) {
    if (!shown(bar)) continue;
    const barBox = bar.getBoundingClientRect();
    if (!onScreen(barBox)) continue;
    measuredBars += 1;
    for (const control of bar.querySelectorAll(CONTROLS)) {
      if (!shown(control)) continue;
      const box = control.getBoundingClientRect();
      if (box.bottom <= 0 || box.top >= height) continue;
      // The edge it must stay inside: the screen, the bar, and every ancestor that clips it. A
      // strip that scrolls sideways inside the bar (tabs) is meant to overflow.
      // Measured from the start of the line, so a mirrored page is held to the same rule (#2241).
      const rtl = getComputedStyle(bar).direction === 'rtl';
      const endOf = (left: number, right: number): number => (rtl ? width - left : right);
      let edge = Math.min(width, endOf(barBox.left, barBox.right));
      let scrollable = false;
      for (let parent = control.parentElement; parent && parent !== document.documentElement; parent = parent.parentElement) {
        const overflow = getComputedStyle(parent).overflowX;
        if (overflow === 'visible') continue;
        if (bar.contains(parent) && /^(auto|scroll)$/.test(overflow)) {
          scrollable = true;
          break;
        }
        const parentBox = parent.getBoundingClientRect();
        const parentLeft = parentBox.left + parent.clientLeft;
        edge = Math.min(edge, endOf(parentLeft, parentLeft + parent.clientWidth));
      }
      const past = endOf(box.left, box.right) - edge;
      if (!scrollable && past > limits.clipSlackPx) clipped.add(`${name(control)}: ${Math.round(past)}px past the edge`);
    }
  }

  // A squeezed title row (#2098): its actions leave the text a narrow column, where the title is
  // cut or a line wraps to three or more. A short title that needs no more room is not squeezed.
  const lines = (element: Element): number => {
    const lineHeight = parseFloat(getComputedStyle(element).lineHeight) || 20;
    return Math.round(element.getBoundingClientRect().height / lineHeight);
  };
  const squeezed: string[] = [];
  for (const [heading, text] of titleTexts) {
    const box = text.getBoundingClientRect();
    if (!shown(text) || !onScreen(box) || box.width >= limits.minTitleTextPx) continue;
    const cut = heading.scrollWidth - heading.clientWidth > 1;
    const wraps = [heading, ...text.querySelectorAll('p')].some((line) => shown(line) && lines(line) >= 3);
    if (cut || wraps) squeezed.push(`${name(heading)}: its text ${Math.round(box.width)}px wide`);
  }

  return {
    coarse,
    smallFields,
    smallTargets,
    clipped: [...clipped],
    squeezed,
    measured: { fields: fields.length, targets: targets.length, bars: measuredBars },
  };
}

/**
 * Collects a page's console errors and uncaught exceptions; call the result at the end.
 *
 * One kind is allowed. The stack's socket.io accepts only its own web origin (the port
 * `abi dev up` serves the web app on), so a web app served on another port (a worktree's
 * `next dev -p <port>` against a shared API) has its WebSocket handshake refused with a 403:
 * the page works, without live updates. The browser and the app log it ("WebSocket connection
 * to '…/socket.io/…' failed", "WebSocket connection error"); both are dropped only when the page
 * saw that 403. Nothing else is allowed.
 */
export function watchConsole(page: Page): () => string[] {
  const errors: string[] = [];
  let refused = false;
  page.on('websocket', (socket) => {
    socket.on('socketerror', (error) => {
      if (/\/socket\.io\//.test(socket.url()) && /\b403\b/.test(error)) refused = true;
    });
  });
  page.on('console', (message) => {
    if (message.type() !== 'error') return;
    const where = message.location().url;
    errors.push(`${message.text()}${where && !message.text().includes(where) ? ` (${where})` : ''}`);
  });
  page.on('pageerror', (error) => errors.push(String(error)));
  const socketRefusal = /^WebSocket connection (to '[^']*\/socket\.io\/[^']*' failed|error)/;
  return () => errors.filter((text) => !(refused && socketRefusal.test(text))).map((text) => text.slice(0, 300));
}
