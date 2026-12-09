import type { LucideIcon } from 'lucide-react';
import { User, Palette, Key, Shield, Bell, Laptop, KeyRound } from 'lucide-react';

export type AccountSettingsNavItem = {
  href: string;
  label: string;
  icon: LucideIcon;
  /** When false, keep the route but hide the item from account nav. */
  enabled?: boolean;
  /** Listed only when the platform offers this feature (the probe of its API). */
  feature?: 'notifications' | 'machines' | 'logins';
};

export const accountSettingsNav: AccountSettingsNavItem[] = [
  { href: '/account/profile', label: 'Profile', icon: User },
  { href: '/account/appearance', label: 'Appearance', icon: Palette },
  // Deactivated (not implemented yet):
  { href: '/account/api-keys', label: 'API Keys', icon: Key, enabled: false },
  { href: '/account/security', label: 'Security', icon: Shield, enabled: false },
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
  return accountSettingsNav.filter(
    (item) => item.enabled !== false && (item.feature === undefined || offered[item.feature])
  );
}

/** The items listed before any feature is known. */
export const accountSettingsNavVisible = accountSettingsNavFor();
