// @vitest-environment jsdom
import { act, createElement } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { ManifestView } from '@/lib/iam-admin/types';
import { allowAll, fakeApi, manifest } from '../service-fixtures';
import { ApprovalsView } from './approvals';
import {
  PendingApprovalsContext,
  pendingApprovalsBadge,
  usePendingApprovals,
  type PendingApprovalsState,
} from './pending-approvals';
import { testTranslator } from '@/i18n/testing';

const title = (count: number) => testTranslator('en')('settings.platform.approvalsBadgeTitle', { count });

let mounted: Mounted | null = null;
let state: PendingApprovalsState | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  state = null;
});

type Api = Parameters<typeof usePendingApprovals>[0];

/** What the settings nav draws on Module approvals: the badge's text, or nothing. */
function Probe({ api, enabled = true }: { api: Api; enabled?: boolean }) {
  state = usePendingApprovals(api, enabled);
  return createElement('span', null, pendingApprovalsBadge(state.count, title)?.text ?? '');
}

const listing = (...pages: ManifestView[][]) => {
  let call = 0;
  return vi.fn(() => Promise.resolve({ items: pages[Math.min(call++, pages.length - 1)] }));
};

describe('pending module approvals badge', () => {
  it('counts the pending manifests', async () => {
    const api = { listManifests: listing([manifest(), manifest({ sha256: 'b'.repeat(64) })]) };
    mounted = await mount(Probe, { api });
    await mounted.flush();
    expect(api.listManifests).toHaveBeenCalledWith('pending');
    expect(mounted.host.textContent).toBe('2');
    expect(pendingApprovalsBadge(2, title)?.title).toBe('2 modules wait for approval');
    expect(pendingApprovalsBadge(1, title)?.title).toBe('1 module waits for approval');
  });

  it('shows no badge when nothing is pending', async () => {
    const api = { listManifests: listing([]) };
    mounted = await mount(Probe, { api });
    await mounted.flush();
    expect(mounted.host.textContent).toBe('');
    expect(pendingApprovalsBadge(0, title)).toBeNull();
    expect(pendingApprovalsBadge(null, title)).toBeNull();
  });

  it('asks nothing of a caller who may not list the manifests', async () => {
    const api = { listManifests: listing([manifest()]) };
    mounted = await mount(Probe, { api, enabled: false });
    await mounted.flush();
    expect(api.listManifests).not.toHaveBeenCalled();
    expect(mounted.host.textContent).toBe('');
  });

  it('goes away once the last pending manifest is decided', async () => {
    const api = { listManifests: listing([manifest()], []) };
    mounted = await mount(Probe, { api });
    await mounted.flush();
    expect(mounted.host.textContent).toBe('1');
    await act(async () => state?.reload());
    await mounted.flush();
    expect(mounted.host.textContent).toBe('');
  });

  it('is counted again when the approvals page approves', async () => {
    const reload = vi.fn();
    const api = fakeApi({
      listManifests: vi.fn(() => Promise.resolve({ items: [manifest()] })),
      approveManifest: vi.fn(() => Promise.resolve(manifest({ status: 'approved' }))),
    });
    function Page() {
      return createElement(
        PendingApprovalsContext.Provider,
        { value: { count: 1, reload } },
        createElement(ApprovalsView, { api, can: allowAll }),
      );
    }
    mounted = await mount(Page, {});
    await mounted.flush();
    const named = (label: string) => [...document.body.querySelectorAll('button')].filter((b) => b.textContent === label);
    await mounted.click(named('Approve')[0]);
    await mounted.click(named('Approve').at(-1)!);
    await mounted.flush();
    expect(api.approveManifest).toHaveBeenCalled();
    expect(reload).toHaveBeenCalled();
  });
});
