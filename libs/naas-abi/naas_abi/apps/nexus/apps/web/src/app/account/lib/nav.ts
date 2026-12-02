import type { LucideIcon } from 'lucide-react';
import { User, Palette, Key, Shield, Bell } from 'lucide-react';

export type AccountSettingsNavItem = {
  href: string;
  label: string;
  icon: LucideIcon;
  /** When false, keep the route but hide the item from account nav. */
  enabled?: boolean;
  /** Listed only when the platform offers this feature (the probe of its API). */
  feature?: 'notifications';
};

export const accountSettingsNav: AccountSettingsNavItem[] = [
  { href: '/account/profile', label: 'Profile', icon: User },
  { href: '/account/appearance', label: 'Appearance', icon: Palette },
  // Deactivated (not implemented yet):
  { href: '/account/api-keys', label: 'API Keys', icon: Key, enabled: false },
  { href: '/account/security', label: 'Security', icon: Shield, enabled: false },
  { href: '/account/notifications', label: 'Notifications', icon: Bell, feature: 'notifications' },
];

/** The items listed, given the features the platform offers. */
export function accountSettingsNavFor({ notifications = false }: { notifications?: boolean } = {}): AccountSettingsNavItem[] {
  return accountSettingsNav.filter(
    (item) => item.enabled !== false && (item.feature !== 'notifications' || notifications)
  );
}

/** The items listed before any feature is known. */
export const accountSettingsNavVisible = accountSettingsNavFor();
