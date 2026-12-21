// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { createElement } from 'react';
import { errorText, msg, translate, useText, UserError, type Text } from './message';
import { registerMessages, resetRegistry } from './registry';
import { renderWithIntl } from './testing';

function Show({ text }: { text: Text }) {
  return createElement('p', null, useText()(text));
}

describe('messages built outside components (#2138)', () => {
  afterEach(() => resetRegistry());

  it('are a key and its values, translated where they are shown', () => {
    expect(renderWithIntl(createElement(Show, { text: msg('common.items', { count: 3 }) }))).toBe('<p>3 items</p>');
    expect(renderWithIntl(createElement(Show, { text: msg('common.items', { count: 1 }) }), { locale: 'fr' })).toBe(
      '<p>1 élément</p>',
    );
  });

  it('show a text from the API as received', () => {
    expect(renderWithIntl(createElement(Show, { text: 'Read-only: you are viewing' }))).toBe('<p>Read-only: you are viewing</p>');
  });

  it('are read from every namespace the page received, outside a provider', () => {
    registerMessages('fr', { common: { save: 'Enregistrer' } });
    expect(translate(msg('common.save'))).toBe('Enregistrer');
    expect(translate('as is')).toBe('as is');
  });

  it('carry an error’s text for the person, else the caller’s fallback', () => {
    const fallback = msg('common.somethingWentWrong');
    expect(errorText(new UserError(msg('common.copied')), fallback)).toEqual(msg('common.copied'));
    expect(errorText(new Error('ECONNRESET'), fallback)).toBe(fallback);
  });

  it('give an error whose message is the page’s text, never its key', () => {
    registerMessages('fr', { common: { save: 'Enregistrer' } });
    const error = new UserError(msg('common.save'));
    expect(error.message).toBe('Enregistrer');
    expect(error.text).toEqual(msg('common.save'));
  });
});
