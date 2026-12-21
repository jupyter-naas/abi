import { testTranslator } from '@/i18n/testing';
import type { Message } from '@/i18n/message';
import { describe, expect, it, vi } from 'vitest';
import {
  activityTypeHref,
  createActionEmitsApi,
  emitsIndex,
  emitsPath,
  emittedTitle,
  withoutEvents,
  type ActionEmits,
} from './action-emits';

const ABI = 'http://ontology.naas.ai/abi/';
const SET = `${ABI}keyvalue/KeyValueSet`;
const ERROR = `${ABI}keyvalue/KeyValueError`;

const ANSWER: ActionEmits = {
  actions: [
    { action: 'keyvalue:Get', service: 'keyvalue', name: 'Get', level: 'read', resource_types: ['key'], events: [] },
    { action: 'keyvalue:Set', service: 'keyvalue', name: 'Set', level: 'write', resource_types: ['key'], events: [SET, ERROR] },
    { action: 'keyvalue:Lost', service: 'keyvalue', name: 'Lost', level: 'write', resource_types: ['key'], events: [`${ABI}keyvalue/KeyValueGone`] },
    { action: 'keyvalue:Renew', service: 'keyvalue', name: 'Renew', level: 'write', resource_types: ['key'], events: [], heartbeat: true },
  ],
  types: [
    { event_type: SET, label: 'KeyValueSet', service: 'keyvalue' },
    { event_type: ERROR, label: 'KeyValueError', service: 'keyvalue' },
  ],
};

const t = testTranslator('en');
const english = (m: Message) => t(m.key as never, m.values as never);

describe('what each action emits', () => {
  it('reads the services of a page in one call', async () => {
    expect(emitsPath(['triple_store', 'keyvalue', 'keyvalue'])).toBe('/api/admin/events/emits?service=keyvalue&service=triple_store');
    expect(emitsPath([])).toBe('/api/admin/events/emits');
    const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify(ANSWER)));
    const read = await createActionEmitsApi(fetcher).read(['keyvalue']);
    expect(fetcher).toHaveBeenCalledWith('/api/admin/events/emits?service=keyvalue');
    expect(read.ok && read.data.types.length).toBe(2);
  });

  it('indexes the types by action, by label, a type the answer lacks named from its IRI', () => {
    const index = emitsIndex(ANSWER);
    expect(index.of('keyvalue:Set').map((t) => t.label)).toEqual(['KeyValueError', 'KeyValueSet']);
    expect(index.of('keyvalue:Lost')).toEqual([{ event_type: `${ABI}keyvalue/KeyValueGone`, label: 'KeyValueGone', service: '' }]);
    expect(index.knows('keyvalue:Get')).toBe(true);
    expect(index.knows('nexus:Other')).toBe(false);
    expect(index.without('keyvalue:Get')).toEqual(withoutEvents('read'));
    expect(english(withoutEvents('admin'))).toContain('ActionPerformed');
    expect(english(index.without('keyvalue:Renew'))).toBe('No event: a heartbeat, only its refusals are recorded (ActionDenied)');
  });

  it('links a type to Activity narrowed to it, without a count', () => {
    expect(activityTypeHref(SET)).toBe(`/settings/activity?view=events&type=${encodeURIComponent(SET)}`);
    expect(english(emittedTitle(ANSWER.types[0]))).toBe('KeyValueSet: open its events in Activity.');
  });
});
