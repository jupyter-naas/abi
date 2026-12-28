// @vitest-environment jsdom
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { registerTestCatalog } from '@/i18n/testing';
import { emptyView, reduceEvents, type TimelineItem } from './reducer';
import { askedSettings, modelLabel, settingsWords } from './settings';
import type { AgentValue, SessionEvent } from './types';

registerTestCatalog();

const SONNET = 'anthropic/claude-sonnet-5';
const value = (asked: string | null, real: string | null, more: Partial<AgentValue> = {}): AgentValue => ({
  asked,
  value: real,
  source: real ? 'used' : asked ? 'asked' : null,
  refused: false,
  ...more,
});
const words = (model: AgentValue, effort: AgentValue) => settingsWords({ program: 'Claude Code', model, effort });

describe('modelLabel', () => {
  it.each([
    ['claude-sonnet-5', 'Sonnet 5'],
    [SONNET, 'Sonnet 5'],
    ['claude-sonnet-5-5', 'Sonnet 5.5'],
    ['claude-haiku-4-5-20251001', 'Haiku 4.5'],
    ['claude-sonnet-4-20250514', 'Sonnet 4'],
    ['claude-3-5-sonnet-20241022', 'Sonnet 3.5'],
    ['claude-opus-5-5-fast', 'Opus 5.5 fast'],
    ['claude-sonnet-5[1m]', 'Sonnet 5'],
    ['haiku', 'Haiku'],
    ['openai/gpt-6.2-sol', 'gpt-6.2-sol'],
    ['glm-5', 'glm-5'],
  ])('%s is %s', (id, label) => expect(modelLabel(id)).toBe(label));
});

describe('settingsWords', () => {
  it('says the real values, and what was asked for only when it differs', () => {
    expect(words(value(SONNET, 'claude-sonnet-5'), value('high', 'high'))).toBe('Claude Code · Sonnet 5 · High');
    expect(words(value(SONNET, 'claude-sonnet-5-5'), value(null, 'low'))).toBe(
      'Claude Code · Sonnet 5.5 (asked for Sonnet 5) · Low',
    );
    expect(words(value(SONNET, SONNET), value('max', 'high', { refused: true }))).toBe(
      'Claude Code · Sonnet 5 · High (Max was refused)',
    );
    expect(words(value(SONNET, SONNET), value('high', 'low'))).toBe('Claude Code · Sonnet 5 · Low (asked for High)');
  });

  it('never says a value that was only asked for as the real one', () => {
    expect(words(value(SONNET, null), value(null, null))).toBe('Claude Code · asked for Sonnet 5 · effort not reported');
    expect(words(value(SONNET, null), value('high', null, { refused: true }))).toBe(
      'Claude Code · asked for Sonnet 5 · effort not reported (High was refused)',
    );
    expect(settingsWords(askedSettings('Coordinator', SONNET, 'max'))).toBe(
      'Coordinator · asked for Sonnet 5 · asked for Max',
    );
    expect(settingsWords(null)).toBe('model not reported · effort not reported');
  });
});

describe('the agent_settings events of a session', () => {
  const at = '2026-12-07T10:00:00+00:00';
  const report = (model: string | null, source: AgentValue['source'], effort: string | null) => ({
    program: 'Claude Code',
    model: { asked: SONNET, value: model, source, refused: false },
    effort: { asked: null, value: effort, source: effort ? 'used' : null, refused: false },
  });
  const after = (...data: Record<string, unknown>[]) => {
    const events: SessionEvent[] = data.map((d, i) => ({
      session_id: 's1',
      seq: i + 1,
      at,
      kind: 'agent_settings',
      turn_id: null,
      data: d,
    }));
    const view = reduceEvents(emptyView(), events);
    const chips = view.turns.flatMap((t) => t.items).filter((i): i is Extract<TimelineItem, { type: 'settings' }> => i.type === 'settings');
    return { view, chips: chips.map((c) => [c.model, c.effort]) };
  };

  it('gives no chip for the first reports', () => {
    const { view, chips } = after(
      report(null, 'asked', null),
      report(SONNET, 'option', null),
      report('claude-sonnet-5-5', 'used', null),
      report('claude-sonnet-5-5', 'used', 'high'),
    );
    expect(chips).toEqual([]);
    expect(settingsWords(view.settings)).toBe('Claude Code · Sonnet 5.5 (asked for Sonnet 5) · High');
  });

  it('gives one chip for each change', () => {
    const { view, chips } = after(
      report(SONNET, 'option', null),
      report('claude-sonnet-5-5', 'used', 'high'),
      report('haiku', 'option', 'high'),
      report('claude-haiku-5-5', 'used', 'high'),
      report('claude-haiku-5-5', 'used', 'low'),
    );
    expect(chips).toEqual([
      ['haiku', null],
      [null, 'low'],
    ]);
    expect(view.settings?.model.value).toBe('claude-haiku-5-5');
  });

  it('gives none for a resume or a takeover that changes nothing', () => {
    const { view, chips } = after(
      report(SONNET, 'option', null),
      report('claude-sonnet-5-5', 'used', 'high'),
      report(null, 'asked', null),
    );
    expect(chips).toEqual([]);
    expect(settingsWords(view.settings)).toBe('Claude Code · asked for Sonnet 5 · effort not reported');
    expect(
      after(
        report(SONNET, 'option', null),
        report('claude-sonnet-5-5', 'used', 'high'),
        report(null, 'asked', null),
        report(SONNET, 'option', null),
        report('claude-sonnet-5-5', 'used', 'high'),
      ).chips,
    ).toEqual([]);
  });

  // What the runner writes, recorded by its own test (`agent_session_model_effort_test.py`).
  const WRITTEN: Record<string, Record<string, unknown>[]> = JSON.parse(
    readFileSync(
      resolve(
        process.cwd(),
        '../../../../../../naas-abi-core/naas_abi_core/services/agent_session/tests/data/agent_settings_events.json',
      ),
      'utf8',
    ),
  );

  it.each([
    ['the provider changes the model', [['claude-haiku-5-5', null]]],
    ['typed changes', [['haiku', null], [null, 'low']]],
    ['a change after a resume', [['claude-haiku-5-5', null]]],
  ])("gives the chips of the runner's events: %s", (name, chips) => {
    expect(after(...WRITTEN[name]).chips).toEqual(chips);
  });

  it('gives one when a resume goes back to the model of the start', () => {
    expect(
      after(report(SONNET, 'option', null), report('haiku', 'option', null), report(SONNET, 'option', null)).chips,
    ).toEqual([
      ['haiku', null],
      [SONNET, null],
    ]);
  });
});
