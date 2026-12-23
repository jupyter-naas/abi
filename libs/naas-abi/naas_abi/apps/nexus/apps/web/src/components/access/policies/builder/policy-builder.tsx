'use client';

import { useEffect, useMemo, useState } from 'react';
import { ChevronDown, ChevronRight, Plus, X } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, translate, useText, type Message } from '@/i18n/message';
import { IamAdminError, type IamAdminApi } from '@/lib/iam-admin/api';
import type { ListedResource } from '@/lib/iam-admin/types';
import { POLICY_VERSION } from '../policy-editor-model';
import {
  allTypes,
  grantableOn,
  scopedName,
  searchPublishers,
  serviceGroups,
  wildcardProblem,
  type BuilderPublisher,
  type BuilderType,
  type Choice,
  type Choices,
} from './builder-model';
import { SearchBox } from '@/components/ui/search-box';
import './policy-builder.css';

const SEARCH_DELAY_MS = 250;
const PAGE = 25;
/** A builder offering at most this many types opens every publisher and group; a larger one opens
 *  only those with choices. */
const OPEN_UP_TO = 12;
/** A search finding at most this many types opens them (each lists its resources). */
const SEARCH_OPENS_UP_TO = 8;

function message(error: unknown): string {
  return error instanceof IamAdminError || error instanceof Error ? error.message : String(error);
}

/** What a pattern the caller may grant stands for: the container the policy is attached at
 *  (`${scope}`), or what it holds that they may grant. */
function patternNote(pattern: string, type: BuilderType): Message {
  if (pattern === '${scope}') {
    return type.container
      ? msg('access.builder.note.thisItself', { type: type.type.replace(/_/g, ' ') })
      : msg('access.builder.note.scopeItself');
  }
  return msg('access.builder.note.all');
}

type Listing = { items: ListedResource[]; next: string | null; listed: boolean; loading: boolean; error: string | null };

/** The existing resources of ``type`` the caller may list at ``scope``, searched and paged. */
function useListing(api: IamAdminApi, scope: string, type: BuilderType, open: boolean, search: string, delayMs: number) {
  const [listing, setListing] = useState<Listing>({ items: [], next: null, listed: type.listed, loading: false, error: null });
  const query = { scope, service: type.service, type: type.type, module: type.module, q: search.trim(), limit: PAGE };

  useEffect(() => {
    if (!open || !type.listed) return;
    let cancelled = false;
    setListing((previous) => ({ ...previous, loading: true }));
    const timer = setTimeout(() => {
      api
        .resources(query)
        .then((page) => !cancelled && setListing({ items: page.items, next: page.next_cursor, listed: page.listed, loading: false, error: null }))
        .catch((error) => !cancelled && setListing({ items: [], next: null, listed: true, loading: false, error: message(error) }));
    }, delayMs);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
    // The query is read through its parts.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, scope, type.key, open, search, delayMs]);

  const more = async () => {
    if (!listing.next) return;
    try {
      const page = await api.resources({ ...query, cursor: listing.next });
      setListing((previous) => ({ ...previous, items: [...previous.items, ...page.items], next: page.next_cursor }));
    } catch (error) {
      setListing((previous) => ({ ...previous, error: message(error) }));
    }
  };
  return { listing, more };
}

type Verdict = { pattern: string; problem: string | null; checking: boolean };

/** A wildcard typed after `${scope}/`: checked as typed, first here (it names the type), then by
 *  IAM (`/policies/validate`, as a policy of the scope), and added once both accept it. */
function WildcardField({
  api,
  type,
  title,
  actions,
  validateAt,
  onAdd,
  delayMs,
}: {
  api: IamAdminApi;
  type: BuilderType;
  title: string;
  actions: string[];
  validateAt?: string;
  onAdd: (resource: string) => void;
  delayMs: number;
}) {
  const t = useTranslations('access.builder');
  const say = useText();
  const [text, setText] = useState('');
  const [verdict, setVerdict] = useState<Verdict | null>(null);
  const resource = `\${scope}/${text.trim()}`;
  const local = text.trim() ? wildcardProblem(type, text) : null;
  const checkedActions = actions.length ? actions : [type.actions[0].action];

  useEffect(() => {
    if (!text.trim() || local) {
      setVerdict(null);
      return;
    }
    let cancelled = false;
    setVerdict({ pattern: resource, problem: null, checking: true });
    const timer = setTimeout(() => {
      api
        .validatePolicy(
          { document: { version: POLICY_VERSION, statements: [{ effect: 'Allow', actions: checkedActions, resources: [resource] }] } },
          validateAt,
        )
        .then((answer) => {
          if (cancelled) return;
          setVerdict({ pattern: resource, problem: answer.valid ? null : answer.errors.join('; ') || translate(msg('access.builder.wildcard.refused')), checking: false });
        })
        .catch((error) => !cancelled && setVerdict({ pattern: resource, problem: message(error), checking: false }));
    }, delayMs);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
    // The actions are read through their key.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, resource, local, validateAt, checkedActions.join(','), delayMs]);

  const accepted = !local && verdict?.pattern === resource && !verdict.checking && verdict.problem === null;
  const add = () => {
    if (!accepted) return;
    onAdd(resource);
    setText('');
  };
  return (
    <div className="access-builder-wildcard">
      <div className="access-builder-wildcard-row" dir="ltr">
        <code dir="ltr" className="access-builder-prefix">{'${scope}/'}</code>
        <input
          type="text"
          className="access-policy-input"
          aria-label={t('wildcardOf', { title })}
          placeholder={`${type.marker}*`}
          value={text}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              event.preventDefault();
              add();
            }
          }}
        />
        <button type="button" className="access-policy-button" disabled={!accepted} onClick={add}>
          <Plus size={12} /> {t('addPattern')}
        </button>
      </div>
      {text.trim() && (
        <p
          className={local || verdict?.problem ? 'access-builder-refused' : 'access-policy-muted'}
          role={local || verdict?.problem ? 'alert' : 'status'}
          data-wildcard-verdict=""
        >
          {local ? say(local) : verdict?.checking || !verdict ? t('checking') : verdict.problem ?? t('validPattern')}
        </p>
      )}
    </div>
  );
}

/** One resource type: its actions, then its resources (the patterns the caller may grant, the
 *  listing, a wildcard), and what is chosen. */
function TypeSection({
  api,
  scope,
  validateAt,
  publisher,
  type,
  choice,
  onChange,
  refused,
  open,
  onToggle,
  delayMs,
}: {
  api: IamAdminApi;
  scope: string;
  validateAt?: string;
  publisher: BuilderPublisher;
  type: BuilderType;
  choice: Choice;
  onChange: (choice: Choice) => void;
  refused?: string;
  open: boolean;
  onToggle: () => void;
  delayMs: number;
}) {
  const t = useTranslations('access.builder');
  const tc = useTranslations('common');
  const say = useText();
  const chosen = choice.actions.length + choice.resources.length > 0;
  const [search, setSearch] = useState('');
  const { listing, more } = useListing(api, scope, type, open, search, delayMs);
  const title = publisher.kind === 'module' ? `${publisher.label} ${type.label}` : type.label;

  const toggleAction = (action: string, on: boolean) =>
    onChange({ ...choice, actions: on ? [...choice.actions, action] : choice.actions.filter((a) => a !== action) });
  const toggleResource = (resource: string, on: boolean) =>
    onChange({
      ...choice,
      resources: on
        ? choice.resources.includes(resource)
          ? choice.resources
          : [...choice.resources, resource]
        : choice.resources.filter((r) => r !== resource),
    });
  // The patterns the caller may grant the chosen actions on (every action's when none is).
  const patterns = [
    ...new Set(
      type.actions
        .filter((a) => choice.actions.length === 0 || choice.actions.includes(a.action))
        .flatMap((a) => a.resources),
    ),
  ];
  // What the caller lists of the type, kept to what they may grant of it (within a parent).
  const items = listing.items
    .map((item) => ({ item, resource: scopedName(item.name, scope) }))
    .filter(({ resource }) => grantableOn(type, resource));
  const listedNames = new Set(items.map(({ resource }) => resource));
  // A listed resource is shown once: the container itself (`${scope}`) by its name, not twice.
  const shownPatterns = patterns.filter((p) => !listedNames.has(p));
  const others = choice.resources.filter((r) => !patterns.includes(r) && !listedNames.has(r));

  return (
    <li className="access-builder-type" data-builder-type={type.key}>
      <button
        type="button"
        className="access-builder-type-header"
        aria-expanded={open}
        aria-label={t('toggle', { open: open ? 'yes' : 'no', name: title })}
        onClick={onToggle}
      >
        {open ? <ChevronDown size={14} aria-hidden /> : <ChevronRight size={14} aria-hidden />}
        <span className="access-builder-type-label">{title}</span>
        <code dir="ltr" className="access-builder-type-code">
          {type.service}:{type.type}
        </code>
        {chosen && (
          <span className="access-policy-muted">
            {t('chosenCounts', { actions: choice.actions.length, resources: choice.resources.length })}
          </span>
        )}
      </button>
      {refused && (
        <p className="access-builder-refused" role="alert">
          {refused}
        </p>
      )}
      {open && (
        <div className="access-builder-type-body">
          {type.description && <p className="access-policy-muted">{type.description}</p>}
          <div className="access-builder-section">
            <h5 className="access-builder-heading">{tc('actions')}</h5>
            <ul className="access-builder-items">
              {type.actions.map((action) => (
                <li key={action.action} className="access-builder-item">
                  <label className="access-checkbox" title={action.description || undefined}>
                    <input
                      type="checkbox"
                      aria-label={`${title}: ${action.name}`}
                      checked={choice.actions.includes(action.action)}
                      onChange={(e) => toggleAction(action.action, e.target.checked)}
                    />
                    <span>{action.name}</span>
                    <span className="access-policy-badge">{action.level}</span>
                  </label>
                </li>
              ))}
            </ul>
          </div>
          <div className="access-builder-section">
            <h5 className="access-builder-heading">{t('resources')}</h5>
            <ul className="access-builder-items access-builder-items-wide" aria-label={t('grantableOf', { title })}>
              {shownPatterns.map((pattern) => (
                <li key={pattern} className="access-builder-item">
                  <label className="access-checkbox">
                    <input
                      type="checkbox"
                      aria-label={`${title}: ${pattern}`}
                      checked={choice.resources.includes(pattern)}
                      onChange={(e) => toggleResource(pattern, e.target.checked)}
                    />
                    <code dir="ltr">{pattern}</code>
                    <span className="access-policy-muted">{say(patternNote(pattern, type))}</span>
                  </label>
                </li>
              ))}
            </ul>
            {listing.listed && (
              <div className="access-builder-listing">
                <SearchBox
                  size="sm"
                  label={t('searchType', { title })}
                  placeholder={t('searchType', { title: type.label.toLowerCase() })}
                  value={search}
                  onChange={setSearch}
                />
                {listing.error && <p className="access-policy-error">{listing.error}</p>}
                <ul className="access-builder-items" aria-label={t('existing', { title })}>
                  {items.map(({ item, resource }) => {
                    return (
                      <li key={item.name} className="access-builder-item" data-builder-resource={resource}>
                        <label className="access-checkbox" title={item.description || item.name}>
                          <input
                            type="checkbox"
                            aria-label={`${title}: ${item.label}`}
                            checked={choice.resources.includes(resource)}
                            onChange={(e) => toggleResource(resource, e.target.checked)}
                          />
                          <span>{item.label}</span>
                          {item.label !== item.id && <code dir="ltr" className="access-policy-muted">{item.id}</code>}
                        </label>
                      </li>
                    );
                  })}
                  {!listing.loading && items.length === 0 && !listing.error && (
                    <li className="access-policy-muted">{search ? t('nothingMatches') : t('noneListed')}</li>
                  )}
                  {listing.loading && <li className="access-policy-muted">{tc('loading')}</li>}
                </ul>
                {listing.next && (
                  <button type="button" className="access-policy-button" onClick={() => void more()}>
                    {tc('loadMore')}
                  </button>
                )}
              </div>
            )}
            {!listing.listed && <p className="access-policy-muted">{t('notListed')}</p>}
            {others.length > 0 && (
              <ul className="access-policy-values" aria-label={t('chosenPatterns', { title })}>
                {others.map((resource) => (
                  <li key={resource} className="access-policy-value">
                    <code dir="ltr">{resource}</code>
                    <button
                      type="button"
                      className="access-policy-icon-button"
                      aria-label={t('remove', { value: resource })}
                      onClick={() => toggleResource(resource, false)}
                    >
                      <X size={12} />
                    </button>
                  </li>
                ))}
              </ul>
            )}
            <WildcardField
              api={api}
              type={type}
              title={title}
              actions={choice.actions}
              validateAt={validateAt}
              onAdd={(resource) => toggleResource(resource, true)}
              delayMs={delayMs}
            />
            {choice.actions.length > 0 && choice.resources.length === 0 && (
              <p className="access-policy-notice" role="status">
                {t('pickResources')}
              </p>
            )}
            {choice.resources.length > 0 && choice.actions.length === 0 && (
              <p className="access-policy-notice" role="status">
                {t('pickActions')}
              </p>
            )}
          </div>
        </div>
      )}
    </li>
  );
}

/** Whether a type has a choice: an action or a resource picked. */
function hasChoice(choices: Choices, key: string): boolean {
  const choice = choices[key];
  return !!choice && choice.actions.length + choice.resources.length > 0;
}

const groupKey = (publisher: string, service: string) => `${publisher}/${service}`;

/** What is open, by key: publishers, their service groups and their types. */
type Opened = { publishers: Record<string, boolean>; groups: Record<string, boolean>; types: Record<string, boolean> };

/** What opens on load: a small builder's publishers and groups; else those with choices (or
 *  IAM's refusal); the types with choices. */
function initiallyOpen(publishers: BuilderPublisher[], choices: Choices, refused: Record<string, string>): Opened {
  const few = allTypes(publishers).length <= OPEN_UP_TO;
  const marked = (key: string) => hasChoice(choices, key) || key in refused;
  const opened: Opened = { publishers: {}, groups: {}, types: {} };
  for (const publisher of publishers) {
    opened.publishers[publisher.id] = few || publishers.length === 1 || publisher.types.some((t) => marked(t.key));
    for (const group of serviceGroups(publisher.types)) {
      opened.groups[groupKey(publisher.id, group.service)] = few || publisher.types.length <= OPEN_UP_TO || group.types.some((t) => marked(t.key));
    }
    for (const type of publisher.types) opened.types[type.key] = marked(type.key);
  }
  return opened;
}

/**
 * What the caller may grant at the scope, by publisher (the engine, naas_abi, then the modules):
 * per resource type its actions, then its resources, picked from the listing or written as a
 * wildcard under `${scope}/`. Each publisher, and each service group of one with types of several
 * services (the engine's), opens and closes; one search filters the whole builder (publishers,
 * `service:type`, labels, actions, modules) and opens what it finds, and clearing it restores
 * what was open. Choices stay whatever is shown. ``refused`` holds IAM's refusal of a type's
 * choice, shown beside it (and opened). ``kept`` counts the statements the builder cannot show
 * (they stay in the policy: the Statements view edits them).
 */
export function PolicyBuilder({
  api,
  scope,
  validateAt,
  publishers,
  choices,
  onChange,
  kept,
  refused = {},
  delayMs = SEARCH_DELAY_MS,
}: {
  api: IamAdminApi;
  /** Where the policy is written: `abi:` or a container. */
  scope: string;
  /** The owner `/policies/validate` checks a wildcard for (none: the platform). */
  validateAt?: string;
  publishers: BuilderPublisher[];
  choices: Choices;
  onChange: (key: string, choice: Choice) => void;
  kept: number;
  refused?: Record<string, string>;
  delayMs?: number;
}) {
  const t = useTranslations('access.builder');
  const [opened, setOpened] = useState<Opened>(() => initiallyOpen(publishers, choices, refused));
  const [search, setSearch] = useState('');
  // What is opened or closed while searching: dropped with the search.
  const [searchOpened, setSearchOpened] = useState<Opened>({ publishers: {}, groups: {}, types: {} });
  const searching = search.trim() !== '';
  const shown = useMemo(() => searchPublishers(publishers, search), [publishers, search]);
  const opensTypes = allTypes(shown).length <= SEARCH_OPENS_UP_TO;
  const refusedKeys = Object.keys(refused).sort().join('\n');

  // A refusal opens its type, and what holds it.
  useEffect(() => {
    const keys = Object.keys(refused);
    if (keys.length === 0) return;
    setOpened((current) => {
      const next: Opened = {
        publishers: { ...current.publishers },
        groups: { ...current.groups },
        types: { ...current.types },
      };
      for (const publisher of publishers) {
        for (const type of publisher.types.filter((t) => keys.includes(t.key))) {
          next.publishers[publisher.id] = true;
          next.groups[groupKey(publisher.id, type.service)] = true;
          next.types[type.key] = true;
        }
      }
      return next;
    });
    // Read through their keys.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refusedKeys]);

  const changeSearch = (text: string) => {
    setSearch(text);
    setSearchOpened({ publishers: {}, groups: {}, types: {} });
  };
  const isOpen = (kind: keyof Opened, key: string): boolean => {
    const stored = opened[kind][key] ?? (kind === 'groups');
    if (!searching) return stored;
    const forced = kind === 'types' ? opensTypes || stored : true;
    return searchOpened[kind][key] ?? forced;
  };
  const toggle = (kind: keyof Opened, key: string) => {
    const next = !isOpen(kind, key);
    const write = (current: Opened): Opened => ({ ...current, [kind]: { ...current[kind], [key]: next } });
    if (searching) setSearchOpened(write);
    else setOpened(write);
  };

  if (publishers.length === 0) {
    return (
      <p className="access-policy-notice" role="status">
        {t('nothingToGrant')}
      </p>
    );
  }

  const typeSection = (publisher: BuilderPublisher, type: BuilderType) => (
    <TypeSection
      key={type.key}
      api={api}
      scope={scope}
      validateAt={validateAt}
      publisher={publisher}
      type={type}
      choice={choices[type.key] ?? { actions: [], resources: [] }}
      onChange={(choice) => onChange(type.key, choice)}
      refused={refused[type.key]}
      open={isOpen('types', type.key)}
      onToggle={() => toggle('types', type.key)}
      delayMs={delayMs}
    />
  );
  const chosenOf = (types: BuilderType[]) => types.filter((t) => choices[t.key]?.actions.length && choices[t.key]?.resources.length).length;

  return (
    <div className="access-builder" aria-label={t('label')}>
      <SearchBox
        label={t('searchLabel')}
        placeholder={t('searchPlaceholder')}
        value={search}
        onChange={changeSearch}
      />
      {kept > 0 && (
        <p className="access-policy-muted">
          {t('kept', { count: kept })}
        </p>
      )}
      {shown.length === 0 && (
        <p className="access-policy-muted" role="status" data-builder-nothing="">
          {t('nothingMatches')}
        </p>
      )}
      {shown.map((publisher) => {
        // Counted on all the publisher's types, whatever the search shows.
        const all = publishers.find((p) => p.id === publisher.id)?.types ?? publisher.types;
        const open = isOpen('publishers', publisher.id);
        const groups = serviceGroups(publisher.types);
        return (
          <fieldset
            key={publisher.id}
            className="access-builder-group"
            data-builder-publisher={publisher.id}
            data-open={open ? 'true' : 'false'}
          >
            <legend className="access-builder-legend">
              <button
                type="button"
                className="access-builder-toggle"
                aria-expanded={open}
                aria-label={t('toggle', { open: open ? 'yes' : 'no', name: publisher.label })}
                onClick={() => toggle('publishers', publisher.id)}
              >
                {open ? <ChevronDown size={14} aria-hidden /> : <ChevronRight size={14} aria-hidden />}
                <span>{publisher.label}</span>
              </button>
              <span className="access-policy-muted" data-builder-count="">
                {t('publisherCount', { kind: publisher.kind === 'module' || publisher.kind === 'engine' ? publisher.kind : 'other', chosen: chosenOf(all), total: all.length })}
              </span>
            </legend>
            <div hidden={!open}>
              {groups.length > 1 ? (
                groups.map((group) => {
                  const key = groupKey(publisher.id, group.service);
                  const groupOpen = isOpen('groups', key);
                  const chosen = chosenOf(group.types);
                  return (
                    <div key={group.service} className="access-builder-service" data-builder-service={group.service}>
                      <button
                        type="button"
                        className="access-builder-toggle access-builder-service-header"
                        aria-expanded={groupOpen}
                        aria-label={t('toggle', { open: groupOpen ? 'yes' : 'no', name: `${publisher.label} ${group.service}` })}
                        onClick={() => toggle('groups', key)}
                      >
                        {groupOpen ? <ChevronDown size={14} aria-hidden /> : <ChevronRight size={14} aria-hidden />}
                        <code dir="ltr">{group.service}</code>
                        <span className="access-policy-muted">
                          {t('groupCount', { types: group.types.length, chosen })}
                        </span>
                      </button>
                      <ul className="access-builder-types" hidden={!groupOpen}>
                        {group.types.map((type) => typeSection(publisher, type))}
                      </ul>
                    </div>
                  );
                })
              ) : (
                <ul className="access-builder-types">{groups.flatMap((g) => g.types).map((type) => typeSection(publisher, type))}</ul>
              )}
            </div>
          </fieldset>
        );
      })}
    </div>
  );
}
