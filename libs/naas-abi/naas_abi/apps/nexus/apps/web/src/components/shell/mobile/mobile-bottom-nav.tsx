'use client';

import { MoreHorizontal } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { usePathname, useRouter } from 'next/navigation';
import { cn } from '@/lib/utils';
import { mayLeave } from '@/lib/leave-guard';
import { useFeatureEntryPath } from '@/hooks/use-feature-entry-path';
import { useWorkspaceStore } from '@/stores/workspace';
import { isNavFeaturePath, navHomePath, useNavText, type NavFeature } from '../nav-registry';
import { mobileNavTarget } from './mobile-nav-target';
import { usePhoneNavEntries } from './use-phone-nav-entries';
import { PHONE_BOTTOM_INSET } from './safe-area';

const TAB_CLASS =
  'mobile-bottom-nav-tab flex min-h-[52px] flex-1 flex-col items-center justify-center gap-1 py-2 text-sm font-medium transition-colors';

interface MobileBottomNavProps {
  moreOpen: boolean;
  onMoreToggle: () => void;
}

/** The phone's bottom bar: the registry's tabs (`phone: 'tab'`), in its order, then More. */
export function MobileBottomNav({ moreOpen, onMoreToggle }: MobileBottomNavProps) {
  const t = useTranslations('shell.mobile');
  const tc = useTranslations('common');
  const navText = useNavText();
  const router = useRouter();
  const pathname = usePathname() ?? '';
  const currentWorkspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const setActivePanelSection = useWorkspaceStore((s) => s.setActivePanelSection);
  const setActiveConversation = useWorkspaceStore((s) => s.setActiveConversation);
  const setMobilePendingChatSlug = useWorkspaceStore((s) => s.setMobilePendingChatSlug);
  const featureEntryPath = useFeatureEntryPath();
  const tabs = usePhoneNavEntries('phone-tabs');

  const handleTab = (tab: NavFeature) => mayLeave(() => goToTab(tab));

  const goToTab = (tab: NavFeature) => {
    if (moreOpen) onMoreToggle();
    if (tab.id === 'chat') {
      // The list, unless the page Chat was left on is a thread.
      setActiveConversation(null);
      setMobilePendingChatSlug(null);
    }
    setActivePanelSection(tab.id);
    // The feature's last page in this tab, else its top; its top when it is already shown.
    router.push(mobileNavTarget(navHomePath(tab, currentWorkspaceId), pathname, featureEntryPath));
  };

  return (
    <nav
      className="flex flex-shrink-0 items-stretch border-t border-border/60 bg-background/95 backdrop-blur supports-[backdrop-filter]:bg-background/80"
      style={PHONE_BOTTOM_INSET}
      aria-label={t('primaryNav')}
      data-mobile-bottom-nav=""
    >
      {tabs.map((tab) => {
        const active = !moreOpen && isNavFeaturePath(tab, pathname, currentWorkspaceId);
        return (
          <button
            key={tab.id}
            type="button"
            onClick={() => handleTab(tab)}
            className={cn(TAB_CLASS, active ? 'text-workspace-accent' : 'text-muted-foreground')}
            aria-current={active ? 'page' : undefined}
          >
            <tab.icon size={20} />
            <span>{navText.label(tab.id)}</span>
          </button>
        );
      })}
      <button
        type="button"
        onClick={onMoreToggle}
        className={cn(TAB_CLASS, moreOpen ? 'text-workspace-accent' : 'text-muted-foreground')}
        aria-expanded={moreOpen}
      >
        <MoreHorizontal size={20} />
        <span>{tc('more')}</span>
      </button>
    </nav>
  );
}
