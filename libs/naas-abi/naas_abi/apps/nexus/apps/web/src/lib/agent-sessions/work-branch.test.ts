import { describe, expect, it } from 'vitest';
import type { TimelineItem, TurnView } from './reducer';
import { branchToSend, defaultBranchMode, newBranchName, pullTitle } from './work-branch';

const user = (text: string): TimelineItem => ({ type: 'user', seq: 1, text, files: [], truncated: false, fromTerminal: false });
const turn = (...items: TimelineItem[]): TurnView => ({ id: 't1', items, end: null, tokens: null });

describe('the branch of a session', () => {
  it('is a new one from the default or a protected branch', () => {
    const branches = [{ name: 'main', protected: false }, { name: 'release', protected: true }, { name: 'x', protected: false }];
    expect(['main', 'release', 'x'].map((b) => defaultBranchMode(b, 'main', branches))).toEqual(['new', 'new', 'same']);
  });

  it('is named by the time, and cut from the branch that was open', () => {
    expect(newBranchName(new Date(2026, 0, 2, 3, 4, 5))).toBe('agent/20260102-030405');
    expect(branchToSend('new', 'main', ' agent/a ')).toEqual({ branch: 'agent/a', cut_from: ['main'] });
    expect(branchToSend('same', 'x', 'agent/a')).toEqual({ branch: 'x' });
    expect(branchToSend('new', '', 'agent/a')).toEqual({});
  });
});

describe('pullTitle', () => {
  it("is the session's title, else the first line that the person wrote, else the branch", () => {
    const turns = [turn(), turn(user('\n  Add the tax to the total \nand a test'), user('Then the docs'))];
    expect(pullTitle(' Tax ', turns, 'agent/a')).toBe('Tax');
    expect(pullTitle(null, turns, 'agent/a')).toBe('Add the tax to the total');
    expect(pullTitle('', [turn(user('  '))], 'agent/a')).toBe('agent/a');
  });

  it('cuts a long line', () => {
    const title = pullTitle('', [turn(user('word '.repeat(40)))], 'agent/a');
    expect(title.length).toBeLessThanOrEqual(72);
    expect(title.endsWith('…')).toBe(true);
  });
});
