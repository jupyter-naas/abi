import { testTranslator } from '@/i18n/testing';
import type { PlatformNavText } from './nav';

/** The Platform column's names in English, as a page under the English catalog shows them. */
const t = testTranslator('en');
export const EN_PLATFORM_NAV_TEXT: PlatformNavText = {
  group: (key) => t(`settings.platform.nav.groups.${key}`),
  item: (key) => t(`settings.platform.nav.items.${key}`),
};
