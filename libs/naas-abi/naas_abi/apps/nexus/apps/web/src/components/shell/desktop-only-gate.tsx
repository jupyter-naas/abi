'use client';

import { Link2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { toast } from '@/components/ui/toast';
import { useRegisterShellTitle } from './shell-title';
import type { DesktopOnlyFeature } from './nav-registry';

/** The sentence the gate says (decision D1 of #2094); a page a phone only reads says `edit`. */
export function desktopOnlyMessage(label: string, verb: 'use' | 'edit' = 'use'): string {
  return `Open Nexus on a larger screen to ${verb} ${label}`;
}

/** Copies the page's link, to open it on a computer; a toast says whether it worked. */
export function copyPageLink(): void {
  const failed = () => toast({ title: 'The link could not be copied', tone: 'error' });
  // No clipboard on a page served over plain http (a LAN address) or in some webviews.
  if (!navigator.clipboard) {
    failed();
    return;
  }
  void navigator.clipboard
    .writeText(window.location.href)
    .then(() => toast({ title: 'Link copied', tone: 'success' }))
    .catch(failed);
}

/**
 * What a phone shows on a desktop-only feature (`desktopOnlyFeatureAt`, #2100): the feature's icon,
 * one sentence, and the page's link to open it on a computer. Its own page never mounts.
 */
export function DesktopOnlyGate({ feature }: { feature: DesktopOnlyFeature }) {
  const { label, icon: Icon } = feature;
  // The phone's top bar names the feature, as its page would have.
  useRegisterShellTitle(label);
  return (
    <div className="flex min-h-0 flex-1 items-center justify-center" data-desktop-only-gate="">
      <EmptyState
        icon={<Icon size={32} strokeWidth={1.5} aria-hidden="true" />}
        title={desktopOnlyMessage(label)}
        action={
          <Button variant="secondary" onClick={copyPageLink}>
            <Link2 size={16} aria-hidden="true" />
            Copy link
          </Button>
        }
      />
    </div>
  );
}
