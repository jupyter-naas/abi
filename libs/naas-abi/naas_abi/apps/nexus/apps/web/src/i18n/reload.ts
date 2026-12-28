import { navigation } from '@/lib/view-model';
import { markLanguageSaved } from './locale-cookies';

/**
 * After a language was saved (the person's, a workspace's, an organization's) and the API said OK:
 * reload the platform, so every label, title and format is in the new language (#2186, D4). When
 * a workspace's or an organization's language changed (`scopeChanged`), the save is noted first, so
 * the server renders the reloaded page from the new language and not from a minute-old copy of
 * the old one. The person's own language is a cookie, never cached: nothing to note.
 */
export function reloadInNewLanguage({ scopeChanged }: { scopeChanged: boolean }): void {
  if (scopeChanged) markLanguageSaved();
  navigation.reload();
}
