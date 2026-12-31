// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import { errorFromBody } from './api';
import { registerTestCatalog } from '@/i18n/testing';

registerTestCatalog();

const invalid = (loc: unknown[], msg = 'Field required') => errorFromBody(422, { detail: [{ loc, msg, type: 'missing' }] });

describe('errorFromBody', () => {
  it('names the body field of a 422', () => {
    expect(invalid(['body', 'title']).field).toBe('title');
    expect(invalid(['body', 'workspace_id']).field).toBe('workspace_id');
    expect(invalid(['query', 'limit']).field).toBe('limit');
  });

  it('names the field, not the type of a union or an index after it', () => {
    expect(invalid(['body', 'prompt', 'str']).field).toBe('prompt');
    expect(invalid(['body', 'prompt', 'list[TextBlock]', 0, 'text']).field).toBe('prompt');
    const error = invalid(['body', 'prompt', 'str'], 'Input should be a valid string');
    expect(error.kind).toBe('invalid');
    expect(error.message).toBe('Input should be a valid string');
  });

  it('has no field when the 422 names only its location', () => {
    expect(invalid(['body']).field).toBeNull();
  });

  it('reads the service code and the message', () => {
    const error = errorFromBody(409, { detail: { code: 'TURN_RUNNING', message: 'A turn runs' } });
    expect(error).toMatchObject({ kind: 'turn_running', code: 'TURN_RUNNING', message: 'A turn runs', field: null });
    expect(errorFromBody(404, { detail: 'Not found' })).toMatchObject({ kind: 'not_found', message: 'Not found' });
    expect(errorFromBody(503, { detail: { code: 'CAPACITY', message: 'full' } }).message).toBe('Every place for an agent is in use. Close a session that you do not need, or try again in a few minutes: an agent with no work stops by itself.');
  });
});
