import { describe, expect, it } from 'vitest';

import {
  UNSETTLED,
  answeredState,
  argumentLines,
  parseConfirmation,
  withConfirmation,
} from './tool-confirmation-model';

const ID = '0123456789abcdef0123456789abcdef';

const event = {
  event: 'confirmation',
  confirmation: {
    id: ID,
    tool: 'update_workspace_member_role',
    summary: 'Change the role of user usr-2 in workspace ws-1 to admin',
    arguments: { target: 'usr-2', role: 'admin', admin: false, name: '' },
    expires_in_s: 899,
  },
};

describe('tool confirmations', () => {
  it('reads the confirmation event of the stream', () => {
    const item = parseConfirmation(event, 'conv-1');
    expect(item).toEqual({
      id: ID,
      tool: 'update_workspace_member_role',
      summary: 'Change the role of user usr-2 in workspace ws-1 to admin',
      arguments: { target: 'usr-2', role: 'admin', admin: false, name: '' },
      conversationId: 'conv-1',
      state: 'pending',
    });
  });

  it('ignores other events and malformed ids', () => {
    expect(parseConfirmation({ event: 'tool_response', output: 'x' }, 'c')).toBeNull();
    expect(
      parseConfirmation({ event: 'confirmation', confirmation: { id: '../../x' } }, 'c'),
    ).toBeNull();
    expect(parseConfirmation({ event: 'confirmation' }, 'c')).toBeNull();
  });

  it('keeps one card per confirmation', () => {
    const item = parseConfirmation(event, 'conv-1')!;
    expect(withConfirmation(withConfirmation([], item), { ...item })).toHaveLength(1);
  });

  it('turns the answer into the state the card shows', () => {
    expect(answeredState(202, { status: 'running' })).toEqual({ state: 'running' });
    expect(answeredState(202, { status: 'declined' })).toEqual({ state: 'declined' });
    expect(answeredState(200, { status: 'done', result: {} })).toEqual({ state: 'done' });
    expect(answeredState(200, { status: 'pending' })).toEqual({ state: 'pending' });
    expect(answeredState(200, { status: 'failed', result: { error: 'Member not found' } }))
      .toEqual({ state: 'failed', detail: 'Member not found' });
    expect(answeredState(404, {}).state).toBe('expired');
    expect(answeredState(403, { detail: 'A credential with a limit cannot answer' }))
      .toEqual({ state: 'failed', detail: 'A credential with a limit cannot answer' });
  });

  it('never reports a timeout or a server error as a failed action', () => {
    for (const status of [0, 408, 502, 504]) {
      const answer = answeredState(status, {});
      expect(answer.state, String(status)).toBe('unknown');
      expect(answer.detail).toMatch(/may still be running/);
    }
    expect(UNSETTLED.has('running') && UNSETTLED.has('unknown')).toBe(true);
    expect(UNSETTLED.has('done')).toBe(false);
  });

  it('lists the arguments that say something', () => {
    expect(argumentLines({ user_id: 'me', target: 'usr-2', role: 'admin', admin: false, name: '', n: 3 })).toEqual([
      'target: usr-2',
      'role: admin',
      'n: 3',
    ]);
  });
});
