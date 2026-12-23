/** Platform Settings › Language: its calls (`/api/languages`), and the catalogs of the page. */
import { fittingTexts, flattenMessages, type MessageTree } from '@/i18n/overlay';
import { CATALOG_LANGUAGES, DEFAULT_LOCALE, type Language } from '@/i18n/config';
import { msg, TextError } from '@/i18n/message';
import { authFetch } from '@/stores/auth';
import { readApiError } from '../lib/page-helpers';
import type { TextChange, TextSources } from './texts-model';

/** The catalogs, as files of their own: only this page downloads them whole. */
async function readCatalogs(): Promise<Record<string, Map<string, string>>> {
  const catalogs = await Promise.all(
    CATALOG_LANGUAGES.map(async ({ code }) => {
      const file = (await import(`../../../../messages/${code}.json`)) as { default: MessageTree };
      return [code, flattenMessages(file.default)] as const;
    }),
  );
  const english = new Map(catalogs).get(DEFAULT_LOCALE) ?? new Map<string, string>();
  // A text Nexus leaves aside for the English is not translated.
  return Object.fromEntries(catalogs.map(([code, texts]) => [code, fittingTexts(english, texts, code)]));
}

async function readJson<T>(path: string): Promise<T> {
  const response = await authFetch(path);
  if (!response.ok) throw new TextError(await readApiError(response, msg('settings.platform.language.loadFailed')));
  return (await response.json()) as T;
}

/** Every text of Nexus, in every language it has. */
export async function readTexts(): Promise<TextSources> {
  const [catalogs, { languages }] = await Promise.all([
    readCatalogs(),
    readJson<{ languages: (Language & { revision: string | null })[] }>('/api/languages'),
  ]);
  const saved = await Promise.all(
    languages.map(async ({ code, revision }) => {
      if (!revision) return [code, {}] as const;
      const { texts } = await readJson<{ texts: Record<string, string> }>(
        `/api/languages/${encodeURIComponent(code)}/texts`,
      );
      return [code, texts] as const;
    }),
  );
  return { languages, catalogs, saved: Object.fromEntries(saved) };
}

async function write(path: string, method: 'POST' | 'PUT' | 'PATCH' | 'DELETE', body?: unknown): Promise<Response> {
  return authFetch(path, {
    method,
    ...(body === undefined ? {} : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
  });
}

/** Save the changes, all or none. Throws a `TextError`. */
export async function saveTexts(changes: readonly TextChange[]): Promise<void> {
  const response = await write('/api/languages/texts', 'PUT', { changes });
  if (!response.ok) throw new TextError(await readApiError(response, msg('settings.platform.language.saveFailed')));
}

/** Add a language, active at once. Throws a `TextError`. */
export async function addLanguage(code: string, name: string): Promise<void> {
  const response = await write('/api/languages', 'POST', { code, name });
  if (response.ok) return;
  if (response.status === 409) throw new TextError(msg('settings.platform.language.dialog.exists'));
  throw new TextError(await readApiError(response, msg('settings.platform.language.dialog.failed')));
}

/** Rename an added language. Throws a `TextError`. */
export async function renameLanguage(code: string, name: string): Promise<void> {
  const response = await write(`/api/languages/${encodeURIComponent(code)}`, 'PATCH', { name });
  if (!response.ok) throw new TextError(await readApiError(response, msg('settings.platform.language.renameFailed')));
}

/** Remove an added language, its translations with it. Throws a `TextError`. */
export async function removeLanguage(code: string): Promise<void> {
  const response = await write(`/api/languages/${encodeURIComponent(code)}`, 'DELETE');
  if (!response.ok) throw new TextError(await readApiError(response, msg('settings.platform.language.removeFailed')));
}
