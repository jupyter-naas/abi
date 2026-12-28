import type { LucideIcon } from 'lucide-react';
import { User, Palette, Key, Bell, Laptop, KeyRound, BarChart3 } from 'lucide-react';

/** An account page; its name is `shell.accountNav.<id>` (the settings levels show it on every settings page). */
export type AccountSection = 'profile' | 'appearance' | 'apiKeys' | 'usage' | AccountFeature;

/** A page listed only when the platform offers its feature (the probe of its API). */
export type AccountFeature = 'notifications' | 'machines' | 'logins';

export type AccountSettingsNavItem = {
  href: string;
  label: string;
  icon: LucideIcon;
};

export const ACCOUNT_SECTIONS: readonly {
  id: AccountSection;
  href: string;
  icon: LucideIcon;
  feature?: AccountFeature;
}[] = [
  { id: 'profile', href: '/account/profile', icon: User },
  { id: 'appearance', href: '/account/appearance', icon: Palette },
  { id: 'apiKeys', href: '/account/api-keys', icon: Key },
  { id: 'usage', href: '/account/usage', icon: BarChart3 },
  { id: 'notifications', href: '/account/notifications', icon: Bell, feature: 'notifications' },
  { id: 'machines', href: '/account/machines', icon: Laptop, feature: 'machines' },
  { id: 'logins', href: '/account/logins', icon: KeyRound, feature: 'logins' },
];

/**
 * The account's pages, named in the page's language by `label` (`useTranslations('shell.accountNav')`):
 * those of the features the platform offers, none before they are known.
 */
export function accountSettingsNav(
  label: (id: AccountSection) => string,
  offered: Partial<Record<AccountFeature, boolean>> = {},
): AccountSettingsNavItem[] {
  return ACCOUNT_SECTIONS.filter(({ feature }) => feature === undefined || offered[feature] === true).map(
    ({ id, href, icon }) => ({ href, icon, label: label(id) }),
  );
}
