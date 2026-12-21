'use client';

import { Link2, type LucideIcon } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, useText, type Message } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { toast } from '@/components/ui/toast';
import { useRegisterShellTitle } from './shell-title';
import { useNavText, type DesktopOnlyFeature } from './nav-registry';

/**
 * The sentence the gate says (decision D1 of #2094); a page a phone only reads says `edit`.
 * `target` is the feature's name, or what is read (`this deck`), in the page's language.
 */
export function desktopOnlyMessage(target: string, verb: 'use' | 'edit' = 'use'): Message {
  return msg(`shell.desktopOnly.${verb}`, { target });
}

/** Copies the page's link, to open it on a computer; a toast says whether it worked. */
export function copyPageLink(): void {
  const failed = () => toast({ title: msg('shell.desktopOnly.copyFailed'), tone: 'error' });
  // No clipboard on a page served over plain http (a LAN address) or in some webviews.
  if (!navigator.clipboard) {
    failed();
    return;
  }
  void navigator.clipboard
    .writeText(window.location.href)
    .then(() => toast({ title: msg('shell.desktopOnly.linkCopied'), tone: 'success' }))
    .catch(failed);
}

/**
 * What a phone shows on a desktop-only feature (`desktopOnlyFeatureAt`, #2100): the feature's icon,
 * one sentence, and the page's link to open it on a computer. Its own page never mounts.
 */
export function DesktopOnlyGate({
  feature,
}: {
  /** A feature of the navigation, or what a settings level names itself (already translated). */
  feature: DesktopOnlyFeature | { label: string; icon: LucideIcon };
}) {
  const t = useTranslations('shell.desktopOnly');
  const text = useText();
  const navText = useNavText();
  const label = 'label' in feature ? feature.label : navText.label(feature.id);
  const Icon = feature.icon;
  // The phone's top bar names the feature, as its page would have.
  useRegisterShellTitle(label);
  return (
    <div className="flex min-h-0 flex-1 items-center justify-center" data-desktop-only-gate="">
      <EmptyState
        icon={<Icon size={32} strokeWidth={1.5} aria-hidden="true" />}
        title={text(desktopOnlyMessage(label))}
        action={
          <Button variant="secondary" onClick={copyPageLink}>
            <Link2 size={16} aria-hidden="true" />
            {t('copyLink')}
          </Button>
        }
      />
    </div>
  );
}
