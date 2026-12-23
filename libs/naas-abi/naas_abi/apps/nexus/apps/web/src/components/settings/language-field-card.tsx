'use client';

import { Languages } from 'lucide-react';
import { useLocale } from 'next-intl';
import { Card } from '@/components/ui/card';
import { DEFAULT_LOCALE } from '@/i18n/config';
import { useLanguages } from '@/i18n/languages';
// The settings field styles, so the card looks the same on Account › Appearance as on the settings pages.
import '@/app/organizations/[orgId]/settings/components/org-settings-components.css';

/**
 * The Language field of a settings page (#2186): a Card with one select, each language by its own
 * name, those an administrator added included (#2193). Workspace › General passes `notSetLabel` (Not set: its organization's applies);
 * Organization › General passes none (an organization always has a language); Account › Appearance
 * passes it too, with the pseudo-language in development (`extraOptions`). The page decides what a
 * change does: the field only edits a value ('' for Not set).
 *
 * Whoever chose a language they do not read must find the way back: each choice is in its own
 * language, and the title says "Language" in English too, whatever the page's.
 */
export function LanguageFieldCard({
  id,
  title,
  label,
  hint,
  value,
  onChange,
  notSetLabel,
  description,
  extraOptions = [],
  disabled = false,
}: {
  id: string;
  title: string;
  label: string;
  hint: string;
  value: string;
  onChange: (value: string) => void;
  notSetLabel?: string;
  /** A line under the title. */
  description?: string;
  /** Choices after the languages (the pseudo-language in development). */
  extraOptions?: readonly { value: string; name: string }[];
  disabled?: boolean;
}) {
  const languages = useLanguages();
  const inEnglish = useLocale().startsWith(DEFAULT_LOCALE);
  return (
    <Card
      title={
        <span className="flex items-center gap-2">
          <Languages size={16} className="text-muted-foreground" />
          {title}
          {inEnglish ? null : (
            <span lang={DEFAULT_LOCALE} className="font-normal text-muted-foreground">
              Language
            </span>
          )}
        </span>
      }
      description={description}
    >
      <div className="org-settings-field">
        <label className="org-settings-field-label" htmlFor={id}>
          {label}
        </label>
        <select
          id={id}
          value={value}
          disabled={disabled}
          onChange={(event) => onChange(event.target.value)}
          className="org-settings-input"
        >
          {notSetLabel ? <option value="">{notSetLabel}</option> : null}
          {languages.map(({ code, name }) => (
            <option key={code} value={code} lang={code}>
              {name}
            </option>
          ))}
          {extraOptions.map(({ value: extra, name }) => (
            <option key={extra} value={extra}>
              {name}
            </option>
          ))}
        </select>
        <p className="org-settings-field-hint">{hint}</p>
      </div>
    </Card>
  );
}
