'use client';

import { useEffect, useState } from 'react';
import { createTranslator } from 'next-intl';
import { DEFAULT_LOCALE, LANGUAGE_COOKIE, isLocale, type Locale } from '@/i18n/config';
import type { CatalogMessages } from '@/i18n/messages';
import { localeDirection } from '@/i18n/direction';
import { negotiateLocale } from '@/i18n/resolve';

/**
 * The root layout failed: this page replaces it, outside every provider. Its words come from the
 * catalog of the person's language (their choice, else the browser's), loaded on demand: an error
 * page must not put the whole catalog in every page's JavaScript. Until it is read (or if it cannot
 * be), the page shows the error and an icon-only retry.
 */
function pageLocale(): Locale {
  const choice = document.cookie
    .split(';')
    .map((part) => part.trim())
    .find((part) => part.startsWith(`${LANGUAGE_COOKIE}=`))
    ?.slice(LANGUAGE_COOKIE.length + 1);
  if (isLocale(choice)) return choice;
  return negotiateLocale(navigator.languages?.join(',') || navigator.language) ?? DEFAULT_LOCALE;
}

export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  const [words, setWords] = useState<{ title: string; retry: string } | null>(null);
  // The page's language and direction (#2241), once known: the title and the button are in it.
  const [page, setPage] = useState<{ lang: string; dir: 'ltr' | 'rtl' } | null>(null);

  useEffect(() => {
    const locale = pageLocale();
    setPage({ lang: locale, dir: localeDirection(locale) });
    import(`../../messages/${locale}.json`)
      .then((module: { default: CatalogMessages }) => {
        const t = createTranslator({ locale, messages: module.default, namespace: 'ui.globalError' });
        setWords({ title: t('title'), retry: t('retry') });
      })
      .catch(() => setWords(null));
  }, []);

  return (
    <html lang={page?.lang} dir={page?.dir}>
      <body style={{ backgroundColor: '#1a1a2e', margin: 0 }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', height: '100vh', padding: 32 }}>
          <div style={{ maxWidth: 600, textAlign: 'center' }}>
            {words && <h2 style={{ color: '#ff6b6b', fontSize: 24, fontWeight: 'bold', marginBottom: 16 }}>{words.title}</h2>}
            <div dir="ltr" style={{ backgroundColor: '#16213e', border: '1px solid #e94560', borderRadius: 8, padding: 16, textAlign: 'start', marginBottom: 16 }}>
              <p style={{ color: '#ff6b6b', fontSize: 14 }}>{error.message}</p>
              <pre style={{ color: '#a8a8a8', fontSize: 11, whiteSpace: 'pre-wrap' }}>{error.stack}</pre>
            </div>
            <button
              onClick={reset}
              aria-label={words?.retry}
              style={{ backgroundColor: '#e94560', color: 'white', border: 'none', borderRadius: 6, padding: '8px 20px', fontSize: 14, cursor: 'pointer' }}
            >
              {words?.retry ?? '↻'}
            </button>
          </div>
        </div>
      </body>
    </html>
  );
}
