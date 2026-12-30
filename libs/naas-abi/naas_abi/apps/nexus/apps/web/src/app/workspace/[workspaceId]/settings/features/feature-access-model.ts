/**
 * Settings › Features (`GET` / `PUT /api/workspaces/{id}/feature-access`): whether the workspace
 * offers each feature, as the API answers it, the changes a save sends, and the table's columns
 * (search, sort, filter, export, as Settings › Users). Pure: the view is `feature-access.tsx`. A feature is part of the workspace's offer, "<W> access" (S3, #1586):
 * Everyone puts it in, Nobody takes it out. Only… is gone: an exception for some people is a group
 * holding a policy. What may be changed is IAM's answer (`editable`, `reason`), never a role.
 *
 * The table has one Access column (None, Read, Write, Admin): None takes the feature out (Nobody)
 * and caps it at None, any other level puts it in (Everyone) at that level (`levelPlan`). A
 * feature taken out shows None whatever level is stored (`shownLevel`).
 */
import { ownerHref } from '@/components/access/policies/policy-owners';
import type { SettingsColumn } from '@/components/settings/users-table/settings-table';
import { msg, type Message, type Text } from '@/i18n/message';
import { LEVEL_LABELS, type AccessLevel } from '@/lib/access-model/access-levels';

/** Shows a `Text` in the page's language (`useText()`). */
export type ShowText = (text: Text) => string;

export type FeatureChoice = 'everyone' | 'nobody';
type ChoiceText = { value: FeatureChoice; label: Message; hint: Message };
const choice = (value: FeatureChoice, kind: 'offer' | 'grant'): ChoiceText => ({
  value,
  label: msg(`settings.workspace.features.choices.${kind}.${value}.label`),
  hint: msg(`settings.workspace.features.choices.${kind}.${value}.hint`),
});
export const FEATURE_CHOICES: ChoiceText[] = [choice('everyone', 'offer'), choice('nobody', 'offer')];

export type PrincipalRef = { id: string; kind: string; name: string };
export type PolicyRef = { id: string; name: string; owner_scope: string };
/** Another policy naming the feature here: it grants or denies it beside the choice. */
export type OtherPolicy = PolicyRef & { effect: 'Allow' | 'Deny'; attached: boolean };

/** The levels of a workspace, the highest first, as the API names them. */
export type FeatureLevel = 'admin' | 'member' | 'viewer' | 'external_viewer';

export type FeatureRow = {
  key: string;
  label: string;
  choice: FeatureChoice;
  /** The levels that have the feature where it is offered. Absent from an older server. */
  levels?: FeatureLevel[];
  /** Always empty now (Only… is gone); kept as the API answers it. */
  principals: PrincipalRef[];
  /** The feature's policy, once a save made it. */
  policy: PolicyRef | null;
  /** Its policy was changed on its page: shown, never rewritten from here. */
  hand_edited: boolean;
  /** Whether the workspace's access policy (and those above it) allow the feature. */
  offered: boolean;
  /** Whether the caller holds the feature here (what they may grant). */
  held: boolean;
  editable: boolean;
  reason: string | null;
  also: OtherPolicy[];
};

export type FeatureAccessState = {
  workspace_id: string;
  scope: string;
  access_policy: PolicyRef | null;
  /** The policy edited: "<W> access" (the workspace's offer) by default, or another policy of
   *  the workspace (what it grants its holders, within the offer). */
  policy?: PolicyRef | null;
  /** The policies that may be edited ("<W> access" first). */
  policies?: PolicyRef[];
  members_group: PrincipalRef | null;
  can: { create: boolean; attach: boolean; detach: boolean; widen: boolean };
  features: FeatureRow[];
  /** After a save: the features IAM (or the row's rules) refused, with why. */
  errors?: Record<string, string>;
};

export type FeatureDraft = { choice: FeatureChoice };
export type FeatureChange = { feature: string; choice: FeatureChoice };

export function draftOf(row: FeatureRow): FeatureDraft {
  return { choice: row.choice };
}

/** The rows by name, A to Z. */
export function sortedRows(rows: FeatureRow[]): FeatureRow[] {
  return [...rows].sort((a, b) => a.label.localeCompare(b.label, undefined, { sensitivity: 'base' }));
}

/** What a save sends: each row whose draft is not what it holds. */
export function changesFrom(rows: FeatureRow[], drafts: Record<string, FeatureDraft>): FeatureChange[] {
  return rows.flatMap((row) => {
    const draft = drafts[row.key];
    if (!draft || draft.choice === row.choice) return [];
    return [{ feature: row.key, choice: draft.choice }];
  });
}

/** The choices of another policy than "<W> access": what it grants whoever holds it. */
export const GRANT_CHOICES: ChoiceText[] = [choice('everyone', 'grant'), choice('nobody', 'grant')];

/** Whether the state is "<W> access", the workspace's offer (not another policy of it). */
export function editsOffer(state: Pick<FeatureAccessState, 'policy' | 'access_policy'> | null): boolean {
  return !state?.policy || !state.access_policy || state.policy.id === state.access_policy.id;
}

/** Each choice of a row and whether it can be picked: an editable row; a feature the ceiling
 *  does not offer can only be taken back (Nobody). Another policy than the offer says Granted. */
export function choicesOf(
  row: FeatureRow,
  offer = true,
): (ChoiceText & { enabled: boolean })[] {
  return (offer ? FEATURE_CHOICES : GRANT_CHOICES).map((choice) => ({
    ...choice,
    enabled: row.editable && (row.offered || choice.value === 'nobody'),
  }));
}

/** The level a row shows: None for a feature taken out (Nobody), whatever level is stored, since
 *  nobody uses it; otherwise its level (null while the levels are not read). */
export function shownLevel(choice: FeatureChoice, level: AccessLevel | null): AccessLevel | null {
  return choice === 'nobody' ? 'none' : level;
}

const WHO: Record<FeatureLevel, Message> = {
  admin: msg('settings.workspace.features.who.admin'),
  member: msg('settings.workspace.features.who.member'),
  viewer: msg('settings.workspace.features.who.viewer'),
  external_viewer: msg('settings.workspace.features.who.external_viewer'),
};

/** Who gets a feature, by name: the levels that have it, or nobody for one taken out (its access
 *  None). Empty when an older server does not say. */
export function whoGets(row: Pick<FeatureRow, 'choice' | 'levels'>, level: AccessLevel | null): Message[] {
  if (shownLevel(row.choice, level) === 'none') return [msg('settings.workspace.features.choices.offer.nobody.label')];
  return (row.levels ?? []).flatMap((name) => WHO[name] ?? []);
}

/** The levels a row may be set to: every one it has while it may be offered (`choicesOf`), only
 *  None for a feature the ceiling does not offer, none for a read-only row. */
export function pickableLevels(row: FeatureRow, levels: AccessLevel[], offer = true): AccessLevel[] {
  const can = (value: FeatureChoice) => choicesOf(row, offer).find((c) => c.value === value)?.enabled ?? false;
  return levels.filter((level) => can(level === 'none' ? 'nobody' : 'everyone'));
}

/** What a save sends for the levels picked (`drafts`, by feature): each feature whose choice the
 *  pick changes (None → Nobody, any other level → Everyone), and each level that changes
 *  (`saved`, the level stored), None included: taken out, a feature is capped at None too. */
export function levelPlan(
  rows: FeatureRow[],
  drafts: Record<string, AccessLevel>,
  saved: (key: string) => AccessLevel | null,
): { features: FeatureChange[]; levels: Record<string, AccessLevel> } {
  const features: FeatureChange[] = [];
  const levels: Record<string, AccessLevel> = {};
  for (const row of rows) {
    const level = drafts[row.key];
    if (!level) continue;
    const choice: FeatureChoice = level === 'none' ? 'nobody' : 'everyone';
    if (choice !== row.choice) features.push({ feature: row.key, choice });
    if (level !== saved(row.key)) levels[`feature:${row.key}`] = level;
  }
  return { features, levels };
}

/** A note of a row: ours, or the API's reason (`row.reason`) as it says it. */
export type RowNote = { tone: 'info' | 'warning'; text: Text; href?: string | null; link?: Message };

/** What a row says beside its choice: the ceiling, a policy changed by hand, why it is
 *  read-only. */
export function rowNotes(row: FeatureRow, state: Pick<FeatureAccessState, 'access_policy' | 'can'>): RowNote[] {
  const notes: RowNote[] = [];
  if (!row.offered) {
    const access = state.access_policy;
    const widen = access && state.can.widen ? ownerHref(access.owner_scope, access.id) : null;
    notes.push({
      tone: 'warning',
      text: access
        ? msg('settings.workspace.features.notes.notOfferedBy', { name: access.name })
        : msg('settings.workspace.features.notes.notOffered'),
      ...(access && widen ? { href: widen, link: msg('settings.workspace.features.notes.widen', { name: access.name }) } : {}),
    });
  }
  if (row.hand_edited && row.policy) {
    notes.push({
      tone: 'info',
      text: msg('settings.workspace.features.notes.handEdited', { name: row.policy.name }),
      href: ownerHref(row.policy.owner_scope, row.policy.id),
      link: msg('settings.workspace.features.notes.openIt'),
    });
  } else if (!row.editable && row.reason && (row.offered || row.held)) {
    notes.push({ tone: 'info', text: row.reason });
  }
  return notes;
}

/** The other policies naming a feature, as a row lists them: what each does, Deny first. */
export function otherPolicies(row: FeatureRow): { policy: OtherPolicy; text: Message; href: string | null }[] {
  return [...row.also]
    .sort((a, b) => (a.effect === b.effect ? a.name.localeCompare(b.name) : a.effect === 'Deny' ? -1 : 1))
    .map((policy) => ({
      policy,
      text: msg('settings.workspace.features.notes.also', {
        effect: policy.effect === 'Deny' ? 'deny' : 'allow',
        name: policy.name,
        attached: policy.attached ? 'yes' : 'no',
      }),
      href: ownerHref(policy.owner_scope, policy.id),
    }));
}

/** The Nexus features a row describes (`settings.workspace.features.descriptions`). */
const DESCRIBED_FEATURES = [
  'agent_session', 'agent_session_logins', 'agents', 'apps', 'chat', 'code', 'datasets', 'documents', 'files', 'graph',
  'maps', 'marketplace', 'notifications', 'ontology', 'orchestrations', 'search', 'settings', 'sheets', 'skills', 'slides',
  'vectors', 'work',
] as const;
type DescribedFeature = (typeof DESCRIBED_FEATURES)[number];
const isDescribed = (key: string): key is DescribedFeature => (DESCRIBED_FEATURES as readonly string[]).includes(key);

/** What a Nexus feature is, as its row says it; null for a feature with no description. */
export function featureDescription(key: string): Message | null {
  return isDescribed(key) ? msg(`settings.workspace.features.descriptions.${key}`) : null;
}

/** The settings page each feature is configured on, under the workspace (`/settings/...`). */
export const FEATURE_PAGES: Record<string, string> = {
  agents: '/settings/agents',
  apps: '/settings/apps',
  chat: '/settings/models',
  datasets: '/settings/datasets',
  files: '/settings/files',
  graph: '/settings/graphs',
  maps: '/settings/maps',
  marketplace: '/settings/modules',
  ontology: '/settings/ontologies',
  orchestrations: '/settings/orchestrations',
  search: '/settings/search',
  skills: '/settings/skills',
  vectors: '/settings/vectors',
};

export function featurePage(workspaceId: string, key: string): string | null {
  const path = FEATURE_PAGES[key];
  return path ? `/workspace/${workspaceId}${path}` : null;
}

/** The columns of the features table: each sorts and filters, as Settings › Users. */
export type FeatureColumnId = 'feature' | 'description' | 'who' | 'access';
/** `offer`: the workspace's offer, which reaches each level that has the feature. Another policy
 *  gives it to whoever holds that policy: no level to name. */
export function featureColumns(text: ShowText, offer = true): SettingsColumn<FeatureColumnId>[] {
  return [
    { id: 'feature', label: text(msg('settings.workspace.features.columns.feature')) },
    { id: 'description', label: text(msg('common.description')) },
    ...(offer ? [{ id: 'who' as const, label: text(msg('settings.workspace.features.columns.who')) }] : []),
    // How far people go with it (`access-levels`): the page fills its values.
    { id: 'access', label: text(msg('settings.workspace.features.columns.access')) },
  ];
}

const describe = (key: string, text: ShowText) => {
  const description = featureDescription(key);
  return description ? text(description) : '';
};

/** What a column filter sees of a row (what it holds, not an unsaved draft: a row never leaves
 *  the table while it is being changed); `level` is its stored access level. */
export function featureCellValues(
  row: FeatureRow,
  column: FeatureColumnId,
  level: AccessLevel | null,
  text: ShowText,
): string[] {
  if (column === 'feature') return [row.label];
  if (column === 'description') return [describe(row.key, text)];
  if (column === 'who') return whoGets(row, level).map(text);
  const shown = shownLevel(row.choice, level);
  return shown ? [text(LEVEL_LABELS[shown])] : [];
}

/** What the search bar reads of a row: its name, key and description, whether it is not offered
 *  here, or changed by hand on its policy's page. */
export function featureSearchTexts(row: FeatureRow, text: ShowText): string[] {
  return [
    row.label,
    row.key,
    describe(row.key, text),
    row.offered ? '' : text(msg('settings.workspace.features.search.notOffered')),
    row.hand_edited ? text(msg('settings.workspace.features.search.handEdited')) : '',
  ];
}

export function featureExportHeaders(text: ShowText, offer = true): string[] {
  return [
    msg('settings.workspace.features.columns.feature'),
    msg('settings.workspace.features.columns.key'),
    msg('common.description'),
    msg('settings.workspace.features.columns.access'),
    msg('settings.workspace.features.columns.offeredHere'),
    ...(offer ? [msg('settings.workspace.features.columns.who')] : []),
  ].map(text);
}

/** A row of the CSV / Excel export, as the table shows it saved (`level`: its stored level). */
export function featureExportRow(row: FeatureRow, level: AccessLevel | null, text: ShowText, offer = true): string[] {
  const shown = shownLevel(row.choice, level);
  return [
    row.label,
    row.key,
    describe(row.key, text),
    shown ? text(LEVEL_LABELS[shown]) : '',
    text(msg(row.offered ? 'common.yes' : 'common.no')),
    ...(offer ? [whoGets(row, level).map(text).join(', ')] : []),
  ];
}
