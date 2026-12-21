import { describe, expect, it } from 'vitest';
import { job, workflowJob } from '@/app/settings/system/orchestrations/jobs-fixtures.testkit';
import {
  awayFromDashboard,
  dashboardHref,
  facetsOf,
  groupJobs,
  moduleOptions,
  parseOrchestrationsLayout,
  orchestrationsCount,
  pickerLabel,
  shownJobs,
  withFacets, TYPE_OPTIONS } from './orchestrations-sidebar';
import type { Text } from '@/i18n/message';
import { testTranslator } from '@/i18n/testing';

const t = testTranslator();
const english = (text: Text) => (typeof text === 'string' ? text : t(text.key as never, text.values as never));

const manual = job({ key: 'ops.billing/rebuild', module_id: 'ops.billing', name: 'rebuild', triggers: [] });
const onEvent = job({
  key: 'ops.billing/on_invoice',
  module_id: 'ops.billing',
  name: 'on_invoice',
  triggers: [{ kind: 'event', spec: 'evt.invoice', time_zone: '', input: null, summary: 'On invoice', next_at: null }],
});
const all = [job(), workflowJob(), manual, onEvent];

describe('Orchestrations sidebar', () => {
  it('reads and writes the pickers in the URL, keeping the tab and dropping an open run', () => {
    expect(facetsOf('module=ops.billing&type=manual&job=x')).toEqual({ module: 'ops.billing', type: 'manual' });
    expect(withFacets('view=runs&run=a%2Fb%3A1&module=x', { module: 'ops.flows', type: 'automation' })).toBe(
      'view=runs&module=ops.flows&type=automation',
    );
    // The Dashboard: the Overview, named in the URL as every tab is (#1706).
    expect(withFacets('view=runs&module=x', { module: 'x', type: 'all' }, null, 'overview')).toBe(
      'view=overview&module=x',
    );
    // A job opens from the default tab, the Overview.
    expect(withFacets('', { module: null, type: 'all' }, 'ops.flows/ingest')).toBe('view=overview&job=ops.flows%2Fingest');
  });

  it('keeps what the pickers and the search let through, A–Z', () => {
    expect(shownJobs(all, { module: null, type: 'all' }, '').map((j) => j.name)).toEqual([
      'digest',
      'ingest',
      'on_invoice',
      'rebuild',
    ]);
    expect(shownJobs(all, { module: 'ops.billing', type: 'all' }, '').map((j) => j.name)).toEqual(['on_invoice', 'rebuild']);
    expect(shownJobs(all, { module: null, type: 'event' }, '').map((j) => j.name)).toEqual(['on_invoice']);
    expect(shownJobs(all, { module: null, type: 'all' }, 'INGEST').map((j) => j.name)).toEqual(['ingest']);
  });

  it('groups by module label, or by type in the order Automations, Events, Manual', () => {
    expect(groupJobs(all, 'modules').map((g) => [english(g.label), g.jobs.length])).toEqual([
      ['billing', 2],
      ['flows', 1],
      ['reports', 1],
    ]);
    expect(groupJobs(all, 'types').map((g) => [english(g.label), g.jobs.map((j) => j.name)])).toEqual([
      ['Automations', ['digest', 'ingest']],
      ['Events', ['on_invoice']],
      ['Manual', ['rebuild']],
    ]);
  });

  it('offers Automations and Manual as types, not Events for now', () => {
    expect(TYPE_OPTIONS.map((o) => english(o.label))).toEqual(['Automations', 'Manual']);
  });

  it('offers each module once and says what each picker holds', () => {
    expect(moduleOptions(all).map((o) => o.value)).toEqual(['ops.billing', 'ops.flows', 'ops.reports']);
    expect(english(pickerLabel('module', { module: null, type: 'all' }))).toBe('All modules');
    expect(english(pickerLabel('module', { module: 'ops.billing', type: 'all' }))).toBe('billing');
    expect(english(pickerLabel('type', { module: null, type: 'all' }))).toBe('All jobs');
    expect(english(pickerLabel('type', { module: null, type: 'automation' }))).toBe('Automations');
    expect([parseOrchestrationsLayout('types'), parseOrchestrationsLayout('nope')]).toEqual(['types', 'alphabetical']);
  });

  it('says how many orchestrations the pickers and the search keep, of all', () => {
    expect(english(orchestrationsCount(192, 192))).toBe('192 orchestrations');
    expect(english(orchestrationsCount(12, 192))).toBe('12 of 192 orchestrations');
    expect(english(orchestrationsCount(0, 192))).toBe('0 of 192 orchestrations');
    expect(english(orchestrationsCount(1, 1))).toBe('1 orchestration');
  });
});

describe('the Dashboard', () => {
  const base = '/workspace/ws/orchestrations';
  it('is the Overview, named in the URL or not, with no job nor run open', () => {
    expect(awayFromDashboard(base, '', base)).toBe(false);
    expect(awayFromDashboard(base, 'view=overview', base)).toBe(false);
    expect(awayFromDashboard(base, 'view=overview&module=acme.crm', base)).toBe(false);
    expect(awayFromDashboard(base, 'view=jobs', base)).toBe(true);
    expect(awayFromDashboard(base, 'view=runs', base)).toBe(true);
    expect(awayFromDashboard(base, 'view=overview&job=acme.crm%3Async', base)).toBe(true);
    expect(awayFromDashboard('/workspace/ws/datasets', 'view=jobs', base)).toBe(false);
  });

  it('is reached with the pickers kept, the tab, job and run dropped', () => {
    const to = dashboardHref(base, 'view=runs&module=acme.crm&job=acme.crm%3Async&run=r1');
    expect(to.startsWith(`${base}?`)).toBe(true);
    const params = new URLSearchParams(to.split('?')[1]);
    expect(params.get('module')).toBe('acme.crm');
    expect(params.get('job')).toBeNull();
    expect(params.get('run')).toBeNull();
    expect(['overview', null]).toContain(params.get('view'));
  });
});
