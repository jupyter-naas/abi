'use client';

/**
 * File › New Class / New Object Property (#1718): saved into the open ontology, one created
 * in this workspace (`POST /entity`, `/relationship` with `ontology`: its IRI). A module
 * ontology is read-only, so the menu never opens this for one.
 */
import { useId, useState } from 'react';
import { Loader2, Plus } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Input, Textarea } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { toast } from '@/components/ui/toast';
import { UserError, useText } from '@/i18n/message';
import { termLocalName } from '@/lib/ontology-create';
import { addTerm } from '@/lib/ontology-edit';

export type NewTermKind = 'class' | 'property';

export function NewTermDialog({
  kind,
  ontology,
  onClose,
  onCreated,
}: {
  kind: NewTermKind;
  /** The created ontology's IRI (its path in the list). */
  ontology: string;
  onClose: () => void;
  onCreated: () => void;
}) {
  const t = useTranslations('ontology.newTermDialog');
  const tc = useTranslations('common');
  const text = useText();
  const ids = useId();
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const local = termLocalName(name, kind);

  const submit = async () => {
    if (!local || saving) return;
    setSaving(true);
    setError(null);
    try {
      // Named from the version the page read, and the next change names the one it made (#2200).
      await addTerm(ontology, kind, name.trim(), description.trim() || null);
      toast.success(t('added', { kind }), t('addedName', { name: name.trim() }));
      onCreated();
    } catch (err) {
      setError(err instanceof UserError ? text(err.text) : err instanceof Error ? err.message : t('failed', { kind }));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog
      title={t('title', { kind })}
      description={t('savedInto', { name: ontology.split('/').pop() ?? ontology })}
      onClose={onClose}
      onSubmit={() => void submit()}
      dismissible={!saving}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={saving}>{tc('cancel')}</Button>
          <Button onClick={() => void submit()} disabled={!local || saving}>
            {saving ? <Loader2 size={14} className="animate-spin" aria-hidden="true" /> : <Plus size={14} aria-hidden="true" />}
            {t('add', { kind })}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field
          label={tc('label')}
          htmlFor={`${ids}-name`}
          hint={local ? t('iriEnds', { local }) : t('startWithLetter')}
        >
          <Input id={`${ids}-name`} data-autofocus="" value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Field label={t('definition')} htmlFor={`${ids}-description`} hint={t('optionalHint')}>
          <Textarea id={`${ids}-description`} rows={3} value={description} onChange={(e) => setDescription(e.target.value)} />
        </Field>
        {error && <Notice tone="error">{error}</Notice>}
      </div>
    </Dialog>
  );
}
