'use client';

/**
 * "New ontology" (#1718): label, a PascalCase name suggested from it (the IRI's last
 * segment, `<namespace><Name>`), a description, and who else reads it (the Access section,
 * read only: its own workspace edits it). A name taken or refused is said on the name, a
 * target refused under Access.
 */
import { useId, useState } from 'react';
import { Loader2, Plus } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { errorText, msg, useText } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Input, Textarea } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import {
  ResourceAccessPicker,
  useAccessOptions,
  type AccessTarget,
} from '@/components/resource-access/access-picker';
import { offeredTargets } from '@/components/resource-access/access-picker-model';
import { getApiUrl } from '@/lib/config';
import {
  ONTOLOGY_ACCESS_LEVELS,
  createErrorOf,
  ontologyNameError,
  suggestOntologyName,
} from '@/lib/ontology-create';
import { authFetch } from '@/stores/auth';

export type CreatedOntology = { iri: string; name: string; label: string; path: string };

export function NewOntologyDialog({
  workspaceId,
  onClose,
  onCreated,
}: {
  workspaceId: string;
  onClose: () => void;
  onCreated: (created: CreatedOntology) => void;
}) {
  const t = useTranslations('ontology.newOntologyDialog');
  const tc = useTranslations('common');
  const text = useText();
  const ids = useId();
  const [label, setLabel] = useState('');
  const [name, setName] = useState('');
  // Until the name is typed, it follows the label.
  const [nameTouched, setNameTouched] = useState(false);
  const [description, setDescription] = useState('');
  const [access, setAccess] = useState<AccessTarget[]>([]);
  const [saving, setSaving] = useState(false);
  const [nameError, setNameError] = useState<string | null>(null);
  const [accessError, setAccessError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const { options, loading } = useAccessOptions(workspaceId, 'ontologies');

  const shownName = nameTouched ? name : suggestOntologyName(label);
  const localError = shownName ? text(ontologyNameError(shownName)) : null;
  const canSubmit = Boolean(label.trim() && shownName && !localError && !saving);

  const submit = async () => {
    if (!canSubmit) return;
    setSaving(true);
    setNameError(null);
    setAccessError(null);
    setFormError(null);
    try {
      const targets = offeredTargets(access, options, ONTOLOGY_ACCESS_LEVELS);
      const res = await authFetch(
        `${getApiUrl()}/api/ontology/ontologies?${new URLSearchParams({ workspace_id: workspaceId })}`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            name: shownName,
            label: label.trim(),
            description: description.trim() || null,
            access: targets,
          }),
        },
      );
      if (!res.ok) {
        const payload = await res.json().catch(() => ({}));
        const said = createErrorOf(res.status, payload?.detail, targets.length > 0);
        const shown = text(said.message);
        if (said.field === 'name') setNameError(shown);
        else if (said.field === 'access') setAccessError(shown);
        else setFormError(shown);
        return;
      }
      onCreated((await res.json()) as CreatedOntology);
    } catch (error) {
      setFormError(text(errorText(error, msg('ontology.newOntologyDialog.failed'))));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog
      title={t('title')}
      description={t('description')}
      size="lg"
      onClose={onClose}
      onSubmit={() => void submit()}
      dismissible={!saving}
      data-new-ontology=""
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={saving}>{tc('cancel')}</Button>
          <Button onClick={() => void submit()} disabled={!canSubmit}>
            {saving ? <Loader2 size={14} className="animate-spin" aria-hidden="true" /> : <Plus size={14} aria-hidden="true" />}
            {t('create')}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label={tc('label')} htmlFor={`${ids}-label`}>
          <Input
            id={`${ids}-label`}
            data-autofocus=""
            value={label}
            placeholder={t('labelPlaceholder')}
            onChange={(e) => {
              setLabel(e.target.value);
              setNameError(null);
            }}
          />
        </Field>
        <Field
          label={tc('name')}
          htmlFor={`${ids}-name`}
          error={nameError || localError}
          hint={t('nameHint')}
        >
          <Input
            id={`${ids}-name`}
            value={shownName}
            placeholder={t('namePlaceholder')}
            aria-invalid={nameError || localError ? true : undefined}
            onChange={(e) => {
              setNameTouched(true);
              setName(e.target.value);
              setNameError(null);
            }}
          />
        </Field>
        <Field label={tc('description')} htmlFor={`${ids}-description`} hint={t('optionalHint')}>
          <Textarea
            id={`${ids}-description`}
            rows={3}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
          />
        </Field>
        <ResourceAccessPicker
          options={options}
          loading={loading}
          value={access}
          onChange={(next) => {
            setAccess(next);
            setAccessError(null);
          }}
          levels={ONTOLOGY_ACCESS_LEVELS}
          noun="ontology"
          disabled={saving}
        />
        {accessError && <Notice tone="error">{accessError}</Notice>}
        {formError && <Notice tone="error">{formError}</Notice>}
      </div>
    </Dialog>
  );
}
