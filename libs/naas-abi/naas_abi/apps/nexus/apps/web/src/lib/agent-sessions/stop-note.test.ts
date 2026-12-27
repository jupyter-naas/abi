// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import { emptyView, reduceEvents, type SessionEvent } from './reducer';
import { IDLE_NOTE, lastStopDetail, stoppedNote } from './stop-note';
import { registerTestCatalog, testText } from '@/i18n/testing';

registerTestCatalog();
const idleNote = testText()(IDLE_NOTE);

let seq = 0;
const status = (state: string, detail: string | null = null): SessionEvent =>
  ({ seq: ++seq, kind: 'status', turn_id: null, data: { state, detail } }) as unknown as SessionEvent;
const error = (code: string): SessionEvent =>
  ({ seq: ++seq, kind: 'error', turn_id: null, data: { code, message: 'm' } }) as unknown as SessionEvent;

const viewOf = (...events: SessionEvent[]) => reduceEvents(emptyView(), events);

describe('stoppedNote', () => {
  it('says the agent stopped with no work only for an idle stop', () => {
    expect(stoppedNote(viewOf(status('idle'), status('stopped', 'idle')), null)).toBe(idleNote);
    expect(stoppedNote(viewOf(), null)).toBe(idleNote);
  });

  it('names the real reason: a login removed, logins not offered, a usage limit', () => {
    const removed = viewOf(status('idle'), error('login_removed'), status('stopped', 'login removed'));
    expect(stoppedNote(removed, null)).toMatch(/login was removed/);
    const notOffered = viewOf(error('login_not_offered'), status('stopped', 'login not offered'));
    expect(stoppedNote(notOffered, null)).toMatch(/no longer offers your own logins/);
    const limit = viewOf(error('usage_limit'), status('stopped', 'usage limit'));
    expect(stoppedNote(limit, null)).toMatch(/usage limit/);
    expect(stoppedNote(viewOf(status('stopped', 'agent stopped')), null)).toBe(
      'The agent stopped. A new message starts it again.',
    );
  });

  it('says a usage wait first, whatever the last stop', () => {
    const view = viewOf(status('stopped', 'usage limit'));
    expect(stoppedNote(view, '2026-12-10T12:00:00Z')).toMatch(/continues by itself/);
    expect(stoppedNote(view, '2026-12-10T12:00:00Z')).not.toBe(idleNote);
  });

  it('reads the last stop, not an earlier one', () => {
    const view = viewOf(
      status('stopped', 'login removed'),
      status('running'),
      status('idle'),
      status('stopped', 'idle'),
    );
    expect(lastStopDetail(view)).toBe('idle');
    expect(stoppedNote(view, null)).toBe(idleNote);
  });
});
