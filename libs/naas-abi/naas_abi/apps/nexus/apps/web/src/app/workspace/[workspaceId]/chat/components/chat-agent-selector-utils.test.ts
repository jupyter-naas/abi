import { describe, expect, it } from 'vitest';
import { agentTriggerLabel, modelOptionHints, parseModelLabel } from './chat-agent-selector-utils';

describe('parseModelLabel', () => {
  it('splits title and badges from model names', () => {
    expect(parseModelLabel('Opus 5 High Fast')).toEqual({
      title: 'Opus 5',
      badges: ['High Fast'],
    });
  });

  it('handles names without badges', () => {
    expect(parseModelLabel('Composer 2.5')).toEqual({
      title: 'Composer 2.5',
      badges: [],
    });
  });
});

describe('modelOptionHints', () => {
  it('infers thinking and effort from model metadata', () => {
    const hints = modelOptionHints('claude-opus-5-high', 'Opus 5 High');
    expect(hints.thinking).toBe(true);
    expect(hints.effort).toBe('high');
  });
});

describe('agentTriggerLabel', () => {
  const base = {
    isPane: false,
    autoMode: true,
    inConversation: false,
    agentName: 'Abi',
    labels: { auto: 'Auto', agent: 'Agent' },
  };

  it('reads "Auto" on a new chat only', () => {
    expect(agentTriggerLabel(base)).toBe('Auto');
    expect(agentTriggerLabel({ ...base, inConversation: true })).toBe('Abi');
  });

  it('names the picked agent, with its model when it has several', () => {
    expect(agentTriggerLabel({ ...base, autoMode: false, modelLabel: 'GPT-4.1 Mini' })).toBe('Abi · GPT-4.1 Mini');
    expect(agentTriggerLabel({ ...base, autoMode: false })).toBe('Abi');
  });

  it('always names the agent in the side pane', () => {
    expect(agentTriggerLabel({ ...base, isPane: true, modelLabel: 'X' })).toBe('Abi');
    expect(agentTriggerLabel({ ...base, isPane: true, agentName: undefined })).toBe('Agent');
  });
});
