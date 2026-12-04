// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { createElement, useState } from 'react';
import { mount, type Mounted } from '@/lib/testing/mount';
import { ResourceAccessPicker } from './access-picker';
import {
  accessOptionsOf,
  offeredTargets,
  withAccess,
  type AccessOptions,
  type AccessTarget,
} from './access-picker-model';

const MEMBER: AccessOptions = { workspace: { id: 'ws-1', name: 'Sales' }, workspaces: [], organization: null };
const ADMIN: AccessOptions = {
  workspace: { id: 'ws-1', name: 'Sales' },
  workspaces: [{ id: 'ws-2', name: 'Marketing', detail: 'Acme' }],
  organization: null,
};
const ORG_ADMIN: AccessOptions = { ...ADMIN, organization: { id: 'org-1', name: 'Acme' } };

/** The picker in a form that keeps what is picked, as the create page does. */
let picked: AccessTarget[] = [];
function Form({ options }: { options: AccessOptions }) {
  const [value, setValue] = useState<AccessTarget[]>([]);
  return createElement(ResourceAccessPicker, {
    options,
    value,
    noun: 'graph',
    onChange: (next: AccessTarget[]) => {
      picked = next;
      setValue(next);
    },
  });
}

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  picked = [];
});

const rows = () => [...mounted!.host.querySelectorAll<HTMLElement>('[data-access-row]')].map((r) => r.dataset.accessRow);
const box = (row: string) =>
  mounted!.host.querySelector<HTMLInputElement>(`[data-access-row="${row}"] input[type="checkbox"]`)!;

describe('ResourceAccessPicker', () => {
  it('always has the creating workspace, ticked and locked', async () => {
    mounted = await mount(Form, { options: MEMBER });
    const own = box('workspace:own');
    expect(own.checked).toBe(true);
    expect(own.disabled).toBe(true);
    expect(mounted.host.querySelector('[data-access-row="workspace:own"]')?.hasAttribute('data-locked')).toBe(true);
    expect(mounted.host.textContent).toContain('Sales');
    await mounted.click(own);
    expect(own.checked).toBe(true);
    expect(picked).toEqual([]);
  });

  it('offers only what the caller may give: nothing else to a member', async () => {
    mounted = await mount(Form, { options: MEMBER });
    expect(rows()).toEqual(['workspace:own']);
    expect(mounted.host.querySelector('[data-access-none]')).not.toBeNull();
  });

  it('offers the workspaces the caller administers, to read or to edit', async () => {
    mounted = await mount(Form, { options: ADMIN });
    expect(rows()).toEqual(['workspace:own', 'workspace:ws-2']);
    await mounted.click(box('workspace:ws-2'));
    expect(picked).toEqual([{ kind: 'workspace', id: 'ws-2', access: 'read' }]);
    await mounted.select(mounted.host.querySelector('select[aria-label="Access for Marketing"]'), 'write');
    expect(picked).toEqual([{ kind: 'workspace', id: 'ws-2', access: 'write' }]);
    await mounted.click(box('workspace:ws-2'));
    expect(picked).toEqual([]);
  });

  it('offers the organization to its admins alone, to read', async () => {
    mounted = await mount(Form, { options: ORG_ADMIN });
    expect(rows()).toEqual(['workspace:own', 'organization:org-1', 'workspace:ws-2']);
    await mounted.click(box('organization:org-1'));
    expect(picked).toEqual([{ kind: 'organization', id: 'org-1', access: 'read' }]);
    // One level: no choice to make, said as text.
    expect(mounted.host.querySelector('select[aria-label="Access for Everyone in Acme"]')).toBeNull();
    expect(mounted.host.textContent).toContain('Every workspace of Acme reads this graph');
  });
});

describe('access picker model', () => {
  it('reads the server answer, the creating workspace never among the others', () => {
    const options = accessOptionsOf(
      {
        workspace: { id: 'ws-1', name: 'Sales' },
        workspaces: [
          { id: 'ws-1', name: 'Sales' },
          { id: 'ws-2', name: 'Marketing', organization_name: 'Acme' },
        ],
        organization: null,
      },
      'ws-1',
    );
    expect(options).toEqual(ADMIN);
    expect(accessOptionsOf(null, 'ws-1')).toEqual({
      workspace: { id: 'ws-1', name: 'ws-1' },
      workspaces: [],
      organization: null,
    });
  });

  it('sends only the targets offered, at a level offered', () => {
    const value: AccessTarget[] = [
      { kind: 'workspace', id: 'ws-2', access: 'write' },
      { kind: 'workspace', id: 'ws-1', access: 'write' },
      { kind: 'workspace', id: 'ws-9', access: 'read' },
      { kind: 'organization', id: 'org-1', access: 'write' },
    ];
    expect(offeredTargets(value, ORG_ADMIN)).toEqual([{ kind: 'workspace', id: 'ws-2', access: 'write' }]);
    expect(offeredTargets([{ kind: 'organization', id: 'org-1', access: 'read' }], ADMIN)).toEqual([]);
    expect(offeredTargets(value, null)).toEqual([]);
  });

  it('keeps one entry per target, in order', () => {
    let value = withAccess([], 'workspace', 'ws-2', 'read');
    value = withAccess(value, 'organization', 'org-1', 'read');
    value = withAccess(value, 'workspace', 'ws-2', 'write');
    expect(value).toEqual([
      { kind: 'workspace', id: 'ws-2', access: 'write' },
      { kind: 'organization', id: 'org-1', access: 'read' },
    ]);
    expect(withAccess(value, 'workspace', 'ws-2', null)).toEqual([{ kind: 'organization', id: 'org-1', access: 'read' }]);
  });
});
