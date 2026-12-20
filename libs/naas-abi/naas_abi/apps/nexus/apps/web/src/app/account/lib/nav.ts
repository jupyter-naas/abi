import type { LucideIcon } from 'lucide-react';
import { User, Palette, Key, BarChart3 } from 'lucide-react';

export type AccountSettingsNavItem = {
  href: string;
  label: string;
  icon: LucideIcon;
};

export const accountSettingsNav: AccountSettingsNavItem[] = [
  { href: '/account/profile', label: 'Profile', icon: User },
  { href: '/account/appearance', label: 'Appearance', icon: Palette },
  { href: '/account/api-keys', label: 'API Keys', icon: Key },
  { href: '/account/usage', label: 'Usage', icon: BarChart3 },
];
