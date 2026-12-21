import { describe, expect, it } from 'vitest';
import { testTranslator } from '@/i18n/testing';
import type { Text } from '@/i18n/message';
import { describePlatformServices } from './platform-services';

const en = testTranslator('en');
const say = (text: Text) => (typeof text === 'string' ? text : en(text.key as never, text.values as never));

describe('describePlatformServices', () => {
  it('links a service to the web UI of its adapter', () => {
    const [row] = describePlatformServices([{ id: 'triple_store', adapters: ['apache_jena_tdb2'] }]);
    expect(say(row.label)).toBe('Triple store');
    expect(row.webUi?.id).toBe('fuseki');
  });

  it('has no web UI when the adapter has none', () => {
    const [row] = describePlatformServices([{ id: 'triple_store', adapters: ['oxigraph'] }]);
    expect(row.webUi).toBeUndefined();
  });

  it('describes services without an adapter and unknown services', () => {
    const [registry, unknown] = describePlatformServices([
      { id: 'model_registry', adapters: [] },
      { id: 'new_thing', adapters: ['x'] },
    ]);
    expect(say(registry.label)).toBe('Model registry');
    expect(registry.webUi).toBeUndefined();
    expect(say(unknown.label)).toBe('New thing');
  });
});
