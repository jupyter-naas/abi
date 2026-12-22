'use client';

/**
 * An ontology made or imported in this workspace, edited on its Details tab (#2199): its label
 * and description (Save in the page heading), and Delete, which asks for its name first and
 * takes it from every workspace it was given to.
 */
import { useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Loader2, Trash2 } from 'lucide-react';
import { useText } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { toast } from '@/components/ui/toast';
import { deleteOntology, failureText, ontologyChanges, updateOntology } from '@/lib/ontology-edit';
import { useOntologyStore } from '@/stores/ontology';

const refreshOntologies = () =>
  useOntologyStore.setState((state) => ({ graphRefreshTrigger: state.graphRefreshTrigger + 1 }));

export type OntologyForm = { label: string; description: string };

export type OntologyEditor = {
  form: OntologyForm;
  set: (change: Partial<OntologyForm>) => void;
  dirty: boolean;
  saving: boolean;
  save: () => Promise<void>;
};

/** The Details form of an editable ontology (``path`` null: read-only, no form). */
export function useOntologyEditor(
  path: string | null,
  current: { label: string; description?: string | null },
): OntologyEditor | null {
  const t = useTranslations('ontology.edit');
  const text = useText();
  const [form, setForm] = useState<OntologyForm>({ label: current.label, description: current.description || '' });
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    setForm({ label: current.label, description: current.description || '' });
  }, [path, current.label, current.description]);
  if (!path) return null;
  const changes = ontologyChanges(current, form);
  return {
    form,
    set: (change) => setForm((before) => ({ ...before, ...change })),
    dirty: changes !== null && form.label.trim() !== '',
    saving,
    save: async () => {
      if (!changes || !form.label.trim() || saving) return;
      setSaving(true);
      try {
        await updateOntology(path, changes);
        toast.success(t('saved'), form.label.trim());
        refreshOntologies();
      } catch (error) {
        toast.error(t('saveFailed'), text(failureText(error) ?? t('saveFailed')));
      } finally {
        setSaving(false);
      }
    },
  };
}

/** Save, in the page heading of the Details tab. */
export function OntologySaveButton({ editor }: { editor: OntologyEditor }) {
  const tc = useTranslations('common');
  const t = useTranslations('ontology.edit');
  return (
    <button
      type="button"
      className="org-settings-primary-button shrink-0"
      data-action="save-ontology"
      disabled={!editor.dirty || editor.saving}
      title={editor.form.label.trim() ? undefined : t('labelRequired')}
      onClick={() => void editor.save()}
    >
      {editor.saving ? <Loader2 size={14} className="animate-spin" aria-hidden="true" /> : null}
      {tc('save')}
    </button>
  );
}

/** The last card of the Details tab: delete the ontology, after its name is typed. */
export function DeleteOntologyCard({ path, name, onDeleted }: { path: string; name: string; onDeleted: () => void }) {
  const t = useTranslations('ontology.edit');
  const text = useText();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const confirm = async () => {
    setBusy(true);
    setError(null);
    try {
      await deleteOntology(path);
      toast.success(t('ontologyDeleted'), name);
      setOpen(false);
      refreshOntologies();
      onDeleted();
    } catch (err) {
      setError(text(failureText(err) ?? t('deleteFailed')));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Card title={t('deleteOntology')} description={t('deleteOntologyHint')}>
      <Button variant="destructive" size="sm" onClick={() => { setError(null); setOpen(true); }} data-action="delete-ontology">
        <Trash2 size={14} aria-hidden="true" />
        {t('deleteOntology')}
      </Button>
      <ConfirmDialog
        open={open}
        title={t('deleteOntologyTitle', { name })}
        description={t('deleteOntologyDescription', { name })}
        confirmText={name}
        busy={busy}
        error={error}
        onConfirm={() => void confirm()}
        onCancel={() => setOpen(false)}
      />
    </Card>
  );
}
