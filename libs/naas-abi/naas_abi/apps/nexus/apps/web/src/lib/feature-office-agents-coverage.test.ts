import { describe, expect, it } from 'vitest';

import { FEATURE_KEYS, type FeatureKey } from './feature-access';
import { FEATURE_OFFICE_AGENTS } from './feature-office-agents';

// Chat answers with the workspace default agent (Abi when none is set), by design.
// Agent sessions: each session is a conversation with an agent of its own (its profile's).
// Work: a task's agents are its workflow's, each in an agent session of its own.
// Keep in sync with WITHOUT_AGENT in naas_abi/agents/feature/coverage_test.py.
const WITHOUT_AGENT: FeatureKey[] = ['chat', 'agent_session', 'work'];

describe('FEATURE_OFFICE_AGENTS coverage', () => {
  it('gives every feature an agent, but those without one by design', () => {
    const missing = FEATURE_KEYS.filter(
      (key) => !WITHOUT_AGENT.includes(key) && !FEATURE_OFFICE_AGENTS[key],
    );
    expect(missing).toEqual([]);
    for (const key of WITHOUT_AGENT) expect(FEATURE_OFFICE_AGENTS[key]).toBeUndefined();
  });

  it('binds Orchestrations to its agent', () => {
    expect(FEATURE_OFFICE_AGENTS.orchestrations).toEqual({
      name: 'Orchestrations',
      className: 'OrchestrationsAgent',
    });
  });

  it('binds Vectors to its agent', () => {
    expect(FEATURE_OFFICE_AGENTS.vectors).toEqual({ name: 'Vectors', className: 'VectorsAgent' });
  });
});
