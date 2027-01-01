'use client';

import { usePathname, useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { Dialog } from '@/components/ui/dialog';
import { useFeatureEntryPath } from '@/hooks/use-feature-entry-path';
import { settingsLevelReturnPath } from '@/lib/settings-scope-path';
import { mayLeave } from '@/lib/leave-guard';
import { useWorkspaceStore } from '@/stores/workspace';
import { shellTokens } from '../tokens';
import { navHomePath, useNavText, type NavFeature } from '../nav-registry';
import { mobileNavTarget } from './mobile-nav-target';
import { usePhoneNavEntries } from './use-phone-nav-entries';

interface MobileMoreSheetProps {
  open: boolean;
  onClose: () => void;
}

/** The phone's More sheet: the registry's features a phone opens that are not bottom bar tabs. */
export function MobileMoreSheet({ open, onClose }: MobileMoreSheetProps) {
  const tc = useTranslations('common');
  const navText = useNavText();
  const router = useRouter();
  const pathname = usePathname() ?? '';
  const currentWorkspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const setActivePanelSection = useWorkspaceStore((s) => s.setActivePanelSection);
  const items = usePhoneNavEntries('phone-more');
  const featureEntryPath = useFeatureEntryPath();

  if (!open) return null;

  const handleItem = (item: NavFeature) => {
    onClose();
    mayLeave(() => goToItem(item));
  };

  const goToItem = (item: NavFeature) => {
    if (item.id === 'settings') {
      // On a phone, Settings is Account (#2094, D3): its last page in this tab, else its list.
      router.push(settingsLevelReturnPath('account') ?? '/account');
      return;
    }
    setActivePanelSection(item.id === 'home' ? null : item.id);
    // Its last page in this tab, else its top; its top when it is already shown.
    router.push(mobileNavTarget(navHomePath(item, currentWorkspaceId), pathname, featureEntryPath));
  };

  return (
    // data-org-branded: the dialog is a portal, outside the shell, where the radius token lives.
    <Dialog title={tc('more')} size="lg" flush onClose={onClose} data-org-branded="true">
      {/* Five across on a phone in landscape, which is wide and short: the sheet is a centered
          card there (the kit's sheet is below 768 px), wide enough (`lg`) for five labels. */}
      <div className="grid grid-cols-3 gap-1 overflow-y-auto px-3 pb-4 sm:grid-cols-5">
        {items.map((item) => (
          <button
            key={item.id}
            type="button"
            onClick={() => handleItem(item)}
            className="flex flex-col items-center gap-1.5 px-2 py-3 text-muted-foreground transition-colors hover:text-workspace-accent"
          >
            <span className="flex h-10 w-10 items-center justify-center">
              <item.icon size={18} />
            </span>
            <span className={shellTokens.mobile.moreSheet.gridLabel}>{navText.label(item.id)}</span>
          </button>
        ))}
      </div>
    </Dialog>
  );
}
