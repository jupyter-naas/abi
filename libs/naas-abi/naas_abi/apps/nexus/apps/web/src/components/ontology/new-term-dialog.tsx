'use client';

/**
 * File › New Class / New Object Property (#1718): saved into the open ontology, one created
 * in this workspace (`POST /entity`, `/relationship` with `ontology`: its IRI). A module
 * ontology is read-only, so the menu never opens this for one.
 */
import { useId, useState } from 'react';
import { Loader2, Plus } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Input, Textarea } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { toast } from '@/components/ui/toast';
import { getApiUrl } from '@/lib/config';
import { termLocalName } from '@/lib/ontology-create';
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
  const ids = useId();
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const noun = kind === 'class' ? 'class' : 'object property';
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
        throw new Error(typeof payload?.detail === 'string' ? payload.detail : `Failed to add the ${noun} (${res.status}).`);
      }
      toast.success(kind === 'class' ? 'Class added' : 'Object property added', `"${name.trim()}"`);
      onCreated();
    } catch (err) {
      setError(err instanceof Error ? err.message : `Failed to add the ${noun}.`);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog
      title={kind === 'class' ? 'New class' : 'New object property'}
      description={`Saved into ${ontology.split('/').pop()}.`}
      onClose={onClose}
      onSubmit={() => void submit()}
      dismissible={!saving}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={saving}>Cancel</Button>
          <Button onClick={() => void submit()} disabled={!local || saving}>
            {saving ? <Loader2 size={14} className="animate-spin" aria-hidden="true" /> : <Plus size={14} aria-hidden="true" />}
            Add {noun}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field
          label="Label"
          htmlFor={`${ids}-name`}
          hint={local ? `IRI ends with /${local}` : 'Start with a letter.'}
        >
          <Input id={`${ids}-name`} data-autofocus="" value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Field label="Definition" htmlFor={`${ids}-description`} hint="Optional.">
          <Textarea id={`${ids}-description`} rows={3} value={description} onChange={(e) => setDescription(e.target.value)} />
        </Field>
        {error && <Notice tone="error">{error}</Notice>}
      </div>
    </Dialog>
  );
}
