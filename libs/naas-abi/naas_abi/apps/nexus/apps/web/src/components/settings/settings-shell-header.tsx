'use client';

import { useEffect } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { ArrowLeft, HelpCircle, LogOut, Settings } from 'lucide-react';
import { getWorkspacePath } from '@/components/shell/sidebar/utils';
import { DesktopOnlyGate } from '@/components/shell/desktop-only-gate';
import { useAuthStore } from '@/stores/auth';
import { useWorkspaceStore } from '@/stores/workspace';
import type { SettingsTab } from './settings-levels';
import { getWorkspaceHomePath } from '@/lib/feature-access';
import { SettingsLayoutRoot, useWorkspaceReturnPath, type SettingsBrand } from './settings-shell';

// Open layers that take Esc for themselves: dialogs, menus, listboxes, popovers.
const OPEN_LAYER =
  '[role="dialog"][data-state="open"], [role="alertdialog"][data-state="open"], dialog[open], ' +
  '[role="menu"], [role="listbox"], [data-radix-popper-content-wrapper]';

const EDITABLE = 'input, textarea, select, [contenteditable]:not([contenteditable="false"])';

/**
 * Whether Esc leaves settings: not when something already handled it, when the
 * caller is typing in a field, or when a dialog, menu or popover is open.
 */
export function escapeLeavesSettings(event: KeyboardEvent, doc: Document = document): boolean {
  if (event.key !== 'Escape' || event.defaultPrevented) return false;
  const target = event.target;
  if (target instanceof Element && target.closest(EDITABLE)) return false;
  return !doc.querySelector(OPEN_LAYER);
}

export function SettingsShellHeader({
  detailTitle,
  tabs = [],
  tabsPending = false,
  onBack,
  backAriaLabel,
}: {
  /** The page's title on a phone, where the column is a screen of its own. */
  detailTitle?: string | null;
  /** The levels the caller opens (`useSettingsTabs`), under the title; none on a phone's page. */
  tabs?: SettingsTab[];
  /** The levels are still read: the tab bar is held, empty, so the header keeps its height (#2067). */
  tabsPending?: boolean;
  onBack: () => void;
  backAriaLabel: string;
}) {
  const router = useRouter();
  const logout = useAuthStore((s) => s.logout);
  const helpHref = getWorkspacePath(useWorkspaceStore((s) => s.currentWorkspaceId), '/help');

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (!escapeLeavesSettings(event)) return;
      event.preventDefault();
      onBack();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [onBack]);

  return (
    <>
      <header className="org-settings-layout-header">
        <div className="org-settings-layout-header-inner">
          <button
            type="button"
            onClick={onBack}
            className="org-settings-back-button"
            aria-label={backAriaLabel}
          >
            <ArrowLeft size={20} />
          </button>
          <div className="org-settings-layout-header-meta">
            <Settings size={16} className="org-settings-layout-header-icon" />
            <h1 className="org-settings-layout-header-title">{detailTitle ?? 'Settings'}</h1>
          </div>
          {/* The session's actions, at every level (a phone shows their icons alone). */}
          <div className="settings-header-actions">
            <Link href={helpHref} className="settings-header-action" aria-label="Help">
              <HelpCircle size={16} />
              <span className="settings-header-action-label">Help</span>
            </Link>
            <button
              type="button"
              onClick={() => {
                logout();
                router.push('/auth/login');
              }}
              className="settings-header-action settings-header-logout"
              aria-label="Log out"
            >
              <LogOut size={16} />
              <span className="settings-header-action-label">Log out</span>
            </button>
          </div>
        </div>
      </header>
      {tabs.length === 0 && tabsPending && (
        <nav className="settings-tabs" aria-label="Settings levels" aria-busy="true">
          {/* A tab's height, nothing to read: the bar the tabs take once read. */}
          <span className="settings-tab settings-tab-placeholder" aria-hidden="true">
            &nbsp;
          </span>
        </nav>
      )}
      {tabs.length > 0 && (
        <nav className="settings-tabs" aria-label="Settings levels">
          {tabs.map((tab) => (
            <Link
              key={tab.id}
              href={tab.href}
              title={tab.name ? `${tab.label}: ${tab.name}` : tab.label}
              aria-current={tab.active ? 'true' : undefined}
              className={tab.active ? 'settings-tab settings-tab-active' : 'settings-tab'}
            >
              {tab.label}
              {tab.name && <span className="settings-tab-name">{tab.name}</span>}
            </Link>
          ))}
        </nav>
      )}
    </>
  );
}

/**
 * A settings level a phone does not open (D3 of #2094: Account alone): the header, to go back
 * to the workspace, then the desktop-only gate naming the level ("Workspace settings"). A
 * layout returns it before mounting its own reads.
 */
export function SettingsDesktopOnly({ label, brand }: { label: string; brand?: SettingsBrand | null }) {
  const router = useRouter();
  const workspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const workspaceHref = useWorkspaceReturnPath(workspaceId ? getWorkspaceHomePath(workspaceId) : '/', workspaceId);
  return (
    <SettingsLayoutRoot brand={brand}>
      <div className="org-settings-layout-left">
        <SettingsShellHeader onBack={() => router.push(workspaceHref)} backAriaLabel="Back to workspace" />
        <DesktopOnlyGate feature={{ label, icon: Settings }} />
      </div>
    </SettingsLayoutRoot>
  );
}
