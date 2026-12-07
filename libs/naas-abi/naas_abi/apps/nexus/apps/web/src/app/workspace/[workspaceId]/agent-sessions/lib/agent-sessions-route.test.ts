import { describe, expect, it } from 'vitest';
import {
  agentSessionPath,
  agentSessionsPath,
  decodeSegment,
  newAgentSessionPath,
  parseAgentSessionsRoute,
} from './agent-sessions-route';

describe('parseAgentSessionsRoute', () => {
  it('reads the list', () => {
    expect(parseAgentSessionsRoute('/workspace/w1/agent-sessions')).toEqual({
      isAgentSessionsRoute: true,
      sessionId: null,
      isNew: false,
      isDetail: false,
    });
    expect(parseAgentSessionsRoute('/workspace/w1/agent-sessions?x=1').isDetail).toBe(false);
  });

  it('reads the start form as a detail', () => {
    expect(parseAgentSessionsRoute('/workspace/w1/agent-sessions/new')).toEqual({
      isAgentSessionsRoute: true,
      sessionId: null,
      isNew: true,
      isDetail: true,
    });
  });

  it('reads a session as a detail', () => {
    expect(parseAgentSessionsRoute('/workspace/w1/agent-sessions/s-42?tab=x')).toEqual({
      isAgentSessionsRoute: true,
      sessionId: 's-42',
      isNew: false,
      isDetail: true,
    });
    expect(parseAgentSessionsRoute('/workspace/w1/agent-sessions/a%20b').sessionId).toBe('a b');
  });

  it('does not throw for a malformed escape: the segment stays as it is', () => {
    const route = parseAgentSessionsRoute('/workspace/w1/agent-sessions/%E0%A4');
    expect(route.isAgentSessionsRoute).toBe(true);
    expect(route.isDetail).toBe(true);
    expect(route.sessionId).toBe('%E0%A4');
    expect(decodeSegment('%')).toBe('%');
    expect(decodeSegment('a%2Fb')).toBe('a/b');
  });

  it('is not another section', () => {
    expect(parseAgentSessionsRoute('/workspace/w1/chat').isAgentSessionsRoute).toBe(false);
    expect(parseAgentSessionsRoute('/workspace/w1/agent-sessions-x').isAgentSessionsRoute).toBe(false);
    expect(parseAgentSessionsRoute(null).isAgentSessionsRoute).toBe(false);
  });

  it('builds the paths', () => {
    expect(agentSessionsPath('w1')).toBe('/workspace/w1/agent-sessions');
    expect(newAgentSessionPath('w1')).toBe('/workspace/w1/agent-sessions/new');
    expect(agentSessionPath('w1', 'a/b')).toBe('/workspace/w1/agent-sessions/a%2Fb');
  });
});
