import { useCallback } from 'react';
import { useTranslations, type MessageKeys, type Messages, type NestedKeyOf } from 'next-intl';
import { registeredTranslator } from './registry';

/**
 * Messages built outside components (stores, `lib`, a toast raised from a store, an `Error` shown to
 * the person): the code that builds one returns a key of the catalog and its values, never a sentence;
 * the component that shows it translates it (`useText`), and the toast stack does for a toast.
 *
 *   // stores/files.ts
 *   toast.error(msg('files.upload.failed', { name: file.name }));
 *   throw new UserError(msg('files.folder.exists', { name }));
 *
 *   // a component
 *   const text = useText();
 *   <Notice>{text(errorText(error, msg('files.load.failed')))}</Notice>
 *
 * What the API says (`detail`) is shown as received (D6): a `Text` is a `Message` or a plain string.
 */

/** Any key of the catalog that names a message (`common.save`, `shell.rail.home`). */
export type MessageKey = MessageKeys<Messages, NestedKeyOf<Messages>>;

/** The values of a message's variables (`{name}`, `{count, plural, …}`, `{when, date}`). */
export type MessageValues = Record<string, string | number | Date>;

export interface Message {
  readonly key: MessageKey;
  readonly values?: MessageValues;
}

/** A text to show: a message of the catalog, or a text from outside the web app (the API's). */
export type Text = string | Message;

/** A message of the catalog, to translate where it is shown. */
export function msg(key: MessageKey, values?: MessageValues): Message {
  return values ? { key, values } : { key };
}

export function isMessage(value: unknown): value is Message {
  return typeof value === 'object' && value !== null && typeof (value as Message).key === 'string';
}

/**
 * An error that carries a text for the person: the API's words as received, or a message of the
 * catalog. Show `text` with `useText`; `message` is that text already in the page's language (in the
 * browser; the key on the server), so code that shows `error.message` never shows a key. An API
 * client's error class extends it.
 */
export class TextError extends Error {
  readonly text: Text;

  constructor(text: Text, options?: { cause?: unknown }) {
    super(typeof text === 'string' ? text : typeof window === 'undefined' ? text.key : translate(text), options);
    this.text = text;
  }
}

/** An error the person reads, raised by code outside components: its text is a message of the catalog. */
export class UserError extends TextError {
  declare readonly text: Message;

  constructor(text: Message, options?: { cause?: unknown }) {
    super(text, options);
    this.name = 'UserError';
  }
}

/**
 * What to show of an error: its message when it is a `UserError`, else the `fallback` message
 * (an error thrown by the browser or a library speaks English, or no one's language).
 */
export function errorText(error: unknown, fallback: Message): Message {
  return error instanceof UserError ? error.text : fallback;
}

/**
 * What to show of a failure: a `UserError`'s message, else what the API or the browser said (an
 * `Error`'s own words), else `fallback`.
 */
export function failureText(error: unknown, fallback: Message): Text {
  if (error instanceof UserError) return error.text;
  return error instanceof Error && error.message ? error.message : fallback;
}

/**
 * A text in the language of the page, outside a provider (the toast stack, code that must hand a
 * string to a browser API). Browser only; a component uses `useText`.
 */
export function translate(text: Text): string {
  if (typeof text === 'string') return text;
  return registeredTranslator()(text.key as never, text.values as never);
}

/**
 * In a component: a function that shows a `Text` in the page's language. A key whose namespace the
 * component's providers do not hold (a feature's toast shown by the root's stack) is read from every
 * namespace this page received.
 */
export function useText(): (text: Text | null | undefined) => string {
  const t = useTranslations();
  return useCallback(
    (text: Text | null | undefined) => {
      if (text == null) return '';
      if (typeof text === 'string') return text;
      if (t.has(text.key)) return t(text.key, text.values as never);
      return translate(text);
    },
    [t],
  );
}
