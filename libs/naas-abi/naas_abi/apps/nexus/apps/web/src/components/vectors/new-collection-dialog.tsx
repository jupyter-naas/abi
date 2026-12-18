'use client';

/**
 * New collection: a name, its embedding model (the registry's, the default first), the dimension
 * of its vectors and its distance. A model that says its dimension sets it; "No model" leaves it
 * free (the collection is then searched by vector or id only, until a model is set on Info). The
 * form checks what it can (the name's characters, a name already listed, the dimension's range);
 * the API's refusals show under their field: a name taken anywhere (409) or invalid (400).
 * Created, the collection is empty and placed where it was created (a workspace's own).
 */
import { useEffect, useId, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Input, Select } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { Spinner } from '@/components/ui/spinner';
import { VectorsApiError, type VectorsApi } from './vectors-api';
import {
  createErrorField,
  modelOptionLabel,
  newCollectionProblems,
  NO_MODEL,
  type NewCollectionProblems,
} from './vectors-model';
import { DISTANCES, type Distance, type EmbeddingModelOption, type VectorCollection } from './vectors-types';

export function NewCollectionDialog({
  api,
  taken = [],
  onClose,
  onCreated,
}: {
  api: VectorsApi;
  /** The names already listed: refused before the call. */
  taken?: readonly string[];
  onClose: () => void;
  onCreated: (collection: VectorCollection) => void;
}) {
  const nameId = useId();
  const dimensionId = useId();
  const distanceId = useId();
  const modelId = useId();
  const [models, setModels] = useState<EmbeddingModelOption[] | null>(null);
  const [model, setModel] = useState('');
  const [name, setName] = useState('');
  const [dimension, setDimension] = useState('');
  const [distance, setDistance] = useState<Distance>('cosine');
  const [problems, setProblems] = useState<NewCollectionProblems>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // The registry's embedding models: the first (the default) chosen; none listed, "No model".
  useEffect(() => {
    const controller = new AbortController();
    api
      .embeddingModels(controller.signal)
      .then((found) => {
        if (controller.signal.aborted) return;
        setModels(found);
        setModel((current) => current || found[0]?.id || '');
      })
      .catch(() => {
        if (!controller.signal.aborted) setModels([]);
      });
    return () => controller.abort();
  }, [api]);
  const chosen = models?.find((option) => option.id === model) ?? null;
  const modelDimension = chosen?.dimension ?? null;

  const submit = async () => {
    if (busy) return;
    const found = newCollectionProblems({ name, dimension, modelDimension }, taken);
    setProblems(found);
    setError(null);
    if (found.name || found.dimension) return;
    setBusy(true);
    try {
      const created = await api.create({
        name: name.trim(),
        dimension: modelDimension ?? Number(dimension),
        distance,
        embedding_model: chosen?.id ?? null,
      });
      onCreated(created);
    } catch (failure) {
      const text = failure instanceof Error ? failure.message : 'Could not create the collection.';
      const field = failure instanceof VectorsApiError ? createErrorField(failure.status, text) : null;
      if (field) setProblems({ [field]: text });
      else setError(text);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      title="New collection"
      description={
        api.scope === 'workspace'
          ? 'An empty collection of vectors, placed in this workspace.'
          : 'An empty collection of vectors, placed in no workspace.'
      }
      onClose={onClose}
      onSubmit={() => void submit()}
      dismissible={!busy}
      data-new-collection=""
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button onClick={() => void submit()} disabled={busy} data-action="create-collection">
            {busy ? <Spinner size={14} /> : null}
            Create
          </Button>
        </>
      }
    >
      <Field label="Name" htmlFor={nameId} error={problems.name} hint="Letters, digits, _ . ~ and -.">
        <Input
          id={nameId}
          value={name}
          onChange={(event) => setName(event.target.value)}
          autoComplete="off"
          spellCheck={false}
          aria-invalid={problems.name ? true : undefined}
          data-autofocus
          data-field="name"
        />
      </Field>
      <Field
        label="Embedding model"
        htmlFor={modelId}
        hint={
          chosen
            ? 'A text search embeds the query with it.'
            : 'No model: searched by vector or id only, until one is set on Info.'
        }
      >
        <Select
          id={modelId}
          value={model}
          onChange={(event) => setModel(event.target.value)}
          disabled={models === null}
          data-field="embedding-model"
        >
          {(models ?? []).map((option) => (
            <option key={option.id} value={option.id}>
              {modelOptionLabel(option)}
            </option>
          ))}
          <option value="">{NO_MODEL}</option>
        </Select>
      </Field>
      <Field
        label="Dimension"
        htmlFor={dimensionId}
        error={problems.dimension}
        hint={
          modelDimension !== null
            ? "The model's: every vector it writes has this length."
            : 'The length of every vector, as the embedding model writes them (384, 1536…).'
        }
      >
        <Input
          id={dimensionId}
          inputMode="numeric"
          value={modelDimension !== null ? String(modelDimension) : dimension}
          disabled={modelDimension !== null}
          onChange={(event) => setDimension(event.target.value)}
          aria-invalid={problems.dimension ? true : undefined}
          data-field="dimension"
        />
      </Field>
      <Field label="Distance" htmlFor={distanceId}>
        <Select
          id={distanceId}
          value={distance}
          onChange={(event) => setDistance(event.target.value as Distance)}
          data-field="distance"
        >
          {DISTANCES.map((option) => (
            <option key={option} value={option}>
              {option}
            </option>
          ))}
        </Select>
      </Field>
      {error ? <Notice tone="error">{error}</Notice> : null}
    </Dialog>
  );
}
