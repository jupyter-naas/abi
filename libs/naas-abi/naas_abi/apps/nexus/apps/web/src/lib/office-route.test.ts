import { describe, expect, it } from 'vitest';
import { parseOfficeRoute } from './office-route';

const route = parseOfficeRoute;

describe('parseOfficeRoute', () => {
  it.each(['documents', 'slides', 'sheets'])('lists the %s on their top page', (kind) => {
    expect(route(`/workspace/ws-1/${kind}`)).toEqual({ kind, isDetail: false });
    expect(route(`/workspace/ws-1/${kind}/`)).toEqual({ kind, isDetail: false });
    expect(route(`/workspace/ws-1/${kind}?view=gallery`)).toEqual({ kind, isDetail: false });
  });

  it.each(['documents', 'slides', 'sheets'])('opens an item of %s, or a new one, as the detail', (kind) => {
    expect(route(`/workspace/ws-1/${kind}/q3-report`)).toEqual({ kind, isDetail: true });
    expect(route(`/workspace/ws-1/${kind}/new`)).toEqual({ kind, isDetail: true });
    expect(route(`/workspace/ws-1/${kind}/q3-report?section=2`)).toEqual({ kind, isDetail: true });
  });

  it('is no office route elsewhere, nor on a lookalike', () => {
    expect(route('/workspace/ws-1/files')).toEqual({ kind: null, isDetail: false });
    expect(route('/workspace/ws-1/slideshow')).toEqual({ kind: null, isDetail: false });
    expect(route('/workspace/ws-1/settings/documents')).toEqual({ kind: null, isDetail: false });
    expect(route('')).toEqual({ kind: null, isDetail: false });
    expect(route(null)).toEqual({ kind: null, isDetail: false });
  });
});
