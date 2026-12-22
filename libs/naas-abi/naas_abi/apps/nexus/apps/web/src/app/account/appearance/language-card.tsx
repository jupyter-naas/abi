'use client';

import { useState } from 'react';
import { useLocale, useTranslations } from 'next-intl';
import { Check, Languages, Minus } from 'lucide-react';
import { Card } from '@/components/ui/card';
import { toast } from '@/components/ui/toast';
import { LANGUAGES, PSEUDO_ENABLED, PSEUDO_LOCALE, isLocale, type RenderLocale } from '@/i18n/config';
import { writeLanguageChoice } from '@/i18n/locale-cookies';
import { msg } from '@/i18n/message';
import { reloadInNewLanguage } from '@/i18n/reload';
import { authFetch, useAuthStore } from '@/stores/auth';

/** A choice: a language, or null for Not set (the workspace's language, then the organization's). */
type Choice = { code: RenderLocale | null; name: string };

/**
 * The person's own language (D5, #2186), beside the theme and built like it: Not set (the default),
 * or a language, the one in use selected. When set it wins over the workspace's and the
 * organization's. The choice is saved to the account (it follows the person on every device), and
 * in the `nexus-language` cookie so the server renders the first paint in it; once the API
 * answered OK the page reloads, so every label is in the new language. In development the
 * pseudo-language is offered too (cookie only, never saved).
 */
export function LanguageCard({ pseudoEnabled = PSEUDO_ENABLED }: { pseudoEnabled?: boolean }) {
  const t = useTranslations('account.appearance.language');
  const locale = useLocale();
  const [pending, setPending] = useState(false);
  // During a view ("View as") the page shows the person: their account is the one that answers.
  const view = useAuthStore((s) => s.view);
  const account = useAuthStore((s) => (s.view ? s.viewer : s.user)?.language);
  const selected: RenderLocale | null = locale === PSEUDO_LOCALE ? PSEUDO_LOCALE : isLocale(account) ? account : null;
  const choices: Choice[] = [
    { code: null, name: t('notSet') },
    ...LANGUAGES,
    ...(pseudoEnabled ? [{ code: PSEUDO_LOCALE, name: t('pseudo') } as Choice] : []),
  ];

  const choose = async (code: RenderLocale | null) => {
    if (code === selected || pending) return;
    setPending(true);
    // The pseudo-language is a browser's own, and a view is read-only: neither is saved.
    if ((code !== null && !isLocale(code)) || view) {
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
    <Card
      title={
        <span className="flex items-center gap-2">
          <Languages size={16} className="text-muted-foreground" />
          {t('title')}
        </span>
      }
      description={t('description')}
      bodyClassName="space-y-4 p-4"
    >
      <div className="account-appearance-theme-grid" role="radiogroup" aria-label={t('title')} aria-busy={pending}>
        {choices.map((choice) => {
          const isSelected = choice.code === selected;
          return (
            <button
              key={choice.code ?? 'none'}
              type="button"
              role="radio"
              aria-checked={isSelected}
              disabled={pending}
              lang={choice.code ?? undefined}
              data-language={choice.code ?? 'none'}
              onClick={() => void choose(choice.code)}
              className={
                isSelected
                  ? 'account-appearance-theme-option account-appearance-theme-option-selected'
                  : 'account-appearance-theme-option'
              }
            >
              {isSelected && (
                <div className="account-appearance-theme-option-check">
                  <Check size={16} />
                </div>
              )}
              <div className="account-appearance-theme-option-icon account-appearance-language-code" aria-hidden="true">
                {choice.code ? choice.code.slice(0, 2).toUpperCase() : <Minus size={16} />}
              </div>
              <div className="account-appearance-theme-option-text">
                <p className="account-appearance-theme-option-name">{choice.name}</p>
              </div>
            </button>
          );
        })}
      </div>
      <p className="account-appearance-hint-text">{t('hint')}</p>
    </Card>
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
