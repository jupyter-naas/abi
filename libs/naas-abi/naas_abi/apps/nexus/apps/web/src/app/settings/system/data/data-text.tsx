'use client';

/**
 * The data browsers' texts (`settings.platform.system.data` in the catalog). A service view is a
 * module-level object: it holds `Text` (a message of the catalog, or what the API said) built with
 * `dm`, and the component that shows it translates it (`useText`, or `<Say>` inside a render
 * function, where no hook may be called).
 */
import type { MessageKeys, Messages, NestedKeyOf } from 'next-intl';
import { msg, useText, type Message, type MessageKey, type MessageValues, type Text } from '@/i18n/message';

type DataMessages = Messages['settings']['platform']['system']['data'];

/** A key under `settings.platform.system.data`. */
export type DataKey = MessageKeys<DataMessages, NestedKeyOf<DataMessages>>;

/** A message of the data browsers, to translate where it is shown. */
export function dm(key: DataKey, values?: MessageValues): Message {
  return msg(`settings.platform.system.data.${key}` as MessageKey, values);
}

/** A `Text` in the page's language, where a render function returns nodes. */
export function Say({ text }: { text: Text | null | undefined }) {
  const show = useText();
  return <>{show(text)}</>;
}

/** A service's name as the sidebar shows it (`settings.platform.nav.items`): its view's label. */
export function navLabel(key: keyof Messages['settings']['platform']['nav']['items']): Message {
  return msg(`settings.platform.nav.items.${key}`);
}

/** What the items are called: the bare words of `nouns.<id>` (one and many). */
export function noun(id: NounId): { one: Message; many: Message } {
  return { one: dm(`nouns.${id}.one`), many: dm(`nouns.${id}.many`) };
}

export type NounId = keyof DataMessages['nouns'];
