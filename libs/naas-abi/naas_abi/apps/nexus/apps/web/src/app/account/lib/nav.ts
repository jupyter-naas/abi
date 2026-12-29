import type { LucideIcon } from 'lucide-react';
import { User, Palette, Key, BarChart3, GraphStar } from 'lucide-react';

/** An account page; its name is `shell.accountNav.<id>` (the settings levels show it on every settings page). */
export type AccountSection = 'profile' | 'appearance' | 'apiKeys' | 'usage' | 'myGraphs';

export type AccountSettingsNavItem = {
  href: string;
  label: string;
  icon: LucideIcon;
};

export const ACCOUNT_SECTIONS: readonly { id: AccountSection; href: string; icon: LucideIcon }[] = [
  { id: 'profile', href: '/account/profile', icon: User },
  { id: 'appearance', href: '/account/appearance', icon: Palette },
  { id: 'apiKeys', href: '/account/api-keys', icon: Key },
  { id: 'usage', href: '/account/usage', icon: BarChart3 },
  { id: 'myGraphs', href: '/account/my-graphs', icon: GraphStar },
];

/** The account's pages, named in the page's language by `label` (`useTranslations('shell.accountNav')`). */
export function accountSettingsNav(label: (id: AccountSection) => string): AccountSettingsNavItem[] {
  return ACCOUNT_SECTIONS.map(({ id, href, icon }) => ({ href, icon, label: label(id) }));
}
