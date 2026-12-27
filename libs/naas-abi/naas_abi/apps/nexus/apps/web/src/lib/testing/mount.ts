/** Mount helpers for component tests (jsdom). */
import { act, createElement, type ComponentType } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { vi } from 'vitest';
import { IntlTestProvider, type IntlTestOptions } from '@/i18n/testing';

export interface Mounted {
  host: HTMLDivElement;
  click: (element: Element | null) => Promise<void>;
  /** Set an input's value the way a user would (React sees the change). */
  type: (element: Element | null, value: string) => Promise<void>;
  /** Pick an option of a select the way a user would (React sees the change). */
  select: (element: Element | null, value: string) => Promise<void>;
  /** Let pending promises and the renders they cause settle: one turn of the event loop. */
  flush: () => Promise<void>;
  /**
   * Flush until `assertion` passes, for what an API read or write brings: the first `authFetch`
   * of a test file loads a module, which takes more turns than any fixed number of `flush()`.
   */
  waitFor: (assertion: () => void) => Promise<void>;
  unmount: () => Promise<void>;
}

/**
 * Render a component in a detached host, under the catalog's provider (English unless `intl` says
 * otherwise: `{ locale: 'fr' }`), as the app renders it.
 */
export async function mount<P extends object>(
  component: ComponentType<P>,
  props: P,
  intl: IntlTestOptions = {},
): Promise<Mounted> {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  const host = document.createElement('div');
  document.body.append(host);
  const root: Root = createRoot(host);
  await act(async () => root.render(createElement(IntlTestProvider, intl, createElement(component, props))));
  const flush = async () => {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  };
  return {
    host,
    click: async (element) => {
      if (!element) throw new Error('nothing to click');
      await act(async () => (element as HTMLElement).click());
    },
    type: async (element, value) => {
      if (!element) throw new Error('nothing to type into');
      const input = element as HTMLInputElement | HTMLTextAreaElement;
      const proto = input instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      const setValue = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
      await act(async () => {
        setValue?.call(input, value);
        input.dispatchEvent(new Event('input', { bubbles: true }));
      });
    },
    select: async (element, value) => {
      if (!element) throw new Error('nothing to select in');
      const select = element as HTMLSelectElement;
      await act(async () => {
        select.value = value;
        select.dispatchEvent(new Event('change', { bubbles: true }));
      });
    },
    flush,
    waitFor: (assertion) =>
      vi.waitFor(
        async () => {
          await flush();
          assertion();
        },
        // Gives up before the test does (5 s), so the failure says which assertion never passed.
        { timeout: 4000, interval: 10 },
      ),
    unmount: async () => {
      await act(async () => root.unmount());
      host.remove();
    },
  };
}
