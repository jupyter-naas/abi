'use client';

import { useTransition } from 'react';
import { useLocale, useTranslations } from 'next-intl';
import { Check, Languages } from 'lucide-react';
import { Card } from '@/components/ui/card';
import { toast } from '@/components/ui/toast';
import { LANGUAGES, PSEUDO_ENABLED, PSEUDO_LOCALE, isLocale, type RenderLocale } from '@/i18n/config';
import { writeLanguageChoice } from '@/i18n/locale-cookies';
import { msg } from '@/i18n/message';

type Choice = { code: RenderLocale; name: string };

/**
 * The language of Nexus for this person (D5), beside the theme and built like it: a choice per
 * language, the one in use selected, applied at once. The choice is saved to the account (it
 * follows the person on every device) and in the `nexus-language` cookie, so the server renders
 * the next first paint in it; `LocaleSync` re-renders the page in the new language without a
 * reload. In development the pseudo-language is offered too (cookie only, never saved).
 */
export function LanguageCard({ pseudoEnabled = PSEUDO_ENABLED }: { pseudoEnabled?: boolean }) {
  const t = useTranslations('account.appearance.language');
  const locale = useLocale();
  const [pending, startTransition] = useTransition();
  const choices: Choice[] = [
    ...LANGUAGES,
    ...(pseudoEnabled ? [{ code: PSEUDO_LOCALE, name: t('pseudo') } as Choice] : []),
  ];

  const choose = (code: RenderLocale) => {
    if (code === locale) return;
    startTransition(() => {
      writeLanguageChoice(code);
    });
    if (!isLocale(code)) return;
    void saveToAccount(code);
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
          const isSelected = choice.code === locale;
          return (
            <button
              key={choice.code}
              type="button"
              role="radio"
              aria-checked={isSelected}
              lang={choice.code}
              data-language={choice.code}
              onClick={() => choose(choice.code)}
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
                {choice.code.slice(0, 2).toUpperCase()}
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

/**
 * Keep the choice on the account; the page already shows it (the cookie). Not during a view ("View
 * as"): the account the API answers then is the person's, and the view is read-only.
 */
async function saveToAccount(code: string): Promise<void> {
  // Loaded when a choice is saved, as Profile does: the page needs nothing of it to show.
  const { authFetch, useAuthStore } = await import('@/stores/auth');
  if (useAuthStore.getState().view) return;
  try {
    const response = await authFetch('/api/auth/me', {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ language: code }),
    });
    if (!response.ok) throw new Error(String(response.status));
    const { user, setUser } = useAuthStore.getState();
    if (user) setUser({ ...user, language: code });
  } catch {
    toast.error(msg('account.appearance.language.saveFailed'));
  }
}
