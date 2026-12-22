'use client';

import { useEffect, useRef, useState, type ReactNode } from 'react';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { ChevronDown, ChevronRight, type LucideIcon } from 'lucide-react';
import { applyBrandColorVariables, brandColorVariables } from '@/lib/color';
import { keptBrandColors, rememberBrandColors } from '@/lib/brand-color-cache';
import { useDevRouteWarmup } from '@/hooks/use-dev-route-warmup';
import { workspaceReturnPath } from '@/lib/workspace-return-path';
import { useHoverTip } from '@/components/ui/hover-tip';
import { PHONE_BOTTOM_INSET, PHONE_SIDE_INSETS } from '@/components/shell/mobile/safe-area';
import { useSettingsScrollMemory } from './settings-scroll-memory';
import './settings-shell.css';

export type SettingsBrand = { primary: string | null; accent: string | null };

/**
 * Root of the settings shells (Organization Settings, Platform Settings).
 *
 * Colours: the workspace shell writes the last workspace's theme onto <html>, so
 * each settings area sets its own. With a `brand` (an organization's colours)
 * every colour token takes them; without one, the platform defaults apply.
 * They go on this root (first paint) and on <html> while it is mounted, so
 * dropdown menus, popovers and dialogs rendered in portals match; leaving the
 * settings restores the previous values.
 *
 * Safe areas: the page runs under the notch and the home indicator (`viewport-fit=cover`),
 * so the root pads its sides and its bottom, as the workspace shell does; the header pads
 * the top. Off a phone the insets are 0.
 *
 * Scroll: each page's offset is kept by path (`useSettingsScrollMemory`), so a page
 * opened again from the column, another level or back/forward is where it was left.
 */
export function SettingsLayoutRoot({
  brand,
  brandPending = false,
  borderRadius,
  className,
  children,
}: {
  /** Organization colours; omit for the platform defaults. */
  brand?: SettingsBrand | null;
  /** The organization's colours are not known yet: keep the ones this page last showed, never Nexus green. */
  brandPending?: boolean;
  /** Corner radius in px (organization branding). */
  borderRadius?: string;
  className?: string;
  children: React.ReactNode;
}) {
  const pathname = usePathname();
  const brandPrimary = brand?.primary ?? null;
  const brandAccent = brand?.accent ?? null;
  const kept = brandPending ? keptBrandColors(pathname ?? '') : null;
  const brandVariables = brandPending
    ? (kept ?? {})
    : brand
      ? brandColorVariables(brandPrimary, brandAccent)
      : {};
  const usesPlatformColors = !brandPending && Object.keys(brandVariables).length === 0;
  const rootRef = useRef<HTMLDivElement>(null);
  useSettingsScrollMemory(rootRef, pathname);

  useEffect(() => {
    // Still reading: leave the boot sheet and the last colours in place.
    if (brandPending) return;
    const variables = brandColorVariables(brandPrimary, brandAccent);
    // Kept for the next hard refresh of this page (none: the platform's colors, forgotten).
    rememberBrandColors(window.location.pathname, variables);
    return applyBrandColorVariables(document.documentElement.style, variables);
  }, [brandPending, brandPrimary, brandAccent]);
  const style = {
    ...PHONE_SIDE_INSETS,
    ...PHONE_BOTTOM_INSET,
    ...(borderRadius !== undefined ? { '--org-border-radius': `${borderRadius}px` } : {}),
    ...brandVariables,
  } as React.CSSProperties;
  return (
    <div
      ref={rootRef}
      className={[
        'org-settings-layout-root',
        usesPlatformColors && 'settings-layout-root-platform-colors',
        className,
      ]
        .filter(Boolean)
        .join(' ')}
      data-org-settings-root=""
      data-org-branded="true"
      style={style}
    >
      {children}
    </div>
  );
}

/** One entry of the settings nav; the chevron marks the mobile list. */
export function SettingsNavItem({
  href,
  label,
  icon: Icon,
  active,
  chevron = false,
  badge,
  badgeTitle,
  description,
  subgroup,
}: {
  href: string;
  label: string;
  icon: LucideIcon;
  active: boolean;
  chevron?: boolean;
  /** A count that wants attention (failed runs), after the label. */
  badge?: string | null;
  badgeTitle?: string;
  /** What the page is for: its hover tip, with the label (none on a phone's list). */
  description?: string;
  /** A sub-group under the link (Access › Features: the Features pages): its fold toggle, at the
   *  row's right so the row keeps its look, and what it unfolds. */
  subgroup?: { open: boolean; onToggle: () => void; label: string; children: ReactNode };
}) {
  const t = useTranslations('access.kit.levels');
  const router = useRouter();
  // The dock's tip: the page's name and what it is for.
  const hover = useHoverTip({ title: label, description, disabled: chevron });
  // On intent only (#1609): a long column must not warm every page it lists.
  const prefetch = () => router.prefetch(href);
  return (
    <li className={subgroup ? 'settings-nav-item-with-subgroup' : undefined}>
      <Link
        ref={hover.ref}
        href={href}
        prefetch={false}
        {...hover.anchorProps}
        onMouseEnter={() => {
          prefetch();
          hover.anchorProps.onMouseEnter();
        }}
        onFocus={() => {
          prefetch();
          hover.anchorProps.onFocus();
        }}
        onTouchStart={prefetch}
        className={active ? 'org-settings-nav-item org-settings-nav-item-active' : 'org-settings-nav-item'}
        aria-current={active ? 'page' : undefined}
      >
        <Icon size={18} />
        <span className="org-settings-nav-item-label">{label}</span>
        {badge && (
          <span className="settings-nav-item-badge" title={badgeTitle}>
            {badge}
          </span>
        )}
        {chevron && <ChevronRight size={18} className="org-settings-nav-item-chevron" />}
      </Link>
      {subgroup && (
        <button
          type="button"
          className="settings-nav-subgroup-toggle"
          aria-expanded={subgroup.open}
          aria-label={t('subgroupToggle', { open: String(subgroup.open), label: subgroup.label })}
          data-action="subgroup"
          onClick={subgroup.onToggle}
        >
          {subgroup.open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
        </button>
      )}
      {subgroup?.open && <div className="settings-nav-subgroup">{subgroup.children}</div>}
      {hover.tip}
    </li>
  );
}

/**
 * Where a settings page's back button leads: the last workspace page the user
 * was on (else ``fallback``). The page is prefetched (and compiled ahead by
 * ``next dev``) as soon as settings opens, so going back is immediate.
 */
export function useWorkspaceReturnPath(fallback: string, workspaceId?: string | null): string {
  const router = useRouter();
  // Read after mount: the remembered page lives in sessionStorage (client only).
  const [href, setHref] = useState(fallback);
  useEffect(() => {
    setHref(workspaceReturnPath(fallback, workspaceId));
  }, [fallback, workspaceId]);
  useEffect(() => {
    router.prefetch(href);
  }, [router, href]);
  useDevRouteWarmup([href]);
  return href;
}
