import { describe, expect, it } from 'vitest';
import { parseOrchestrationsRoute } from './orchestrations-route';

const BASE = '/workspace/ws-1/orchestrations';

describe('parseOrchestrationsRoute', () => {
  it('lists on the page, whatever its tab and pickers', () => {
    for (const search of ['', 'view=overview', 'view=runs&status=FAILED', 'view=jobs&module=crm&type=manual']) {
      expect(parseOrchestrationsRoute(BASE, search)).toEqual({
        isOrchestrationsRoute: true,
        isDetail: false,
        backHref: null,
      });
    }
  });

  it("opens a job as the detail, back to the list it was opened from", () => {
    expect(parseOrchestrationsRoute(BASE, 'view=jobs&module=crm&job=crm%2Fsync')).toEqual({
      isOrchestrationsRoute: true,
      isDetail: true,
      backHref: `${BASE}?view=jobs&module=crm`,
    });
    expect(parseOrchestrationsRoute(BASE, 'job=crm%2Fsync').backHref).toBe(`${BASE}?view=overview`);
  });

  it('opens a run as the detail, back to its job, else to the list', () => {
    const params = new URLSearchParams('view=runs&job=crm%2Fsync&run=r-42');
    expect(parseOrchestrationsRoute(BASE, params)).toEqual({
      isOrchestrationsRoute: true,
      isDetail: true,
      backHref: `${BASE}?view=runs&job=crm%2Fsync`,
    });
    expect(parseOrchestrationsRoute(BASE, 'view=runs&run=r-42').backHref).toBe(`${BASE}?view=runs`);
  });

  it('is no orchestrations route elsewhere', () => {
    expect(parseOrchestrationsRoute('/workspace/ws-1/settings/orchestrations', 'run=r-42').isOrchestrationsRoute).toBe(false);
    expect(parseOrchestrationsRoute('/settings/system/orchestrations', 'run=r-42').isOrchestrationsRoute).toBe(false);
    expect(parseOrchestrationsRoute(null, null)).toEqual({ isOrchestrationsRoute: false, isDetail: false, backHref: null });
  });
});
