'use client';

/**
 * One vector collection, one component for both pages (the Datasets table page pattern): the
 * workspace feature (`/workspace/{id}/vectors?collection={name}`) and Platform Settings › Data ›
 * Vector store (#1723). The page gives the API (its scope), who may write, and where the back
 * arrow leads.
 *
 * A back arrow and the title, the KPIs (Vectors · Dimension · Distance · Metadata fields: the
 * keys of the first page), then the tabs Search (the default) · Table · Info. The tab is the
 * page's to keep (`tab`, `onTabChange`: the URL's `?tab=`), else the component's. Info shows the
 * collection's embedding model, as the vector store records it, and sets it through the store
 * (owners and admins of its workspace, the platform admin): a first model on a collection that has
 * none; a recorded one changes or clears only while the collection is empty, else Info says why.
 */
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { Boxes, Braces, FileQuestion, Info, Ruler, Rows3, Search, Sigma, Trash2 } from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import { msg, useText, type Message, type Text } from '@/i18n/message';
import { Select } from '@/components/ui/input';
import { Spinner } from '@/components/ui/spinner';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { EmptyState } from '@/components/ui/empty-state';
import { KpiCard } from '@/components/ui/kpi-card';
import { Notice } from '@/components/ui/notice';
import { PageHeader } from '@/components/ui/page-header';
import { SettingsBackButton } from '@/components/settings/settings-ui';
import { Loading } from '@/components/ui/spinner';
import { Tabs, type TabItem } from '@/components/ui/tabs';
import type { VectorsApi } from './vectors-api';
import { VectorsTable } from './vectors-table';
import { VectorSearchPanel, type SearchRun } from './vector-search';
import {
  EMPTY_SEARCH,
  formatCount,
  metadataKeys,
  modelLock,
  modelOptionLabel,
  modelStatusLabel,
  modelsForDimension,
  placementLabel,
  type SearchDraft,
} from './vectors-model';
import type { EmbeddingModelOption, VectorCollection, VectorDocument } from './vectors-types';
import './vectors.css';

export const COLLECTION_TABS = ['search', 'table', 'info'] as const;
export type CollectionTab = (typeof COLLECTION_TABS)[number];
/** The tab a collection opens on (no `?tab=`). */
export const DEFAULT_COLLECTION_TAB: CollectionTab = 'search';

/** `?tab=` as a tab of the page: Info unless it names another (`vectors`, the Table's old name). */
export function collectionTab(value: string | null | undefined): CollectionTab {
  if (value === 'vectors') return 'table';
  return (COLLECTION_TABS as readonly string[]).includes(value ?? '') ? (value as CollectionTab) : DEFAULT_COLLECTION_TAB;
}

/** Vectors read per page of the API. */
export const PAGE_LIMIT = 50;

/** The API's reason as it words it (D6); else, an error of the browser, the page's `fallback`. */
function message(failure: unknown, fallback: Message): Text {
  return failure instanceof Error && failure.message ? failure.message : fallback;
}

function statusOf(failure: unknown): number {
  const status = (failure as { status?: unknown })?.status;
  return typeof status === 'number' ? status : 0;
}

/** The collection's vectors, page after page (`next_cursor`), and the fields of the first page. */
export function useVectorPages(api: VectorsApi, name: string) {
  const [documents, setDocuments] = useState<VectorDocument[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [firstFields, setFirstFields] = useState<string[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<Text | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setDocuments([]);
    setNextCursor(null);
    setFirstFields(null);
    setLoading(true);
    setError(null);
    api
      .vectors(name, { limit: PAGE_LIMIT }, controller.signal)
      .then((page) => {
        if (controller.signal.aborted) return;
        setDocuments(page.vectors);
        setNextCursor(page.next_cursor);
        setFirstFields(metadataKeys(page.vectors));
      })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted) setError(message(failure, msg('vectors.collection.errors.readVectors')));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [api, name]);

  const loadMore = useCallback(async () => {
    if (!nextCursor || loadingMore) return;
    setLoadingMore(true);
    setError(null);
    try {
      const page = await api.vectors(name, { limit: PAGE_LIMIT, cursor: nextCursor });
      setDocuments((current) => {
        const seen = new Set(current.map((document) => document.id));
        return [...current, ...page.vectors.filter((document) => !seen.has(document.id))];
      });
      setNextCursor(page.next_cursor);
    } catch (failure) {
      setError(message(failure, msg('vectors.collection.errors.readMore')));
    } finally {
      setLoadingMore(false);
    }
  }, [api, name, nextCursor, loadingMore]);

  /** Vectors deleted: out of the rows loaded. */
  const forget = useCallback((ids: string[]) => {
    const gone = new Set(ids);
    setDocuments((current) => current.filter((document) => !gone.has(document.id)));
  }, []);

  return { documents, nextCursor, firstFields, loading, loadingMore, error, loadMore, forget };
}

/** The model registry's embedding models, read once per page. */
function useEmbeddingModels(api: VectorsApi, wanted: boolean) {
  const [models, setModels] = useState<EmbeddingModelOption[] | null>(null);
  const [error, setError] = useState<Text | null>(null);
  useEffect(() => {
    if (!wanted) return;
    const controller = new AbortController();
    api
      .embeddingModels(controller.signal)
      .then((found) => {
        if (!controller.signal.aborted) setModels(found);
      })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted) setError(message(failure, msg('vectors.collection.errors.readModels')));
      });
    return () => controller.abort();
  }, [api, wanted]);
  return { models, error };
}

/** The picker's empty choice: the collection has no model (semantic search off). */
export const NOT_SET: Message = msg('vectors.model.noModel');

/**
 * The Info tab's model picker. A collection without a model must take one: no "No model" to keep,
 * the registry's default of its dimension (else its first) chosen, Set model saves it. Every model
 * of the registry is listed; those of another dimension are shown but not offered. A recorded
 * model of an empty collection changes or clears ("No model"). Saved through the vector store, the
 * page takes the answer; the store's refusal is shown as it words it. A collection holding vectors
 * made with a recorded model has no picker: it says why its model cannot change (`modelLock`).
 */
export function CollectionModelForm({
  api,
  collection,
  onChanged,
}: {
  api: VectorsApi;
  collection: VectorCollection;
  onChanged: (collection: VectorCollection) => void;
}) {
  const t = useTranslations('vectors.collection.model');
  const tc = useTranslations('common');
  const text = useText();
  const format = useFormatter();
  const { models, error: listError } = useEmbeddingModels(api, true);
  const current = collection.embedding_model ?? '';
  const unset = !current;
  const locked = modelLock(collection);
  // Platform Settings corrects a wrong record of a filled collection, after a warning.
  const canCorrect = api.scope === 'platform';
  const [correcting, setCorrecting] = useState(false);
  const offered = modelsForDimension(models ?? [], collection.dimension);
  const others = (models ?? []).filter((model) => !offered.includes(model));
  // A model the registry no longer offers stays listed.
  const listed = current && !offered.some((m) => m.id === current) ? [current] : [];
  const preferred = unset ? (offered.find((m) => m.default) ?? offered[0])?.id ?? '' : current;
  const [choice, setChoice] = useState(preferred);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<Text | null>(null);
  useEffect(() => setChoice(preferred), [preferred]);

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      const after = correcting
        ? await api.setModel(collection.name, choice || null, { correct: true })
        : await api.setModel(collection.name, choice || null);
      setCorrecting(false);
      onChanged(after);
    } catch (failure) {
      setError(message(failure, msg('vectors.collection.errors.setModel')));
    } finally {
      setSaving(false);
    }
  };

  if (locked && !correcting) {
    return (
      <div className="vector-model-form" data-model-form="">
        <p className="text-xs text-muted-foreground" data-model-locked="">
          {text(locked)}
          {canCorrect ? null : ` ${t('adminCanCorrect')}`}
        </p>
        {canCorrect ? (
          <Button size="sm" variant="secondary" onClick={() => setCorrecting(true)} data-action="correct-model">
            {t('correct')}
          </Button>
        ) : null}
      </div>
    );
  }

  return (
    <div className="vector-model-form" data-model-form="">
      {correcting ? (
        <div data-model-correcting="">
          <Notice tone="warning">{t('correctWarning', { count: collection.vectors })}</Notice>
        </div>
      ) : null}
      {unset ? (
        <div data-model-required="">
          <Notice tone="warning">{t('required')}</Notice>
        </div>
      ) : null}
      <Select
        aria-label={t('label')}
        value={choice}
        onChange={(event) => setChoice(event.target.value)}
        disabled={saving || models === null}
        data-field="embedding-model"
      >
        {unset ? null : <option value="">{text(NOT_SET)}</option>}
        {listed.map((id) => (
          <option key={id} value={id}>
            {id}
          </option>
        ))}
        {offered.map((model) => (
          <option key={model.id} value={model.id}>
            {modelOptionLabel(model, text)}
          </option>
        ))}
        {others.map((model) => (
          <option key={model.id} value={model.id} disabled>
            {modelOptionLabel(model, text)}
          </option>
        ))}
      </Select>
      <Button
        size="sm"
        variant={unset ? 'primary' : 'secondary'}
        onClick={() => void save()}
        disabled={saving || choice === current}
        data-action="set-model"
      >
        {saving ? <Spinner size={14} /> : null}
        {correcting ? t('correctSave') : unset ? t('set') : tc('save')}
      </Button>
      {correcting ? (
        <Button
          size="sm"
          variant="ghost"
          onClick={() => {
            setCorrecting(false);
            setChoice(preferred);
            setError(null);
          }}
          disabled={saving}
          data-action="cancel-correct-model"
        >
          {tc('cancel')}
        </Button>
      ) : null}
      {models !== null && offered.length === 0 ? (
        <span className="text-xs text-muted-foreground">
          {t('noneOfDimension', { dimension: formatCount(collection.dimension, format) })}
        </span>
      ) : null}
      {listError || error ? <Notice tone="error">{text(error ?? listError)}</Notice> : null}
    </div>
  );
}

export interface VectorCollectionPageProps {
  api: VectorsApi;
  name: string;
  /** The workspace the page is in: its own collections are "This workspace", and writable. */
  workspaceId?: string | null;
  /** A collection's Placement, when the page words it otherwise (Platform Settings). */
  placementOf?: (collection: VectorCollection) => string;
  /** Owners and admins: delete vectors (in the workspace's own collections). */
  canWrite?: boolean;
  /** The platform admin: drop the collection (Info). */
  canDrop?: boolean;
  /** The arrow before the title: back to the collections. */
  onBack?: () => void;
  backLabel?: string;
  /** The tab shown, when the page keeps it (the URL); else the component does. */
  tab?: CollectionTab;
  onTabChange?: (tab: CollectionTab) => void;
  /** The collection dropped: the page leaves. */
  onDropped?: () => void;
  /** Its embedding model set: the lists that group by model refresh. */
  onModelChanged?: (collection: VectorCollection) => void;
  /** Next to the Metadata label: the store's own word (Platform Settings, Qdrant: payload). */
  metadataHint?: string | null;
  /** Top-right of the header. */
  actions?: ReactNode;
  /** The search the page's URL holds: run when the Search tab opens. */
  search?: SearchRun | null;
  /** Each search run on the Search tab, for the page to keep (its URL). */
  onSearched?: (run: SearchRun) => void;
}

export function VectorCollectionPage({
  api,
  name,
  workspaceId = null,
  placementOf,
  canWrite = false,
  canDrop = false,
  onBack,
  backLabel: givenBackLabel,
  tab: shownTab,
  onTabChange,
  onDropped,
  onModelChanged,
  metadataHint = null,
  actions,
  search = null,
  onSearched,
}: VectorCollectionPageProps) {
  const t = useTranslations('vectors.collection');
  const tc = useTranslations('common');
  const text = useText();
  const format = useFormatter();
  const backLabel = givenBackLabel ?? t('backLabel');
  const [ownTab, setOwnTab] = useState<CollectionTab>(DEFAULT_COLLECTION_TAB);
  const tab = shownTab ?? ownTab;
  const openTab = useCallback(
    (next: CollectionTab) => {
      if (onTabChange) onTabChange(next);
      else setOwnTab(next);
    },
    [onTabChange],
  );

  // The collection: its figures, its placement, the model its vectors record.
  const [collection, setCollection] = useState<VectorCollection | null>(null);
  const [describing, setDescribing] = useState(true);
  const [describeError, setDescribeError] = useState<{ message: Text; status: number } | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    setCollection(null);
    setDescribing(true);
    setDescribeError(null);
    api
      .describe(name, controller.signal)
      .then((described) => {
        if (!controller.signal.aborted) setCollection(described);
      })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted)
          setDescribeError({ message: message(failure, msg('vectors.collection.errors.read')), status: statusOf(failure) });
      })
      .finally(() => {
        if (!controller.signal.aborted) setDescribing(false);
      });
    return () => controller.abort();
  }, [api, name]);

  const pages = useVectorPages(api, name);
  const allFields = useMemo(() => metadataKeys(pages.documents), [pages.documents]);

  // The search form, kept across tabs.
  const [draft, setDraft] = useState<SearchDraft>(EMPTY_SEARCH);

  const placement = collection
    ? (placementOf ?? ((c: VectorCollection) => placementLabel(c, workspaceId, text)))(collection)
    : null;
  // A workspace writes its own collections only: the others are read-only there (the API says so too).
  const writable =
    canWrite && !!collection && (api.scope !== 'workspace' || (!!workspaceId && collection.workspace_id === workspaceId));

  const deleteVectors = async (ids: string[]) => {
    const after = await api.deleteVectors(name, ids);
    pages.forget(ids);
    // The answer's figures; the model and the searches only come from `describe`: kept.
    setCollection((current) => ({
      ...after,
      embedding_model: current?.embedding_model ?? null,
      text_search: current?.text_search ?? false,
      keyword_search: current?.keyword_search ?? false,
    }));
  };

  const [dropping, setDropping] = useState(false);
  const [confirmDrop, setConfirmDrop] = useState(false);
  const [dropError, setDropError] = useState<Text | null>(null);
  const drop = async () => {
    setDropping(true);
    setDropError(null);
    try {
      await api.drop(name);
      setConfirmDrop(false);
      onDropped?.();
    } catch (failure) {
      setDropError(message(failure, msg('vectors.collection.errors.drop')));
    } finally {
      setDropping(false);
    }
  };

  const header = (
    <PageHeader
      leading={onBack ? <SettingsBackButton label={backLabel} onClick={onBack} /> : undefined}
      title={name}
      description={placement ? t('subtitle', { placement }) : undefined}
      actions={actions}
    />
  );

  if (describeError?.status === 404) {
    return (
      <div className="vector-collection" data-scope={api.scope}>
        {header}
        <EmptyState
          framed
          icon={<FileQuestion size={20} />}
          title={t('notFoundTitle')}
          description={t('notFoundDescription', { name })}
          action={
            onBack ? (
              <Button variant="secondary" size="sm" onClick={onBack}>
                {t('backTo', { label: backLabel })}
              </Button>
            ) : undefined
          }
        />
      </div>
    );
  }

  const fields = pages.firstFields;
  const items: TabItem<CollectionTab>[] = [
    { id: 'search', label: t('tabs.search'), icon: <Search size={14} aria-hidden="true" /> },
    {
      id: 'table',
      label: t('tabs.table'),
      icon: <Rows3 size={14} aria-hidden="true" />,
      count: collection ? formatCount(collection.vectors, format) : undefined,
    },
    { id: 'info', label: t('tabs.info'), icon: <Info size={14} aria-hidden="true" /> },
  ];

  let panel: ReactNode;
  if (tab === 'table') {
    panel = pages.loading ? (
      <Loading label={t('loadingVectors')} />
    ) : pages.documents.length === 0 && !pages.error ? (
      <EmptyState framed icon={<Rows3 size={20} />} title={t('emptyTitle')} description={t('emptyDescription')} />
    ) : (
      <>
        {pages.error ? <Notice tone="error">{text(pages.error)}</Notice> : null}
        <VectorsTable
          documents={pages.documents}
          fields={allFields}
          total={collection?.vectors ?? null}
          nextCursor={pages.nextCursor}
          loadingMore={pages.loadingMore}
          onLoadMore={() => void pages.loadMore()}
          canDelete={writable}
          onDelete={deleteVectors}
          exportName={name}
          metadataHint={metadataHint}
        />
      </>
    );
  } else if (tab === 'search') {
    panel = describing ? (
      <Loading label={t('loading')} />
    ) : (
      <VectorSearchPanel
        api={api}
        collection={collection ?? { name, text_search: false, keyword_search: false }}
        draft={draft}
        onDraftChange={setDraft}
        metadataHint={metadataHint}
        initialSearch={search}
        onSearched={onSearched}
      />
    );
  } else {
    panel = describing ? (
      <Loading label={t('loading')} />
    ) : (
      <div className="vector-collection-panel" data-info="">
        <dl className="vector-info">
          <dt>{tc('name')}</dt>
          <dd dir="auto" className="vector-id own-direction">{name}</dd>
          <dt>{t('info.placement')}</dt>
          <dd>{placement ?? '—'}</dd>
          <dt>{t('info.model')}</dt>
          <dd data-embedding-model="">
            <div>{collection?.embedding_model || tc('none')}</div>
            <div className="text-xs text-muted-foreground" data-model-status="">
              {text(modelStatusLabel(collection ?? {}))}
            </div>
            {writable && collection ? (
              <CollectionModelForm
                api={api}
                collection={collection}
                onChanged={(after) => {
                  setCollection(after);
                  onModelChanged?.(after);
                }}
              />
            ) : collection && !collection.embedding_model ? (
              <p className="text-xs text-muted-foreground" data-model-required="">
                {!collection.workspace_id
                  ? t.rich('info.platformModel', {
                      link: (chunks) => (
                        <a
                          className="underline"
                          href={`/settings/data/vector-store?collection=${encodeURIComponent(name)}&tab=info`}
                        >
                          {chunks}
                        </a>
                      ),
                    })
                  : t('info.workspaceModel')}
              </p>
            ) : null}
          </dd>
          <dt>{t('info.distance')}</dt>
          <dd>{collection?.distance ?? '—'}</dd>
          <dt>{t('info.dimension')}</dt>
          <dd>{formatCount(collection?.dimension, format)}</dd>
          <dt>{t('info.vectors')}</dt>
          <dd>{formatCount(collection?.vectors, format)}</dd>
        </dl>
        {canDrop ? (
          <div className="vector-danger" data-drop-collection="">
            <p>{t('dropWarning')}</p>
            <Button
              variant="destructive"
              size="sm"
              onClick={() => {
                setDropError(null);
                setConfirmDrop(true);
              }}
              data-action="drop-collection"
            >
              <Trash2 size={14} aria-hidden="true" />
              {t('drop')}
            </Button>
          </div>
        ) : null}
      </div>
    );
  }

  return (
    <div className="vector-collection" data-scope={api.scope}>
      {header}
      {describeError ? <Notice tone="error">{text(describeError.message)}</Notice> : null}
      <div className="vector-collection-stats" aria-label={t('figures')}>
        <KpiCard label={t('info.vectors')} value={formatCount(collection?.vectors, format)} icon={Boxes} />
        <KpiCard label={t('info.dimension')} value={formatCount(collection?.dimension, format)} icon={Ruler} />
        <KpiCard label={t('info.distance')} value={collection?.distance ?? '—'} icon={Sigma} />
        <KpiCard
          label={t('metadataFields')}
          value={fields ? formatCount(fields.length, format) : '—'}
          icon={Braces}
          hint={
            fields
              ? metadataHint
                ? t('metadataFieldsHintHinted', { hint: metadataHint })
                : t('metadataFieldsHint')
              : undefined
          }
        />
      </div>
      <Tabs items={items} value={tab} onChange={openTab} label={t('views')} />
      <div className="vector-collection-panel" role="tabpanel" aria-label={tab}>
        {panel}
      </div>
      <ConfirmDialog
        open={confirmDrop}
        title={t('dropTitle', { name })}
        description={t('dropDescription')}
        confirmLabel={t('drop')}
        confirmText={name}
        busy={dropping}
        error={dropError ? text(dropError) : null}
        onConfirm={() => void drop()}
        onCancel={() => setConfirmDrop(false)}
      />
    </div>
  );
}
