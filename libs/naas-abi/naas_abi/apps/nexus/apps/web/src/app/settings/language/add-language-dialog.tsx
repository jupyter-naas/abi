'use client';

import { useState } from 'react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Input } from '@/components/ui/input';
import { isLanguageCode } from '@/i18n/config';
import { failureText, msg, useText, type Text } from '@/i18n/message';
import { addLanguage } from './languages-api';
import { canonicalCode, ownName } from './texts-model';

/** A new language: its code, then its own name, which follows the code until it is typed. */
export function AddLanguageDialog({ onClose, onAdded }: { onClose: () => void; onAdded: (code: string) => void }) {
  const t = useTranslations('settings.platform.language.dialog');
  const tc = useTranslations('common');
  const text = useText();
  const [code, setCode] = useState('');
  const [typedName, setTypedName] = useState<string | null>(null);
  const [error, setError] = useState<{ field: 'code' | 'form'; text: Text } | null>(null);
  const [saving, setSaving] = useState(false);

  const canonical = canonicalCode(code);
  const name = typedName ?? (canonical ? ownName(canonical) : '');
  const complete = code.trim() !== '' && name.trim() !== '';

  const add = async () => {
    if (!complete || saving) return;
    if (!canonical || !isLanguageCode(canonical)) {
      setError({ field: 'code', text: msg('settings.platform.language.dialog.invalidCode') });
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await addLanguage(canonical, name.trim());
      onAdded(canonical);
    } catch (reason) {
      setError({ field: 'form', text: failureText(reason, msg('settings.platform.language.dialog.failed')) });
      setSaving(false);
    }
  };

  return (
    <Dialog
      title={t('title')}
      description={t('description')}
      size="sm"
      onClose={onClose}
      dismissible={!saving}
      data-dialog="add-language"
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={saving}>
            {tc('cancel')}
          </Button>
          <Button type="submit" form="add-language" disabled={!complete || saving} data-action="add">
            {tc('add')}
          </Button>
        </>
      }
    >
      <form
        id="add-language"
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          void add();
        }}
      >
        <Field label={t('code')} hint={t('codeHint')} error={error ? text(error.text) : undefined} htmlFor="language-code">
          <Input
            id="language-code"
            data-autofocus=""
            value={code}
            maxLength={16}
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
            aria-invalid={error?.field === 'code' || undefined}
            onChange={(event) => {
              setCode(event.target.value);
              setError(null);
            }}
          />
        </Field>
        <Field label={t('name')} hint={t('nameHint')} htmlFor="language-name">
          <Input
            id="language-name"
            value={name}
            lang={canonical ?? undefined}
            maxLength={64}
            autoComplete="off"
            onChange={(event) => setTypedName(event.target.value)}
          />
        </Field>
      </form>
    </Dialog>
  );
}
