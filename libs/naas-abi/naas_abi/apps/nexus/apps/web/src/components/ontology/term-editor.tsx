'use client';

/**
 * A term's page, editable (#2199): when the term is declared in an ontology made or imported in
 * this workspace that the caller may change, its label, definition, parents, and a property's
 * domain and range are fields, Save writes what changed, and Delete asks first, naming the
 * terms the deletion takes something from. A module's term, or one given to read, stays
 * read-only.
 */
import { useEffect, useMemo, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { Loader2, Trash2, X } from 'lucide-react';
import { failureText, msg, useText } from '@/i18n/message';
import { SuggestInput } from '@/components/access/policies/suggest-input';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { toast } from '@/components/ui/toast';
import type { DictionaryTerm } from '@/lib/ontology-dictionary-tree';
import {
  deleteTerm,
  editableSource,
  isPropertyTerm,
  termChanges,
  termDraft,
  termDraftError,
  termReferences,
  typedIri,
  updateTerm,
  type TermDraft,
  type TermReference,
} from '@/lib/ontology-edit';
import { termPageReturnRoute } from '@/lib/ontology-page';
import { refreshOntologies, useOntologyStore } from '@/stores/ontology';
import { useWorkspaceStore } from '@/stores/workspace';
import { useOntologyInventory } from './use-ontology-inventory';

/** The ontology ``term`` is changed in here, or null (read-only). */
export function useEditableSource(term: DictionaryTerm | undefined): string | null {
  const workspaceId = useWorkspaceStore((state) => state.currentWorkspaceId);
  const revision = useOntologyStore((state) => state.graphRefreshTrigger);
  // The list is read only for a term the page may edit (not in the sidebar's panel).
  const { inventory } = useOntologyInventory(term ? workspaceId : null, revision);
  return term ? editableSource(term, inventory?.meta) : null;
}

export type TermEditor = {
  ontology: string;
  draft: TermDraft;
  set: (change: Partial<TermDraft>) => void;
  dirty: boolean;
  saving: boolean;
  save: () => Promise<void>;
};

/** The form of an editable term: its draft, and Save. */
export function useTermEditor(term: DictionaryTerm | undefined, ontology: string | null): TermEditor | null {
  const t = useTranslations('ontology.edit');
  const text = useText();
  const initial = useMemo(() => (term ? termDraft(term) : null), [term]);
  const [draft, setDraft] = useState<TermDraft | null>(initial);
  const [saving, setSaving] = useState(false);
  useEffect(() => setDraft(initial), [initial]);
  if (!term || !ontology || !initial || !draft) return null;
  const changes = termChanges(initial, draft, term.type);
  const invalid = termDraftError(draft);
  return {
    ontology,
    draft,
    set: (change) => setDraft((current) => (current ? { ...current, ...change } : current)),
    dirty: changes !== null && invalid === null,
    saving,
    save: async () => {
      if (!changes || invalid || saving) return;
      setSaving(true);
      try {
        const { changed } = await updateTerm(ontology, term.id, changes);
        // A value from another ontology stays there: nothing of this one changed.
        if (changed) toast.success(t('saved'), draft.label.trim());
        else toast({ tone: 'info', title: t('nothingChanged'), detail: t('nothingChangedDetail') });
        refreshOntologies();
      } catch (error) {
        toast.error(t('saveFailed'), text(failureText(error, msg('ontology.edit.saveFailed'))));
      } finally {
        setSaving(false);
      }
    },
  };
}

/** Save and Delete, in the term's header. */
export function TermEditorActions({ editor, term }: { editor: TermEditor; term: DictionaryTerm }) {
  const tc = useTranslations('common');
  const t = useTranslations('ontology.edit');
  const [deleting, setDeleting] = useState(false);
  return (
    <>
      <Button variant="secondary" size="sm" onClick={() => setDeleting(true)} disabled={editor.saving} data-action="delete-term">
        <Trash2 size={14} aria-hidden="true" />
        {tc('delete')}
      </Button>
      <button
        type="button"
        className="org-settings-primary-button"
        data-action="save-term"
        disabled={!editor.dirty || editor.saving}
        title={editor.draft.label.trim() ? undefined : t('labelRequired')}
        onClick={() => void editor.save()}
      >
        {editor.saving ? <Loader2 size={14} className="animate-spin" aria-hidden="true" /> : null}
        {tc('save')}
      </button>
      {deleting && <DeleteTermDialog term={term} ontology={editor.ontology} onClose={() => setDeleting(false)} />}
    </>
  );
}

function DeleteTermDialog({ term, ontology, onClose }: { term: DictionaryTerm; ontology: string; onClose: () => void }) {
  const t = useTranslations('ontology.edit');
  const text = useText();
  const router = useRouter();
  const query = useSearchParams()?.toString() || '';
  const [references, setReferences] = useState<TermReference[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const ontologyName = term.sources?.find((source) => source.path === ontology)?.name || ontology;

  useEffect(() => {
    let cancelled = false;
    termReferences(ontology, term.id)
      .then((found) => { if (!cancelled) setReferences(found); })
      .catch((err) => { if (!cancelled) setError(text(failureText(err, msg('ontology.edit.referencesFailed')))); });
    return () => { cancelled = true; };
  }, [ontology, term.id, t, text]);

  const confirm = async () => {
    setBusy(true);
    setError(null);
    try {
      await deleteTerm(ontology, term.id);
      toast.success(t('termDeleted'), term.name);
      refreshOntologies();
      onClose();
      router.push(`?${termPageReturnRoute(query)}`, { scroll: false });
    } catch (err) {
      setError(text(failureText(err, msg('ontology.edit.deleteFailed'))));
      setBusy(false);
    }
  };

  return (
    <ConfirmDialog
      open
      title={t('deleteTermTitle', { name: term.name })}
      description={t('deleteTermDescription', { name: term.name, ontology: ontologyName })}
      busy={busy || references === null}
      error={error}
      onConfirm={() => void confirm()}
      onCancel={onClose}
    >
      {references === null && !error ? (
        <p role="status" className="mt-3 text-sm text-muted-foreground">{t('referencesLoading')}</p>
      ) : references?.length ? (
        <div className="mt-3 text-sm" data-term-references="">
          <p className="text-muted-foreground">{t('deleteTermReferences', { count: references.length })}</p>
          <ul className="mt-2 max-h-48 list-disc space-y-0.5 overflow-y-auto pl-5">
            {references.map((reference) => <li key={reference.iri} title={reference.iri}>{reference.label}</li>)}
          </ul>
        </div>
      ) : null}
    </ConfirmDialog>
  );
}

/** A term's named links (parents, a domain, a range): removable chips, and a field that adds
 *  a term of ``options`` by name, or an IRI typed in full. */
export function TermLinksField({
  id,
  label,
  values,
  options,
  names,
  exclude,
  onChange,
}: {
  id: string;
  label: string;
  values: string[];
  options: DictionaryTerm[];
  /** A name for each IRI shown, else its local name. */
  names: Map<string, string>;
  /** An IRI that cannot be picked (the term itself). */
  exclude?: string;
  onChange: (values: string[]) => void;
}) {
  const t = useTranslations('ontology.edit');
  const [typed, setTyped] = useState('');
  const nameOf = (iri: string) => names.get(iri) || iri.split(/[#/]/).pop() || iri;
  const needle = typed.trim().toLowerCase();
  const suggestions = needle
    ? options
      .filter((option) => option.id !== exclude && !values.includes(option.id)
        && (option.name.toLowerCase().includes(needle) || option.id.toLowerCase().includes(needle)))
      .slice(0, 8)
      .map((option) => ({ id: option.id, value: option.name, detail: option.id }))
    : [];
  const add = (iri: string | null) => {
    if (!iri || iri === exclude || values.includes(iri)) return;
    onChange([...values, iri]);
    setTyped('');
  };
  return (
    <div className="account-profile-field access-policy-description-field" data-term-links={id}>
      <span className="account-profile-field-label" id={`${id}-label`}>{label}</span>
      <div className="flex flex-col gap-2" aria-labelledby={`${id}-label`}>
        {values.length > 0 && (
          <ul className="m-0 flex list-none flex-wrap gap-1.5 p-0">
            {values.map((iri) => (
              <li key={iri} className="inline-flex items-center gap-1 rounded-full border bg-muted/30 py-0.5 pl-2.5 pr-1 text-xs" title={iri}>
                {nameOf(iri)}
                <button
                  type="button"
                  className="rounded-full p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground"
                  aria-label={t('removeLink', { name: nameOf(iri) })}
                  onClick={() => onChange(values.filter((value) => value !== iri))}
                >
                  <X size={11} aria-hidden="true" />
                </button>
              </li>
            ))}
          </ul>
        )}
        <SuggestInput
          label={t('addLink', { field: label })}
          placeholder={t('addLinkPlaceholder')}
          value={typed}
          onChange={setTyped}
          suggestions={suggestions}
          onPick={(suggestion) => add(suggestion.id ?? null)}
          onSubmit={(value) => add(typedIri(value))}
        />
      </div>
    </div>
  );
}

/** The kinds of term each link of ``type`` names: a class's parents and a property's domain
 *  and range are classes; a property's parents are properties of its kind. */
export function linkOptions(terms: DictionaryTerm[], type: DictionaryTerm['type']) {
  const classes = terms.filter((term) => term.type === 'entity' && !term.referenced);
  return {
    parents: type === 'entity' ? classes : terms.filter((term) => term.type === type && !term.referenced),
    classes: isPropertyTerm(type) ? classes : [],
  };
}
