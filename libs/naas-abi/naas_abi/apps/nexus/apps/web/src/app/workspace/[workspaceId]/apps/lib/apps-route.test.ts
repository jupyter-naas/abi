import { describe, expect, it } from 'vitest';

import { appsPath } from './apps-route';

const WS_A = 'ws-43114186ff0d';
const APP = 'operations.audit.armor:armor';

describe('appsPath', () => {
  it('points at the section home', () => {
    expect(appsPath(WS_A)).toBe(`/workspace/${WS_A}/apps`);
  });

  it('encodes the open app id', () => {
    expect(appsPath(WS_A, APP)).toBe(
      `/workspace/${WS_A}/apps?open=${encodeURIComponent(APP)}`,
    );
  });
});
