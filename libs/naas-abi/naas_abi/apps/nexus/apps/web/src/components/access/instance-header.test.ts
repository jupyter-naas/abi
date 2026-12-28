// @vitest-environment jsdom
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { InstanceHeader } from './instance-header';

let mounted: Mounted | null = null;

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

const IRI = 'http://ontology.naas.ai/abi/Person';

describe('InstanceHeader', () => {
  it('keeps an id off the page, behind a Copy id button', async () => {
    mounted = await mount(InstanceHeader, { name: 'Admins', id: 'grp-1' });
    expect(mounted.host.querySelector('[data-instance-ids]')).toBeNull();
    expect(mounted.host.querySelector('button[aria-label="Copy id"]')).not.toBeNull();
  });

  it('prints the id when it is what the page is about (showId), with no Copy id button', async () => {
    mounted = await mount(InstanceHeader, { name: 'Person', id: IRI, showId: true });
    expect(mounted.host.querySelector('[data-instance-ids]')?.textContent).toBe(IRI);
    expect(mounted.host.querySelector('button[aria-label="Copy id"]')).toBeNull();
  });

  // An ontology term's and a graph instance's page are about their IRI: they print it.
  it.each([
    ['an ontology term', '../shell/sidebar/ontology-dictionary-entry.tsx'],
    ['a graph instance', '../graph/explorer/graph-individual-page.tsx'],
  ])("prints the IRI on %s's page", (_, file) => {
    const source = readFileSync(path.resolve(__dirname, file), 'utf8');
    const header = source.slice(source.indexOf('<InstanceHeader'));
    expect(header.slice(0, header.indexOf('/>'))).toMatch(/\n\s+showId\n/);
  });
});
