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
import { getApiUrl } from '@/lib/config';
import { termLocalName } from '@/lib/ontology-create';
import { forgetVersion } from '@/lib/ontology-edit';
import { ontologyApiQuery } from '@/lib/ontology-query';
import { authFetch } from '@/stores/auth';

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
      const route = kind === 'class' ? 'entity' : 'relationship';
      const res = await authFetch(`${getApiUrl()}/api/ontology/${route}${ontologyApiQuery()}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: name.trim(), description: description.trim() || null, ontology }),
      });
      if (!res.ok) {
        const payload = await res.json().catch(() => ({}));
        throw new Error(typeof payload?.detail === 'string' ? payload.detail : t('failedStatus', { kind, status: res.status }));
      }
      // Its answer names no version (#2200): the next change names none.
      forgetVersion(ontology);
      toast.success(t('added', { kind }), t('addedName', { name: name.trim() }));
      onCreated();
    } catch (err) {
      setError(err instanceof Error ? err.message : t('failed', { kind }));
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
