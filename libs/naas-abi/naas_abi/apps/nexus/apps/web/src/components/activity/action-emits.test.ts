import { describe, expect, it, vi } from 'vitest';
import {
  activityTypeHref,
  createActionEmitsApi,
  emitsIndex,
  emitsPath,
  emittedText,
  emittedTitle,
  withoutEvents,
  type ActionEmits,
} from './action-emits';

const ABI = 'http://ontology.naas.ai/abi/';
const SET = `${ABI}keyvalue/KeyValueSet`;
const ERROR = `${ABI}keyvalue/KeyValueError`;

const ANSWER: ActionEmits = {
  counted: true,
  actions: [
    { action: 'keyvalue:Get', service: 'keyvalue', name: 'Get', level: 'read', resource_types: ['key'], events: [] },
    { action: 'keyvalue:Set', service: 'keyvalue', name: 'Set', level: 'write', resource_types: ['key'], events: [SET, ERROR] },
    { action: 'keyvalue:Lost', service: 'keyvalue', name: 'Lost', level: 'write', resource_types: ['key'], events: [`${ABI}keyvalue/KeyValueGone`] },
  ],
  types: [
    { event_type: SET, label: 'KeyValueSet', service: 'keyvalue', count: 12, last_at: '2026-12-09T10:00:00+00:00' },
    { event_type: ERROR, label: 'KeyValueError', service: 'keyvalue', count: 0, last_at: null },
  ],
};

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
    expect(index.of('keyvalue:Lost')).toEqual([{ event_type: `${ABI}keyvalue/KeyValueGone`, label: 'KeyValueGone', service: '', count: 0, last_at: null }]);
    expect(index.knows('keyvalue:Get')).toBe(true);
    expect(index.knows('nexus:Other')).toBe(false);
    expect(index.without('keyvalue:Get')).toBe(withoutEvents('read'));
    expect(withoutEvents('admin')).toContain('ActionPerformed');
  });

  it('links a type to Activity narrowed to it, and says what its count is', () => {
    expect(activityTypeHref(SET)).toBe(`/settings/activity?view=events&type=${encodeURIComponent(SET)}`);
    const set = ANSWER.types[0];
    expect(emittedText(set, true)).toBe('KeyValueSet · 12');
    expect(emittedText(set, false)).toBe('KeyValueSet');
    expect(emittedTitle(set, true, () => 'today')).toBe(
      'KeyValueSet: 12 in the event log, every action that emits it; last today. Open them in Activity.',
    );
    expect(emittedTitle(set, false)).toContain('could not be read');
  });
});
