import { describe, expect, it } from 'vitest';
import {
  admit,
  attachmentsReducer,
  canSend,
  filesOfPaste,
  fileKind,
  formatBytes,
  newAttachment,
  promptContent,
  readyIds,
  type Attachment,
} from './attachments';
import type { ResourceLink } from './types';

const file = (name: string, size = 1, type = 'text/plain') => {
  const value = new File(['x'], name, { type });
  Object.defineProperty(value, 'size', { value: size });
  return value;
};
const link = (name: string): ResourceLink => ({ type: 'resource_link', uri: `file:///p/0123456789ab/${name}`, name, size: 1 });

describe('attachments', () => {
  it('takes only the files of a paste', () => {
    expect(filesOfPaste(null)).toEqual([]);
    expect(filesOfPaste({ files: [] as unknown as FileList })).toEqual([]);
    const pasted = file('shot.png', 10, 'image/png');
    expect(filesOfPaste({ files: [pasted] as unknown as FileList })).toEqual([pasted]);
  });

  it('moves a chip from uploading to ready or failed, once', () => {
    const a = newAttachment(file('a.txt'));
    const b = newAttachment(file('b.txt'));
    let state: Attachment[] = attachmentsReducer([], { type: 'add', attachments: [a, b] });
    expect(state.map((x) => x.status)).toEqual(['uploading', 'uploading']);
    expect(canSend('text', state)).toBe(false);
    state = attachmentsReducer(state, { type: 'ready', id: a.id, link: link('a.txt') });
    state = attachmentsReducer(state, { type: 'failed', id: b.id, error: 'no room' });
    expect(state.map((x) => x.status)).toEqual(['ready', 'failed']);
    // A late answer changes nothing.
    state = attachmentsReducer(state, { type: 'failed', id: a.id, error: 'late' });
    expect(state[0]).toMatchObject({ status: 'ready', error: null });
    expect(canSend('', state)).toBe(true);
    expect(promptContent(' files ', state)).toEqual([{ type: 'text', text: 'files' }, link('a.txt')]);
    expect(promptContent('', state)).toEqual([link('a.txt')]);
    state = attachmentsReducer(state, { type: 'remove', id: a.id });
    expect(canSend('', state)).toBe(false);
    expect(promptContent(' hi ', state)).toBe('hi');
    expect(attachmentsReducer(state, { type: 'clear' })).toEqual([]);
  });

  it('admits files under the size and count limits only', () => {
    const current = [newAttachment(file('x'))];
    const result = admit([file('big', 11), file('a', 5), file('b', 5), file('c', 5)], current, 10, 3);
    expect(result.tooBig).toEqual(['big']);
    expect(result.accepted.map((f) => f.name)).toEqual(['a', 'b']);
    expect(result.tooMany).toEqual(['c']);
  });

  it('says a size and a kind', () => {
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(2048)).toBe('2.0 KB');
    expect(formatBytes(5 * 1024 * 1024)).toBe('5.0 MB');
    expect(formatBytes(null)).toBe('');
    expect(fileKind('image/png', 'x')).toBe('image');
    expect(fileKind('application/pdf', 'x')).toBe('text');
    expect(fileKind(null, 'notes.md')).toBe('text');
    expect(fileKind('application/zip', 'a.zip')).toBe('other');
  });
  it('removes only the chips of a sent message, and a failed chip takes no room', () => {
    const a = newAttachment(file('a.txt'));
    const b = newAttachment(file('b.txt'));
    const c = newAttachment(file('c.txt'));
    let state: Attachment[] = attachmentsReducer([], { type: 'add', attachments: [a, b] });
    state = attachmentsReducer(state, { type: 'ready', id: a.id, link: link('a.txt') });
    state = attachmentsReducer(state, { type: 'failed', id: b.id, error: 'no' });
    const sent = readyIds(state);
    expect(sent).toEqual([a.id]);
    state = attachmentsReducer(state, { type: 'add', attachments: [c] }); // added during the send
    state = attachmentsReducer(state, { type: 'sent', ids: sent });
    expect(state.map((x) => x.id)).toEqual([b.id, c.id]);
    // One uploading and one failed: room for 1 of a limit of 2.
    expect(admit([file('d.txt'), file('e.txt')], state, 100, 2).accepted.map((f) => f.name)).toEqual(['d.txt']);
  });
});
