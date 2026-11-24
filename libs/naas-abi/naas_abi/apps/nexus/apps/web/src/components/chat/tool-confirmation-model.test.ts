import { describe, expect, it } from 'vitest';

import {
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
    expect(answeredState(true, 200, { status: 'done', result: {} })).toEqual({ state: 'done' });
    expect(answeredState(false, 200, { status: 'declined' })).toEqual({ state: 'declined' });
    expect(answeredState(true, 200, { status: 'failed', result: { error: 'Member not found' } }))
      .toEqual({ state: 'failed', detail: 'Member not found' });
    expect(answeredState(true, 404, {}).state).toBe('expired');
    expect(answeredState(true, 403, { detail: 'A credential with a limit cannot answer' }))
      .toEqual({ state: 'failed', detail: 'A credential with a limit cannot answer' });
  });

  it('lists the arguments that say something', () => {
    expect(argumentLines({ user_id: 'me', target: 'usr-2', role: 'admin', admin: false, name: '', n: 3 })).toEqual([
      'target: usr-2',
      'role: admin',
      'n: 3',
    ]);
  });
});
