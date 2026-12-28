/**
 * A workspace's offer: what "<W> access" lists (S3, #1586). `GET` / `PUT
 * /api/workspaces/{id}/offer` cover its agents, apps, workflows and pipelines, by module (a
 * shared module offered whole is `<module>/*`); its features are General › Features'
 * (`/feature-access`, Everyone or Nobody). Everyone in "<W> workspace" reaches what it offers;
 * their level decides what they may do with it. Its Files part gives what lies outside the workspace
 * (Organization, Platform and System Files, `PUT /offer/files`), within each person's level. Its
 * Graphs part (the graphs it is given to read or write, every graph of its organization, what it
 * closes of its own) is Settings › Graphs' (`/resource-access/graphs`): the offer shows its summary.
 * Its Models part names the chat models it uses (`*`: every model its people's model sets allow) and
 * the default an agent on a model it does not offer switches to (`PUT /offer/models`).
 * Its Maps part (the platform's feeds and basemaps it uses, those other workspaces share with it) is
 * Settings › Maps' (`/api/maps/permissions`): the offer shows its summary too.
 * Its ontology files (`ontologies`) are switched here (`PUT /offer/ontologies`) as in Settings ›
 * Ontologies: an organization's admins add one, a workspace admin may take one back.
 */
import { useMemo } from 'react';
import { useTranslations } from 'next-intl';
import { msg, UserError, type Message } from '@/i18n/message';
import { targetApiPath } from './target';
import { authFetch } from '@/stores/auth';

export type OfferKind = 'agents' | 'apps' | 'workflows' | 'pipelines' | 'jobs';

/** The kinds, in order, and the resource type each lists (`agent`, `app`…). A kind's name is
 *  `useOfferKindLabel()`'s. */
export const OFFER_KINDS: { kind: OfferKind; type: string }[] = [
  { kind: 'agents', type: 'agent' },
  { kind: 'apps', type: 'app' },
  { kind: 'workflows', type: 'workflow' },
  { kind: 'pipelines', type: 'pipeline' },
  { kind: 'jobs', type: 'job' },
];

/** A kind's name in the page's language (`access.workspaceOffer.kinds`). */
export function useOfferKindLabel(): (kind: OfferKind) => string {
  const t = useTranslations('access.workspaceOffer.kinds');
  return useMemo(() => (kind: OfferKind) => t(kind), [t]);
}

/** The item name that offers a module whole. */
export const WHOLE_MODULE = '*';

/** Whether the policy a page reads narrows by its sections (`allow_list`, the offer's or the
 *  access levels'): false for an access policy in an older form, whose items all read as
 *  allowed and are not switched. */
export const isAllowList = (state: { allow_list?: boolean } | null | undefined) => state?.allow_list !== false;

export type OfferItem = { module: string; name: string };

export type OfferState = {
  workspace_id: string;
  scope: string;
  /** "<W> access"; null for a workspace that has none yet. */
  access_policy: { id: string; name: string; owner_scope: string } | null;
  /** The policy read: "<W> access" by default, or another policy of the workspace. */
  policy?: { id: string; name: string; owner_scope: string } | null;
  /** The policies that may be read so ("<W> access" first). */
  policies?: { id: string; name: string; owner_scope: string }[];
  /** IAM lets the caller update "<W> access". */
  editable: boolean;
  /** False for an access policy in an older form (a wildcard ceiling the access migration
   *  converts): it narrows nothing, everything is allowed, and a write of its items is refused
   *  (409). Absent: an allow-list (`isAllowList`). */
  allow_list?: boolean;
  whole_module: string;
  offered: Record<OfferKind, OfferItem[]> & {
    /** The sources of the search it offers: a feature (`chat`...) or `web.<engine>`. */
    search_sources?: string[];
  };
  /** The files it gives outside it; no Organization Files row for a workspace in no organization. */
  files?: FileRow[];
  my_files?: MyFiles;
  /** The Graphs part, as Settings › Graphs edits it: shown here, not changed. */
  graphs?: GraphsSummary;
  /** The Models part: the chat models it uses and its default. */
  models?: ModelsPart;
  /** The Maps part, as Settings › Maps edits it: shown here, not changed. */
  maps?: MapsSummary;
  /** The ontology files it offers; null where the deployment has no ontology. */
  ontologies?: OfferOntologies | null;
  /** What the policies above allow of the modules ("<O> access" for "<W> access"):
   *  a workspace's settings show and offer that alone. Null (or absent): nothing bounds it. */
  ceiling?: Record<OfferKind, OfferItem[]> | null;
  /** Each search source a policy above closes, by the nearest closing it (#1913). */
  search_sources_closed?: Record<string, string>;
};

/** The model naming every model (the people's model sets decide which). */
export const EVERY_MODEL = '*';

/** The chat models a workspace uses, its default, and those the caller may pick from. */
export type ModelsPart = {
  /** `['*']` for every model, else the canonical ids it uses. */
  offered: string[];
  /** What an agent on a model it does not offer switches to; required for a list. */
  default: string | null;
  every: boolean;
  /** The chat models the caller may list. */
  available: string[];
  /** The models the policies above let be named (a workspace's organization's access); null (or
   *  absent) when none names some only (#1913). */
  ceiling?: string[] | null;
  /** The nearest policy above naming some models only: every model (`*`) is closed here. */
  every_closed_by?: string | null;
  /** Each model listed that a policy above closes, by its name. */
  closed?: Record<string, string>;
};

/** The setting after a change: every model, or a list that keeps a default among it. */
export function modelsAfter(
  part: ModelsPart,
  change: { every: true } | { every: false } | { model: string; on: boolean } | { default: string },
): { models: string[]; default: string | null } {
  if ('every' in change && change.every) return { models: [EVERY_MODEL], default: null };
  const current = part.every ? [] : part.offered;
  if ('every' in change) {
    const first = part.default ?? part.available[0] ?? null;
    return first ? { models: [first], default: first } : { models: [EVERY_MODEL], default: null };
  }
  if ('default' in change) return { models: current, default: change.default };
  const models = change.on ? [...new Set([...current, change.model])].sort() : current.filter((m) => m !== change.model);
  const kept = part.default && models.includes(part.default) ? part.default : (models[0] ?? null);
  return { models, default: kept };
}

/** An ontology file of the deployment, as the offer names it; or a ref no file answers to. */
export type OntologyRow = {
  /** Its id in the catalog (`core:bfo.ttl`), what a change names. */
  id: string;
  label: string;
  module: string | null;
  offered: boolean;
  /** False: a ref of the offer no file of the deployment answers to (removable). */
  available: boolean;
  /** The caller may assign it here (`nexus:AssignOntology` in the workspace's organization). */
  assignable: boolean;
  /** A policy above (a workspace's organization's access) does not offer it (#1913): never given
   *  here, still taken back. */
  closed_above?: boolean;
  editable: boolean;
  reason: string | null;
  /** The platform ontology (#2234): every workspace reads it, no offer gives it or takes it out. */
  platform?: boolean;
};

/** The Ontologies part: the offer's refs as written, a row per file, or why they are not listed;
 *  `every`: every file allowed, the later ones too (an organization's access, or a workspace's
 *  `*`, #2016); `every_closed_by`: the nearest policy above naming some files only. */
export type OfferOntologies = {
  offered: string[];
  every?: boolean;
  every_closed_by?: string | null;
  rows: OntologyRow[];
  error: string | null;
};

/** What the offer gives of the graphs outside the workspace, and closes of its own. */
export type GraphsSummary = {
  /** Graphs given to read (those given to write included). */
  read: number;
  /** Graphs given to write (a Viewer still only reads). */
  write: number;
  /** Every graph of its organization, the ones made later included. */
  read_all: boolean;
  /** Every graph of its organization is written too. */
  write_all?: boolean;
  /** Its own graphs are offered (false: excluded). */
  include_owned: boolean;
  /** Its members may create graphs. */
  allow_create: boolean;
};

/** The Graphs part in words, one message each. */
export function graphsSummaryLines(graphs: GraphsSummary): Message[] {
  const lines = [
    graphs.read === 0
      ? msg('access.workspaceOffer.graphs.none')
      : msg('access.workspaceOffer.graphs.given', { read: graphs.read, write: graphs.write }),
  ];
  if (graphs.read_all) lines.push(msg('access.workspaceOffer.graphs.readAll'));
  if (graphs.read_all && graphs.write_all) lines.push(msg('access.workspaceOffer.graphs.writeAll'));
  if (!graphs.include_owned) lines.push(msg('access.workspaceOffer.graphs.ownExcluded'));
  if (!graphs.allow_create) lines.push(msg('access.workspaceOffer.graphs.createClosed'));
  return lines;
}

/** Where the Graphs part is changed. */
export const graphsSettingsHref = (workspaceId: string) =>
  `/workspace/${encodeURIComponent(workspaceId)}/settings/graphs`;

/** What the offer gives of one kind of Maps item the workspace does not own. */
export type MapsKindSummary = {
  /** Every one of the platform, the ones added later too. */
  every: boolean;
  /** Those of the platform given by name. */
  named: number;
  /** Those of the platform it does not use, though every one is given. */
  closed: number;
  /** Those other workspaces share with it. */
  shared: number;
};

/** The Maps part: the platform's feeds and basemaps it uses, and those shared with it. */
export type MapsSummary = { feeds: MapsKindSummary; basemaps: MapsKindSummary };

function mapsKindLines(kind: MapsKindSummary, of: 'feeds' | 'basemaps'): Message[] {
  const lines: Message[] = [];
  if (kind.every) lines.push(msg(`access.workspaceOffer.maps.${of}.every`));
  else if (kind.named > 0) lines.push(msg(`access.workspaceOffer.maps.${of}.named`, { count: kind.named }));
  else lines.push(msg(`access.workspaceOffer.maps.${of}.none`));
  if (kind.every && kind.closed > 0) lines.push(msg(`access.workspaceOffer.maps.${of}.closed`, { count: kind.closed }));
  if (kind.shared > 0) lines.push(msg(`access.workspaceOffer.maps.${of}.shared`, { count: kind.shared }));
  return lines;
}

/** The Maps part in words, one message each: its feeds, then its basemaps. */
export function mapsSummaryLines(maps: MapsSummary): Message[] {
  return [...mapsKindLines(maps.feeds, 'feeds'), ...mapsKindLines(maps.basemaps, 'basemaps')];
}

/** Where the Maps part is changed (Settings › Maps, each item's Access). */
export const mapsSettingsHref = (workspaceId: string) =>
  `/workspace/${encodeURIComponent(workspaceId)}/settings/maps`;

export type OfferChange = { kind: OfferKind; module: string; name: string; offered: boolean };

/** What a file section gives: nothing, reading, or reading and writing (a Viewer still only reads). */
export type FileMode = 'off' | 'read' | 'write';
export type FileKey = 'org_files' | 'platform_files' | 'system_files';

/** A section of files the workspace gives outside it (`GivenOrgFiles`...). */
export type FileRow = {
  key: FileKey;
  label: string;
  mode: FileMode;
  /** Every mode the section has (System Files: Off and Read). */
  modes: FileMode[];
  /** The modes the caller may choose: those they hold, and any narrower than the current one. */
  choices: FileMode[];
  editable: boolean;
  reason: string | null;
};

/** My Files: a setting of the deployment, not of the workspace. */
export type MyFiles = { members: 'write'; viewers: 'read' | 'none' };

export class OfferError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = 'OfferError';
    this.status = status;
  }
}

type Fetcher = (url: string, options?: RequestInit) => Promise<Response>;

/** A refusal with no words of its own: a message of the catalog (a `UserError`), with its status. */
class OfferRefusal extends UserError {
  readonly status: number;

  constructor(text: Message, status: number) {
    super(text);
    this.status = status;
  }
}

async function failure(response: Response, fallback: Message): Promise<OfferError | OfferRefusal> {
  let detail = '';
  try {
    const raw = (await response.json())?.detail;
    if (typeof raw === 'string') detail = raw;
    else if (Array.isArray(raw) && raw[0]?.msg) detail = String(raw[0].msg);
  } catch {
    // no JSON body
  }
  if (detail) return new OfferError(detail, response.status);
  return new OfferRefusal(response.status === 403 ? msg('access.offer.apiErrors.forbidden') : fallback, response.status);
}

export function createOfferApi(fetcher: Fetcher = authFetch) {
  // A workspace's id, or `org:<id>` for an organization's access (Organization › Access).
  const path = (workspaceId: string) => `${targetApiPath(workspaceId)}/offer`;
  // `?policy=<id>`: another policy of the workspace, edited as its offer is (Access › Modules).
  const of = (policyId?: string | null) => (policyId ? `?policy=${encodeURIComponent(policyId)}` : '');
  return {
    read: async (workspaceId: string, policyId?: string | null): Promise<OfferState> => {
      const response = await fetcher(`${path(workspaceId)}${of(policyId)}`);
      if (!response.ok) throw await failure(response, msg('access.offer.apiErrors.read', { status: response.status }));
      return (await response.json()) as OfferState;
    },
    /** One write of "<W> access": every change or none (403, 422 name why). */
    save: async (workspaceId: string, changes: OfferChange[], policyId?: string | null): Promise<OfferState> => {
      const response = await fetcher(`${path(workspaceId)}${of(policyId)}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ changes }),
      });
      if (!response.ok) throw await failure(response, msg('access.offer.apiErrors.save', { status: response.status }));
      return (await response.json()) as OfferState;
    },
    /** Offer or stop offering sources of the search, in one write of "<W> access" (or `policyId`). */
    saveSearchSources: async (
      workspaceId: string,
      changes: Record<string, boolean>,
      policyId?: string | null,
    ): Promise<OfferState> => {
      const response = await fetcher(`${path(workspaceId)}/search-sources${of(policyId)}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ changes }),
      });
      if (!response.ok) throw await failure(response, msg('access.offer.apiErrors.saveSearchSources', { status: response.status }));
      return (await response.json()) as OfferState;
    },
    /** The chat models the workspace uses (`['*']`: every one) and its default model (`policyId`:
     *  another policy of the workspace, what it grants). */
    saveModels: async (
      workspaceId: string,
      models: string[],
      defaultModel: string | null,
      policyId?: string | null,
    ): Promise<OfferState> => {
      const response = await fetcher(`${path(workspaceId)}/models${of(policyId)}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ models, default: defaultModel }),
      });
      if (!response.ok) throw await failure(response, msg('access.offer.apiErrors.saveModels', { status: response.status }));
      return (await response.json()) as OfferState;
    },
    /** Give (or stop giving) files outside the workspace, in one write of "<W> access" (or `policyId`). */
    saveFiles: async (
      workspaceId: string,
      changes: Partial<Record<FileKey, FileMode>>,
      policyId?: string | null,
    ): Promise<OfferState> => {
      const response = await fetcher(`${path(workspaceId)}/files${of(policyId)}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(changes),
      });
      if (!response.ok) throw await failure(response, msg('access.offer.apiErrors.saveFiles', { status: response.status }));
      return (await response.json()) as OfferState;
    },
    /** Offer or stop offering ontology files (`{row id: offered}`), in one write of "<W> access"
     *  (an organization's access: every file, or those named). */
    saveOntologies: async (workspaceId: string, changes: Record<string, boolean>): Promise<OfferState> => {
      const response = await fetcher(`${path(workspaceId)}/ontologies`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ changes }),
      });
      if (!response.ok) throw await failure(response, msg('access.offer.apiErrors.saveOntologies', { status: response.status }));
      return (await response.json()) as OfferState;
    },
  };
}

export type OfferApi = ReturnType<typeof createOfferApi>;
