'use client';

import { useState } from 'react';
import { useLocale, useTranslations } from 'next-intl';
import { LanguageFieldCard } from '@/components/settings/language-field-card';
import { toast } from '@/components/ui/toast';
import { isPseudoLocale, PSEUDO_ENABLED, PSEUDO_LOCALE, PSEUDO_RTL_LOCALE, type RenderLocale } from '@/i18n/config';
import { writeLanguageChoice } from '@/i18n/locale-cookies';
import { msg } from '@/i18n/message';
import { reloadInNewLanguage } from '@/i18n/reload';
import { authFetch, useAuthStore } from '@/stores/auth';

/**
 * The person's own language (D5, #2186), beside the theme, in the same select as the workspace's and
 * the organization's Language field: Not set (the default), or a language. When set it wins over the workspace's and the
 * organization's. The choice is saved to the account (it follows the person on every device), and
 * in the `nexus-language` cookie so the server renders the first paint in it; once the API
 * answered OK the page reloads, so every label is in the new language. In development the two
 * pseudo-languages are offered too (cookie only, never saved).
 */
export function LanguageCard({ pseudoEnabled = PSEUDO_ENABLED }: { pseudoEnabled?: boolean }) {
  const t = useTranslations('account.appearance.language');
  const locale = useLocale();
  const [pending, setPending] = useState(false);
  // During a view ("View as") the page shows the person: their account is the one that answers.
  const view = useAuthStore((s) => s.view);
  const account = useAuthStore((s) => (s.view ? s.viewer : s.user)?.language);
  const selected: RenderLocale | null = isPseudoLocale(locale) ? locale : account || null;

  const choose = async (code: RenderLocale | null) => {
    if (code === selected || pending) return;
    setPending(true);
    // A pseudo-language is a browser's own, and a view is read-only: neither is saved.
    if (isPseudoLocale(code) || view) {
      writeLanguageChoice(code);
      reloadInNewLanguage({ scopeChanged: false });
      return;
    }
    if (await saveToAccount(code)) {
      // The cookie first, so the account's new language is the cookie's already when the store
      // learns it (LocaleSync has nothing to mirror), then the reload.
      writeLanguageChoice(code);
      const { user, setUser } = useAuthStore.getState();
      if (user) setUser({ ...user, language: code });
      reloadInNewLanguage({ scopeChanged: false });
      return;
    }
    toast.error(msg('account.appearance.language.saveFailed'));
    setPending(false);
  };

  return (
    <LanguageFieldCard
      id="account-language"
      title={t('title')}
      label={t('title')}
      description={t('description')}
      hint={t('hint')}
      value={selected ?? ''}
      // A choice applies at once (this page has no Save button), then the page reloads.
      onChange={(value) => void choose(value || null)}
      notSetLabel={t('notSet')}
      extraOptions={
        pseudoEnabled
          ? [
              { value: PSEUDO_LOCALE, name: t('pseudo') },
              { value: PSEUDO_RTL_LOCALE, name: t('pseudoRtl') },
            ]
          : []
      }
      disabled={pending}
    />
  );
}

/** Keep the choice on the account ('' is Not set); true when the API answered OK. */
async function saveToAccount(code: string | null): Promise<boolean> {
  try {
    const response = await authFetch('/api/auth/me', {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ language: code ?? '' }),
    });
    return response.ok;
  } catch {
    return false;
  }
}
