'use client';

import { createPortal } from 'react-dom';
import { X } from 'lucide-react';
import { usePathname, useRouter } from 'next/navigation';
import { useEffect, useState } from 'react';
import { cn } from '@/lib/utils';
import { useFeatures } from '@/hooks/use-feature';
import { useFeatureEntryPath } from '@/hooks/use-feature-entry-path';
import { settingsLevelReturnPath } from '@/lib/settings-scope-path';
import { useWorkspaceStore } from '@/stores/workspace';
import { getWorkspacePath } from '../sidebar/utils';
import { shellTokens } from '../tokens';
import { navEntries, type NavFeature } from '../nav-registry';
import { mobileNavTarget } from './mobile-nav-target';
import { PHONE_SHEET_INSETS } from './safe-area';

/** On a phone, Settings is Account (#2094, D3): its last page in this tab, else its list. */
const PHONE_SETTINGS_HOME = '/account';

interface MobileMoreSheetProps {
  open: boolean;
  onClose: () => void;
}

/** The phone's More sheet: the registry's features a phone opens that are not bottom bar tabs. */
export function MobileMoreSheet({ open, onClose }: MobileMoreSheetProps) {
  const [mounted, setMounted] = useState(false);
  const router = useRouter();
  const pathname = usePathname() ?? '';
  const currentWorkspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const setActivePanelSection = useWorkspaceStore((s) => s.setActivePanelSection);
  const items = navEntries('phone-more', useFeatures());
  const featureEntryPath = useFeatureEntryPath();

  useEffect(() => setMounted(true), []);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!mounted || !open) return null;

  const handleItem = (item: NavFeature) => {
    setActivePanelSection(item.id === 'home' || item.id === 'settings' ? null : item.id);
    // A feature: its last page in this tab, else its top; its top when it is already shown.
    router.push(
      item.id === 'settings'
        ? settingsLevelReturnPath('account') ?? PHONE_SETTINGS_HOME
        : mobileNavTarget(getWorkspacePath(currentWorkspaceId, item.home ?? item.href), pathname, featureEntryPath)
    );
    onClose();
  };

  return createPortal(
    // data-org-branded: the portal escapes the shell, where the radius token lives.
    <div
      className="fixed inset-0 z-[300]"
      role="dialog"
      aria-modal="true"
      aria-label="More"
      data-org-branded="true"
    >
      <button
        type="button"
        className="absolute inset-0 bg-black/40"
        aria-label="Close"
        onClick={onClose}
      />
      <div
        className={cn(
          'absolute inset-x-0 bottom-0 max-h-[85dvh] overflow-y-auto border border-border/60 bg-background shadow-xl',
          'animate-in slide-in-from-bottom duration-200'
        )}
        style={PHONE_SHEET_INSETS}
      >
        <div className="flex items-center justify-between px-4 pt-3 pb-2">
          <span className="text-sm font-semibold">More</span>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
            aria-label="Close more menu"
          >
            <X size={18} />
          </button>
        </div>
        {/* Five across on a phone in landscape, which is wide and short. */}
        <div className="grid grid-cols-3 gap-1 px-3 pb-4 sm:grid-cols-5">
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
              <span className={shellTokens.mobile.moreSheet.gridLabel}>{item.label}</span>
            </button>
          ))}
        </div>
      </div>
    </div>,
    document.body
  );
}
