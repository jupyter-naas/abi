'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { ChevronDown, ChevronRight } from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import {
  OFFER_KINDS,
  WHOLE_MODULE,
  createOfferApi,
  graphsSettingsHref,
  graphsSummaryLines,
  modelsAfter,
  mapsSettingsHref,
  mapsSummaryLines,
  type FileMode,
  type FileRow,
  type ModelsPart,
  type OfferApi,
  type OfferKind,
  type OfferState,
  type OntologyRow,
  useOfferKindLabel,
} from '@/lib/access-model/workspace-offer';
import { workspaceGroupName } from '@/lib/access-model/levels';
import { UserError, msg, useText, type Text } from '@/i18n/message';
import { FEATURE_SCOPES, WEB_ENGINES, webEngineScopeId } from '@/lib/search-scopes';
import { createIamAdminApi, type IamAdminApi } from '@/lib/iam-admin/api';
import type { PublishersView } from '@/lib/iam-admin/types';
import {
  createFeatureAccessApi,
  type FeatureAccessApi,
} from '@/app/workspace/[workspaceId]/settings/features/feature-access-api';
import { whoGets, type FeatureAccessState, type FeatureRow } from '@/app/workspace/[workspaceId]/settings/features/feature-access-model';
import {
  draftKey,
  featureChanges,
  isOffered,
  itemName,
  itemsWithOffered,
  modulesOf,
  offerChanges,
  wholeModule,
} from './offer-model';
import './offer.css';

const DEFAULT_OFFER_API = createOfferApi();
const DEFAULT_IAM_API = createIamAdminApi();

/** A part of the offer, each shown where its settings page shows it. */
export type OfferPart = 'features' | 'files' | 'graphs' | 'models' | 'maps' | 'ontologies' | 'search' | OfferKind;
const ALL_PARTS: readonly OfferPart[] = [
  'features',
  'files',
  'graphs',
  'models',
  'maps',
  'ontologies',
  'search',
  ...OFFER_KINDS.map((k) => k.kind),
];

/** The sources of the search, in the search page's order: its features, then the web engines. */
const SEARCH_SOURCE_ROWS: { id: string; label: Text }[] = [
  ...FEATURE_SCOPES.map((s) => ({ id: s.id, label: s.label })),
  ...WEB_ENGINES.map((e) => ({ id: webEngineScopeId(e.id), label: msg('access.offer.search.web', { engine: e.label }) })),
];
const DEFAULT_FEATURE_API = createFeatureAccessApi();

/** The feature that is Workspace Files, shown in the Files section. */
const FILES_FEATURE = 'files';
const ITEM_LIMIT = 200;

/** How long a read of the offer, its features or its modules is waited for. */
const READ_TIMEOUT_MS = 20_000;

/** ``read``'s answer, or a failure once it took longer than ``READ_TIMEOUT_MS``. */
function answered<T>(read: Promise<T>): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = setTimeout(() => reject(new UserError(msg('access.offer.timeout'))), READ_TIMEOUT_MS);
    read.then(
      (value) => {
        clearTimeout(timer);
        resolve(value);
      },
      (e: unknown) => {
        clearTimeout(timer);
        reject(e);
      },
    );
  });
}

/** What to show of a failure: our own message, the server's words, else the fallback. */
const message = (e: unknown, fallback: Text): Text =>
  e instanceof UserError ? e.text : e instanceof Error && e.message ? e.message : fallback;

type Items = { status: 'loading' } | { status: 'ready'; listed: boolean; items: { name: string; label: string }[] } | { status: 'failed'; error: Text };

/** An on/off toggle: a button with the switch role, its state in `aria-checked`. */
export function OfferSwitch({
  label,
  on,
  disabled,
  onChange,
}: {
  label: string;
  on: boolean;
  disabled?: boolean;
  onChange: (on: boolean) => void;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      title={label}
      disabled={disabled}
      className="access-offer-switch"
      data-on={on ? '' : undefined}
      onClick={() => onChange(!on)}
    >
      <span className="access-offer-switch-knob" />
    </button>
  );
}

export type WorkspaceOfferEditorProps = {
  workspaceId: string;
  /** The workspace's container: where IAM says what the caller may give (`/publishers`); the
   *  offer's own `scope` when left out. */
  scope?: string;
  /** Only this policy's page shows it: the editor stays empty when "<W> access" is another. */
  policyId?: string;
  /** The policy read and written: "<W> access" by default, or another policy of the workspace
   *  picked atop the page (`?policy=`, the pages under Features). */
  editedPolicy?: string | null;
  /** The workspace's name, for the words. */
  workspaceName?: string;
  api?: IamAdminApi;
  offerApi?: OfferApi;
  /** The parts shown (a settings page shows its own); every part by default. */
  parts?: readonly OfferPart[];
  /** Without the header that says what the offer is (the page around it says it). */
  bare?: boolean;
  featureApi?: FeatureAccessApi;
  nonce?: number;
  /** Told after each switch is saved: "<W> access" has a new revision. */
  onChanged?: () => void;
};

/**
 * "<W> access" as the workspace's offer, shown by part on the workspace's settings pages (`parts`;
 * Agents, Apps, Workflows and Models show theirs through `WorkspaceOfferPart`): its features, then
 * its agents, apps, workflows and pipelines by module, each a toggle (a module offered whole, or
 * item by item). What is on is offered in "<W> workspace"; each person's level decides what they
 * do with it. Each toggle is saved at once, as the caller: a write of "<W> access" (`PUT
 * /offer`) or, for a feature, General's (`PUT /feature-access`, Everyone or Nobody), which
 * writes the same policy. IAM says what may change: the policy's `editable`, a feature row's
 * `editable`, and the modules it lets the caller give here.
 */
export function WorkspaceOfferEditor({
  workspaceId,
  scope,
  policyId,
  editedPolicy,
  workspaceName,
  api = DEFAULT_IAM_API,
  offerApi = DEFAULT_OFFER_API,
  featureApi = DEFAULT_FEATURE_API,
  nonce = 0,
  onChanged,
  parts = ALL_PARTS,
  bare = false,
}: WorkspaceOfferEditorProps) {
  const text = useText();
  const t = useTranslations('access.offer');
  const format = useFormatter();
  const tc = useTranslations('common');
  const kindLabel = useOfferKindLabel();
  // A string, so that a page's new array of the same parts reads nothing again.
  const partsKey = parts.join(',');
  const [offer, setOffer] = useState<OfferState | null>(null);
  const [features, setFeatures] = useState<FeatureAccessState | null>(null);
  const [publishers, setPublishers] = useState<PublishersView | null>(null);
  // Why the features are not shown: a refusal (theirs to see) or a failure (said, with Retry).
  const [featuresFailure, setFeaturesFailure] = useState<{ refused: boolean; reason: Text } | null>(null);
  const [error, setError] = useState<Text | null>(null);
  const [featureErrors, setFeatureErrors] = useState<Record<string, string>>({});
  const [notice, setNotice] = useState<string | null>(null);
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [items, setItems] = useState<Record<string, Items>>({});
  const [saving, setSaving] = useState(false);

  const loadFeatures = useCallback(async () => {
    setFeaturesFailure(null);
    try {
      setFeatures(await answered(editedPolicy ? featureApi.read(workspaceId, editedPolicy) : featureApi.read(workspaceId)));
    } catch (e) {
      setFeatures(null);
      const refused = (e as { status?: number }).status === 403;
      setFeaturesFailure({ refused, reason: message(e, msg('access.offer.noAnswer')) });
    }
  }, [featureApi, workspaceId, editedPolicy]);

  // The offer shows as soon as it is read; its features and its modules' names follow (each
  // waited for at most READ_TIMEOUT_MS), never holding it back (UX-24).
  const load = useCallback(async () => {
    const shown = partsKey.split(',');
    const needsFeatures = shown.includes('features') || shown.includes('files');
    const needsModules = OFFER_KINDS.some((k) => shown.includes(k.kind));
    const publishersAt = (at: string) => answered(api.publishers(at)).then(setPublishers, () => setPublishers(null));
    const rest = Promise.allSettled([
      needsFeatures ? loadFeatures() : Promise.resolve(),
      needsModules && scope ? publishersAt(scope) : Promise.resolve(),
    ]);
    try {
      const read = await answered(editedPolicy ? offerApi.read(workspaceId, editedPolicy) : offerApi.read(workspaceId));
      setOffer(read);
      setError(null);
      if (needsModules && !scope) await publishersAt(read.scope);
    } catch (e) {
      setError(message(e, msg('access.offer.readFailed')));
    }
    await rest;
  }, [api, loadFeatures, offerApi, scope, workspaceId, partsKey, editedPolicy]);

  useEffect(() => {
    setNotice(null);
    void load();
  }, [load, nonce]);

  const modules = useMemo(() => (offer ? modulesOf(publishers, offer.offered) : []), [offer, publishers]);
  const allFeatureRows = useMemo(
    () => [...(features?.features ?? [])].sort((a, b) => a.label.localeCompare(b.label)),
    [features],
  );
  const featureRows = useMemo(() => allFeatureRows.filter((row) => row.key !== FILES_FEATURE), [allFeatureRows]);
  const workspaceFiles = useMemo(() => allFeatureRows.find((row) => row.key === FILES_FEATURE) ?? null, [allFeatureRows]);
  const where = scope ?? offer?.scope ?? '';
  const has = (part: OfferPart) => partsKey.split(',').includes(part);

  const loadItems = useCallback(
    async (kind: OfferKind, module: string) => {
      const key = `${kind}|${module}`;
      setItems((current) => ({ ...current, [key]: { status: 'loading' } }));
      const type = OFFER_KINDS.find((k) => k.kind === kind)!.type;
      try {
        const page = await api.resources({ scope: where, service: 'module', type, module, limit: ITEM_LIMIT });
        setItems((current) => ({
          ...current,
          [key]: {
            status: 'ready',
            listed: page.listed,
            items: page.items.map((item) => ({ name: itemName(module, item.id), label: item.label || itemName(module, item.id) })),
          },
        }));
      } catch (e) {
        setItems((current) => ({ ...current, [key]: { status: 'failed', error: message(e, msg('access.offer.listFailed')) } }));
      }
    },
    [api, where],
  );

  if (error && !offer)
    return (
      <p className="access-policy-error" role="alert">
        {text(error)}{' '}
        <button type="button" className="access-policy-button" onClick={() => void load()}>
          {tc('retry')}
        </button>
      </p>
    );
  if (!offer) return <p className="access-empty">{t('loading')}</p>;
  if (policyId && offer.access_policy?.id !== policyId) return null;

  const editable = offer.editable;
  const who = workspaceGroupName(workspaceName || t('thisWorkspace'));
  const fileModeLabel = (mode: FileMode) => t(`fileModes.${mode}`);
  const toggled = (label: string, on: boolean) => (on ? t('added', { label }) : t('removed', { label }));

  const toggleOpen = (kind: OfferKind, module: string) => {
    const key = `${kind}|${module}`;
    const next = !open[key];
    setOpen((current) => ({ ...current, [key]: next }));
    if (next && !items[key]) void loadItems(kind, module);
  };

  // Each toggle is saved at once; the switches wait for the answer.
  const saveNow = async (write: () => Promise<boolean>, done: string) => {
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      if (await write()) {
        setNotice(done);
        onChanged?.();
      }
    } catch (e) {
      setError(message(e, msg('access.offer.saveFailed')));
    } finally {
      setSaving(false);
    }
  };

  const toggleItem = (kind: OfferKind, module: string, name: string, label: string, on: boolean) =>
    void saveNow(async () => {
      const changes = offerChanges(offer.offered, { [draftKey(kind, module, name)]: on });
      if (changes.length === 0) return false;
      setOffer(await (editedPolicy ? offerApi.save(workspaceId, changes, editedPolicy) : offerApi.save(workspaceId, changes)));
      return true;
    }, toggled(label, on));

  const toggleSource = (id: string, label: string, on: boolean) =>
    void saveNow(async () => {
      if ((offer.offered.search_sources ?? []).includes(id) === on) return false;
      setOffer(
        await (editedPolicy
          ? offerApi.saveSearchSources(workspaceId, { [id]: on }, editedPolicy)
          : offerApi.saveSearchSources(workspaceId, { [id]: on })),
      );
      return true;
    }, toggled(label, on));

  const toggleFeature = (key: string, label: string, on: boolean) =>
    void saveNow(async () => {
      const changes = featureChanges(allFeatureRows, { [key]: on });
      if (changes.length === 0) return false;
      const next = await (editedPolicy ? featureApi.save(workspaceId, changes, editedPolicy) : featureApi.save(workspaceId, changes));
      const refused = next.errors ?? {};
      setFeatures(next);
      setFeatureErrors(refused);
      return !refused[key];
    }, toggled(label, on));

  const chooseFileMode = (row: FileRow, mode: FileMode) =>
    void saveNow(async () => {
      if (mode === row.mode) return false;
      setOffer(
        await (editedPolicy
          ? offerApi.saveFiles(workspaceId, { [row.key]: mode }, editedPolicy)
          : offerApi.saveFiles(workspaceId, { [row.key]: mode })),
      );
      return true;
    }, t('fileModeDone', { label: row.label, mode: fileModeLabel(mode) }));

  const changeModels = (
    part: ModelsPart,
    change: Parameters<typeof modelsAfter>[1],
    done: string,
  ) =>
    void saveNow(async () => {
      const next = modelsAfter(part, change);
      setOffer(
        await (editedPolicy
          ? offerApi.saveModels(workspaceId, next.models, next.default, editedPolicy)
          : offerApi.saveModels(workspaceId, next.models, next.default)),
      );
      return true;
    }, done);

  const modelsSection = (part: ModelsPart) => {
    const choices = [...new Set([...part.available, ...(part.every ? [] : part.offered)])].sort();
    // What a policy above closes (a workspace's organization's access, #1913): shown
    // closed, never picked; one used here is still taken back.
    const closedBy = (model: string) => part.closed?.[model] ?? null;
    const pickable = { ...part, available: part.available.filter((model) => !closedBy(model)) };
    const everyClosed = part.every_closed_by ?? null;
    return (
      <div className="access-offer-section" data-offer-section="models">
        <h4 className="access-offer-heading">{tc('models')}</h4>
        <p className="access-policy-muted">{t('models.intro')}</p>
        <ul className="access-offer-list">
          <li className="access-offer-row" data-offer-models-every="">
            <OfferSwitch
              label={t('models.every')}
              on={part.every}
              disabled={
                !editable ||
                saving ||
                (part.every && pickable.available.length === 0) ||
                (!part.every && everyClosed !== null)
              }
              onChange={(on) =>
                changeModels(pickable, { every: on }, on ? t('models.everyOn') : t('models.everyOff'))
              }
            />
            <span className="access-offer-name">{t('models.every')}</span>
            {everyClosed && <span className="access-offer-note">{t('models.everyClosed', { name: everyClosed })}</span>}
          </li>
          {!part.every &&
            choices.map((model) => {
              const on = part.offered.includes(model);
              const last = on && part.offered.length === 1;
              const closed = closedBy(model);
              return (
                <li key={model} className="access-offer-row" data-offer-model={model}>
                  <OfferSwitch
                    label={t('models.use', { model })}
                    on={on}
                    disabled={!editable || saving || last || (!on && closed !== null)}
                    onChange={(next) =>
                      changeModels(part, { model, on: next }, next ? t('models.added', { model }) : t('models.removed', { model }))
                    }
                  />
                  <span className="access-offer-name">{model}</span>
                  {closed && <span className="access-offer-note">{t('models.closed', { name: closed })}</span>}
                  {last && <span className="access-offer-note">{t('models.last')}</span>}
                </li>
              );
            })}
        </ul>
        {!part.every && (
          <label className="access-offer-row" data-offer-models-default="">
            <span className="access-offer-name">{t('models.default')}</span>
            <select
              className="access-offer-select"
              aria-label={t('models.default')}
              value={part.default ?? ''}
              disabled={!editable || saving}
              onChange={(e) => changeModels(part, { default: e.target.value }, t('models.defaultDone', { model: e.target.value }))}
            >
              {part.offered.map((model) => (
                <option key={model} value={model}>
                  {model}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
    );
  };

  const toggleOntology = (row: OntologyRow, on: boolean) =>
    void saveNow(async () => {
      if (row.offered === on) return false;
      setOffer(await offerApi.saveOntologies(workspaceId, { [row.id]: on }));
      return true;
    }, toggled(row.label, on));
  /** Every ontology file, the ones added later too, as one ref (#2016); off names each file. */
  const toggleEveryOntology = (on: boolean) =>
    void saveNow(async () => {
      setOffer(await offerApi.saveOntologies(workspaceId, { '*': on }));
      return true;
    }, on ? t('ontologies.everyOn') : t('ontologies.everyOff'));

  const featureRow = (row: FeatureRow, label = row.label) => {
    const on = row.choice === 'everyone';
    const disabled = !row.editable || saving || (!row.offered && !on);
    return (
      <li key={row.key} className="access-offer-row" data-offer-feature={row.key}>
        <OfferSwitch label={t('offerItem', { label })} on={on} disabled={disabled} onChange={(next) => toggleFeature(row.key, label, next)} />
        <span className="access-offer-name">{label}</span>
        {on && row.levels && (
          <span className="access-offer-note" data-offer-who="">
            {format.list(whoGets(row, null).map(text), { type: 'unit' })}
          </span>
        )}
        {!row.offered && <span className="access-offer-note">{t('features.notOffered')}</span>}
        {row.offered && !row.editable && row.reason && <span className="access-offer-note">{row.reason}</span>}
        {featureErrors[row.key] && (
          <span className="access-policy-error" role="alert">
            {featureErrors[row.key]}
          </span>
        )}
      </li>
    );
  };

  return (
    <section className="access-offer" aria-label={t('aria')} data-offer={offer.workspace_id}>
      {!bare && (
      <header className="access-offer-header">
        <h3 className="access-policy-title">{t('title')}</h3>
        <p className="access-policy-muted">{t('intro', { who })}</p>
      </header>
      )}
      {!editable && (
        <p className="access-policy-muted" data-offer-readonly="">
          {offer.access_policy
            ? t('readOnly', { name: offer.access_policy.name })
            : t('noPolicy')}
        </p>
      )}
      {error && <p className="access-policy-error" role="alert">{text(error)}</p>}
      {notice && (
        <p className="access-policy-notice" role="status" data-offer-notice="">
          {notice}
        </p>
      )}

      {has('features') && (
      <div className="access-offer-section" data-offer-section="features">
        <h4 className="access-offer-heading">{tc('features')}</h4>
        {features === null ? (
          featuresFailure === null ? (
            <p className="access-policy-muted">{t('features.loading')}</p>
          ) : featuresFailure.refused ? (
            <p className="access-policy-muted">{t('featuresRefused')}</p>
          ) : (
            <p className="access-policy-error" role="alert">
              {t('featuresFailed', { reason: text(featuresFailure.reason) })}{' '}
              <button type="button" className="access-policy-button" onClick={() => void loadFeatures()}>
                {tc('retry')}
              </button>
            </p>
          )
        ) : featureRows.length === 0 ? (
          <p className="access-policy-muted">{t('features.none')}</p>
        ) : (
          <ul className="access-offer-list">{featureRows.map((row) => featureRow(row))}</ul>
        )}
      </div>
      )}

      {has('files') && (
      <div className="access-offer-section" data-offer-section="files">
        <h4 className="access-offer-heading">{tc('files')}</h4>
        <p className="access-policy-muted">{t('files.intro')}</p>
        <ul className="access-offer-list">
          {workspaceFiles && featureRow(workspaceFiles, t('files.workspaceFiles'))}
          {(offer.files ?? []).map((row) => (
            <li key={row.key} className="access-offer-row" data-offer-file={row.key}>
              <select
                className="access-offer-select"
                aria-label={row.label}
                value={row.mode}
                disabled={!row.editable || saving}
                onChange={(e) => chooseFileMode(row, e.target.value as FileMode)}
              >
                {row.modes.map((mode) => (
                  <option key={mode} value={mode} disabled={!row.choices.includes(mode)}>
                    {fileModeLabel(mode)}
                  </option>
                ))}
              </select>
              <span className="access-offer-name">{row.label}</span>
              {!row.editable && row.reason && <span className="access-offer-note">{row.reason}</span>}
            </li>
          ))}
        </ul>
        {offer.my_files && (
          <p className="access-policy-muted" data-offer-my-files="">
            {t('files.myFiles', { viewers: offer.my_files.viewers === 'read' ? 'read' : 'none' })}
          </p>
        )}
      </div>
      )}

      {has('graphs') && offer.graphs && (
        <div className="access-offer-section" data-offer-section="graphs">
          <h4 className="access-offer-heading">{tc('graphs')}</h4>
          <p className="access-policy-muted">{t('graphs.intro')}</p>
          <ul className="access-offer-list" data-offer-graphs="">
            {graphsSummaryLines(offer.graphs).map((line) => (
              <li key={line.key} className="access-offer-row">
                <span className="access-offer-name">{text(line)}</span>
              </li>
            ))}
          </ul>
          <a className="access-policy-link" href={graphsSettingsHref(workspaceId)}>
            {t('graphs.link')}
          </a>
        </div>
      )}

      {has('models') && offer.models && modelsSection(offer.models)}
      {has('maps') && offer.maps && (
        <div className="access-offer-section" data-offer-section="maps">
          <h4 className="access-offer-heading">{tc('maps')}</h4>
          <p className="access-policy-muted">{t('maps.intro')}</p>
          <ul className="access-offer-list" data-offer-maps="">
            {mapsSummaryLines(offer.maps).map((line) => (
              <li key={line.key} className="access-offer-row">
                <span className="access-offer-name">{text(line)}</span>
              </li>
            ))}
          </ul>
          <a className="access-policy-link" href={mapsSettingsHref(workspaceId)}>
            {t('maps.link')}
          </a>
        </div>
      )}

      {has('ontologies') && offer.ontologies && (
        <div className="access-offer-section" data-offer-section="ontologies">
          <h4 className="access-offer-heading">{tc('ontologies')}</h4>
          <p className="access-policy-muted">{t('ontologies.intro')}</p>
          {offer.ontologies.error ? (
            <p className="access-policy-error" role="alert">
              {offer.ontologies.error}
            </p>
          ) : offer.ontologies.rows.length === 0 ? (
            <p className="access-policy-muted">{t('ontologies.none')}</p>
          ) : (
            <ul className="access-offer-list">
              <li className="access-offer-row" data-offer-ontologies-every="">
                <OfferSwitch
                  label={t('ontologies.every')}
                  on={!!offer.ontologies.every}
                  disabled={!editable || saving || (!offer.ontologies.every && !!offer.ontologies.every_closed_by)}
                  onChange={toggleEveryOntology}
                />
                <span className="access-offer-name">{t('ontologies.everyLabel')}</span>
                {!offer.ontologies.every && offer.ontologies.every_closed_by && (
                  <span className="access-offer-note">{t('ontologies.everyClosed', { name: offer.ontologies.every_closed_by })}</span>
                )}
              </li>
              {offer.ontologies.rows.map((row) => (
                <li key={row.id} className="access-offer-row" data-offer-ontology={row.id}>
                  <OfferSwitch
                    label={t('offerItem', { label: row.label })}
                    on={row.offered}
                    disabled={!editable || !row.editable || saving}
                    onChange={(next) => toggleOntology(row, next)}
                  />
                  <span className="access-offer-name">{row.label}</span>
                  {row.module && <span className="access-offer-note">{row.module}</span>}
                  {!row.available && <span className="access-offer-note">{t('ontologies.unavailable')}</span>}
                  {row.platform && (
                    <span className="access-offer-note">{text(msg('settings.workspace.ontologies.notes.platform'))}</span>
                  )}
                  {!row.editable && row.reason && <span className="access-offer-note">{row.reason}</span>}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {has('search') && (
      <div className="access-offer-section" data-offer-section="search-sources">
        <h4 className="access-offer-heading">{t('search.heading')}</h4>
        <p className="access-policy-muted">{t('search.intro')}</p>
        <ul className="access-offer-list">
          {SEARCH_SOURCE_ROWS.map(({ id, label: sourceLabel }) => {
            const label = text(sourceLabel);
            const on = (offer.offered.search_sources ?? []).includes(id);
            return (
              <li key={id} className="access-offer-row" data-offer-source={id}>
                <OfferSwitch
                  label={t('search.offer', { label })}
                  on={on}
                  disabled={!editable || saving}
                  onChange={(next) => toggleSource(id, label, next)}
                />
                <span className="access-offer-name">{label}</span>
              </li>
            );
          })}
        </ul>
      </div>
      )}

      {OFFER_KINDS.filter(({ kind }) => has(kind)).map(({ kind }) => {
        const label = kindLabel(kind);
        const ofKind = modules.filter((m) => m.kinds.includes(kind));
        return (
          <div key={kind} className="access-offer-section" data-offer-section={kind}>
            <h4 className="access-offer-heading">{label}</h4>
            {ofKind.length === 0 ? (
              <p className="access-policy-muted">{t(`kinds.${kind}.none`)}</p>
            ) : (
              <ul className="access-offer-list">
                {ofKind.map(({ module, grantable }) => {
                  const whole = wholeModule(offer.offered, kind, module, {});
                  const key = `${kind}|${module}`;
                  const shown = items[key];
                  return (
                    <li key={module} className="access-offer-module" data-offer-module={module}>
                      <div className="access-offer-row">
                        <OfferSwitch
                          label={t(`kinds.${kind}.offerEvery`, { module })}
                          on={whole}
                          disabled={!editable || saving || (!grantable && !whole)}
                          onChange={(next) => toggleItem(kind, module, WHOLE_MODULE, t(`kinds.${kind}.every`, { module }), next)}
                        />
                        <span className="access-offer-name">{module}</span>
                        <span className="access-offer-note">{whole ? t('wholeModule') : t('itemByItem')}</span>
                        <button
                          type="button"
                          className="access-offer-expand"
                          aria-expanded={!!open[key]}
                          onClick={() => toggleOpen(kind, module)}
                        >
                          {open[key] ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                          {t(`kinds.${kind}.of`, { module })}
                        </button>
                      </div>
                      {open[key] && (
                        <ul className="access-offer-items" aria-label={t(`kinds.${kind}.of`, { module })}>
                          {!shown || shown.status === 'loading' ? (
                            <li className="access-policy-muted">{tc('loading')}</li>
                          ) : shown.status === 'failed' ? (
                            <li className="access-policy-error">{text(shown.error)}</li>
                          ) : (
                            <>
                              {itemsWithOffered(shown.items, offer.offered[kind], module).map((item) => (
                                <li key={item.name} className="access-offer-row" data-offer-item={`${module}/${item.name}`}>
                                  <OfferSwitch
                                    label={t('offerItem', { label: item.label })}
                                    on={isOffered(offer.offered, kind, module, item.name, {})}
                                    disabled={!editable || saving || whole}
                                    onChange={(next) => toggleItem(kind, module, item.name, item.label, next)}
                                  />
                                  <span className="access-offer-name">{item.label}</span>
                                </li>
                              ))}
                              {!shown.listed && (
                                <li className="access-policy-muted">{t('notListed')}</li>
                              )}
                            </>
                          )}
                        </ul>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        );
      })}

    </section>
  );
}
