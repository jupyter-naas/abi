import type { LucideIcon } from 'lucide-react';
import { User, Palette, Key, Bell, Laptop, KeyRound, BarChart3 } from 'lucide-react';

export type AccountSettingsNavItem = {
  href: string;
  label: string;
  icon: LucideIcon;
  /** Listed only when the platform offers this feature (the probe of its API). */
  feature?: 'notifications' | 'machines' | 'logins';
};

export const accountSettingsNav: AccountSettingsNavItem[] = [
  { href: '/account/profile', label: 'Profile', icon: User },
  { href: '/account/appearance', label: 'Appearance', icon: Palette },
  { href: '/account/api-keys', label: 'API Keys', icon: Key },
  { href: '/account/usage', label: 'Usage', icon: BarChart3 },
  { href: '/account/notifications', label: 'Notifications', icon: Bell, feature: 'notifications' },
  { href: '/account/machines', label: 'Machines', icon: Laptop, feature: 'machines' },
  { href: '/account/logins', label: 'Logins', icon: KeyRound, feature: 'logins' },
];

/** The items listed, given the features the platform offers. */
export function accountSettingsNavFor({
  notifications = false,
  machines = false,
  logins = false,
}: { notifications?: boolean; machines?: boolean; logins?: boolean } = {}): AccountSettingsNavItem[] {
  const offered = { notifications, machines, logins };
  return accountSettingsNav.filter((item) => item.feature === undefined || offered[item.feature]);
}

/** The items listed before any feature is known. */
export const accountSettingsNavVisible = accountSettingsNavFor();
