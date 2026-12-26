'use client';

import { StatusLine } from '@/components/ui/status-line';
import { WORKSPACE_PAGE_DESCRIPTIONS } from '@/components/settings/settings-page-descriptions';
import { Suspense, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useParams, useSearchParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { UserError, msg, useText, type Message, type Text } from '@/i18n/message';
import { useWorkspaceSettingsText } from '@/components/shell/settings-nav';
import { policyOfSearch } from '@/components/settings/settings-policy';
import { WorkspacePolicyPicker } from '@/components/settings/settings-policy-picker';
import { authFetch } from '@/stores/auth';
import { getApiUrl } from '@/lib/config';
import { invalidateGraphExplorer } from '@/stores/graph-explorer';
import { useOntologyStore } from '@/stores/ontology';
import { Checkbox } from '@/components/ui/checkbox';
import { SettingsPageHeader, SettingsTableToolbar } from '@/components/settings/settings-ui';
import { Loading } from '@/components/ui/spinner';
import { Notice } from '@/components/ui/notice';
import { Card } from '@/components/ui/card';
import {
  SettingsTableClear,
  SettingsTableHead,
  SettingsTableNoMatch,
  useSettingsTable,
} from '@/components/settings/users-table/settings-table';
import { TablePager } from '@/components/settings/users-table/table-pager';
import { UsersExportMenu } from '@/components/settings/users-table/users-table-actions';
import { downloadTableExport, type UsersExportFormat } from '@/components/settings/users-table/users-table-export';
import {
  BulkBar,
  SelectAllCell,
  SelectRowCell,
  onOffActions,
  useRowSelection,
  type BulkAction,
} from '@/components/settings/bulk-access';
import {
  graphLevelFits,
  resourceCellValues,
  resourceColumns,
  resourceExportHeaders,
  resourceExportRow,
  resourceRows,
  resourceSearchTexts,
  withGraphLevel,
  withOntologies,
  type GraphLevel,
  type ResourceHeading,
  type ResourceText,
  type ResourceEntry as Entry,
  type ResourceKind as Kind,
  type ResourcePolicy as Policy,
} from './resource-access-model';

const GRAPH_LEVELS = ['read', 'edit', 'none'] as const;

/** What an error says: a message of the catalog, the API's words, or `fallback`. */
const failure = (e: unknown, fallback: Message): Text =>
  e instanceof UserError ? e.text : e instanceof Error ? e.message : fallback;

type Snapshot = {
  data: Policy;
  revision: number;
  updated_by: string | null;
  catalog: Entry[];
};

export function ResourceAccessPage({ kind }: { kind: Kind }) {
  return (
    <Suspense fallback={<Loading />}>
      <ResourceAccessRoute kind={kind} />
    </Suspense>
  );
}

function ResourceAccessRoute({ kind }: { kind: Kind }) {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const policy = policyOfSearch(useSearchParams());
  return (
    <ResourceAccessEditor
      key={`${workspaceId}:${kind}`}
      workspaceId={workspaceId}
      kind={kind}
      policyPicked={!!policy}
      picker={<WorkspacePolicyPicker workspaceId={workspaceId} row />}
    />
  );
}

/**
 * Settings › Ontologies and Settings › Graphs: what the workspace is given, a table of switches.
 * Each change (a row, an option) is saved at once with the revision read, and said; the rows
 * selected change together, asked first.
 */
export function ResourceAccessEditor({
  workspaceId,
  kind,
  policyPicked = false,
  picker,
}: {
  workspaceId: string;
  kind: Kind;
  /** Another policy than "<W> access" is picked atop the page: these assignments are
   *  the workspace's own (no policy of it holds them), which the page says. */
  policyPicked?: boolean;
  /** Under the page's words: the Policy picker of the workspace's Features pages. */
  picker?: ReactNode;
}) {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const t = useTranslations('settings.workspace.shared.resourceAccess');
  const tc = useTranslations('common');
  const tm = useTranslations('settings.workspace.shared.moduleItems');
  const text = useText();
  const [error, setError] = useState<Text>('');
  const [notice, setNotice] = useState('');
  const pending = useRef<AbortController | undefined>(undefined);
  const title = useWorkspaceSettingsText().item(kind);
  const noun = t(`kinds.${kind}.noun`);
  const plural = (count: number) => t(`kinds.${kind}.nouns`, { count });
  const levelLabel = (level: GraphLevel) => t(`graphLevels.${level}`);
  const words: ResourceText = useMemo(
    () => ({
      access: (access) => t(`access.${access}`),
      yesNo: (value) => (value ? tc('yes') : tc('no')),
      availability: (available) => (available ? t('available') : t('unavailable')),
    }),
    [t, tc]
  );
  const heading = useCallback(
    (id: ResourceHeading) =>
      id === 'description' ? tc('description') : id === 'enabled' ? tc('enabled') : t(`columns.${id}`),
    [t, tc]
  );
  /** The batch actions: enable or disable the ontologies selected; one level for the graphs. */
  const bulkActions: BulkAction[] =
    kind === 'ontologies'
      ? onOffActions({ on: tm('enable'), off: tm('disable') })
      : GRAPH_LEVELS.map((level) => ({
          id: level,
          label: levelLabel(level),
          question: (count, nouns) => t('giveLevel', { level: levelLabel(level), count, noun: nouns }),
          detail: () => t('levelDetail'),
          confirm: levelLabel(level),
        }));
  const endpoint = `${getApiUrl()}/api/workspaces/${encodeURIComponent(workspaceId)}/resource-access/${kind}`;

  const request = useCallback(
    async (method: 'GET' | 'PUT', body?: object) => {
      pending.current?.abort();
      const controller = new AbortController();
      pending.current = controller;
      const response = await authFetch(endpoint, {
        method,
        signal: controller.signal,
        headers: { 'Content-Type': 'application/json' },
        body: body ? JSON.stringify(body) : undefined,
      });
      if (!response.ok) {
        if (response.status === 409)
          throw new UserError(msg('settings.workspace.shared.resourceAccess.conflict'));
        const payload = await response.json().catch(() => ({}));
        const detail = typeof payload.detail === 'string' ? payload.detail : null;
        // A refusal that names what may not be assigned (an ontology, a graph) says so.
        if (detail) throw new Error(detail);
        if (response.status === 403)
          throw new UserError(msg('settings.workspace.shared.resourceAccess.forbidden'));
        throw new UserError(msg('settings.workspace.shared.resourceAccess.saveOrLoadFailed'));
      }
      const data: Snapshot = await response.json();
      if (controller.signal.aborted)
        throw new DOMException('Aborted', 'AbortError');
      setSnapshot(data);
    },
    [endpoint],
  );

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    setNotice('');
    try {
      await request('GET');
    } catch (e) {
      if (!(e instanceof DOMException && e.name === 'AbortError'))
        setError(failure(e, msg('settings.workspace.shared.resourceAccess.loadFailed')));
    } finally {
      setLoading(false);
    }
  }, [request]);
  useEffect(() => {
    void load();
    return () => pending.current?.abort();
  }, [load]);

  const policy: Policy = useMemo(() => snapshot?.data ?? {}, [snapshot]);

  /** One write of `next` at the revision read, then what it did said in `done`. */
  async function commit(next: Policy, done: string) {
    if (!snapshot) return;
    setSaving(true);
    setError('');
    setNotice('');
    try {
      await request('PUT', { revision: snapshot.revision, policy: next });
      invalidateGraphExplorer();
      window.dispatchEvent(new Event('graph-list-update'));
      useOntologyStore.setState((state) => ({
        items: [],
        graphRefreshTrigger: state.graphRefreshTrigger + 1,
      }));
      setNotice(done);
    } catch (e) {
      if (!(e instanceof DOMException && e.name === 'AbortError'))
        setError(failure(e, msg('settings.workspace.shared.resourceAccess.saveFailed')));
    } finally {
      setSaving(false);
    }
  }

  const changeOption = (changes: Partial<Policy>, done: string) => void commit({ ...policy, ...changes }, done);
  const catalog = useMemo(() => snapshot?.catalog || [], [snapshot]);
  const rows = useMemo(() => resourceRows(kind, catalog, policy), [kind, catalog, policy]);
  const nameOf = (id: string) => catalog.find((item) => item.id === id)?.name ?? id;
  const toggleOntology = (id: string, checked: boolean) =>
    void commit(withOntologies(policy, [id], checked), t('toggled', { name: nameOf(id), on: String(checked) }));
  /** Read unticked: no access; Edit ticked: read and edit; Edit unticked: read only. */
  const toggleGraph = (id: string, access: 'read' | 'write', checked: boolean) => {
    const level: GraphLevel = access === 'read' ? (checked ? 'read' : 'none') : checked ? 'edit' : 'read';
    void commit(withGraphLevel(policy, [id], level), t('graphLevelSet', { name: nameOf(id), level: levelLabel(level) }));
  };
  const columns = useMemo(() => resourceColumns(kind, heading), [kind, heading]);
  // 20 a page: the search and the filters reach every row, and a change of them goes back to
  // the first page (a checkbox ticked under a filter does not).
  const table = useSettingsTable({
    rows,
    columns,
    cellValues: (row, column) => resourceCellValues(row, column, words),
    searchTexts: (row) => resourceSearchTexts(row, words),
    initialSort: 'name',
  });
  const shown = table.shown;
  // One total: how many ontologies or graphs (the columns say which are enabled, read, edited).
  const total = t(`kinds.${kind}.count`, { count: catalog.length });
  // The rows checked for a batch change (the rows shown: select all takes them).
  const selection = useRowSelection(useMemo(() => shown.map((row) => row.id), [shown]));
  const selectedRows = () => rows.filter((row) => selection.selected.has(row.id));
  /** The selected rows an action fits (a graph read through "every graph" or owned: none). */
  const fitting = (id: string) =>
    kind === 'ontologies'
      ? selectedRows().filter((row) => !row.platform)
      : selectedRows().filter((row) => graphLevelFits(row, id as GraphLevel, policy));
  const applyBulk = async (id: string) => {
    const picked = fitting(id);
    if (kind === 'ontologies') {
      const on = id === 'on';
      const changed = picked.filter((row) => row.enabled !== on).length;
      await commit(
        withOntologies(policy, picked.map((row) => row.id), on),
        t('bulkToggled', { count: changed, noun: plural(changed), on: String(on) }),
      );
      return;
    }
    const level = id as GraphLevel;
    await commit(
      withGraphLevel(policy, picked.map((row) => row.id), level),
      t('bulkLevel', { count: picked.length, noun: plural(picked.length), level: levelLabel(level) }),
    );
  };

  const exportShown = (format: UsersExportFormat) => {
    const date = new Date().toISOString().slice(0, 10);
    downloadTableExport(
      resourceExportHeaders(kind, heading),
      shown.map((row) => resourceExportRow(kind, row, words)),
      format,
      `${kind}_${date}`,
      title,
    );
  };

  return (
    <section className="space-y-6" aria-busy={loading || saving}>
      <SettingsPageHeader
        title={title}
        badge={snapshot ? total : undefined}
        description={
          kind === 'ontologies'
            ? WORKSPACE_PAGE_DESCRIPTIONS['/settings/ontologies']
            : WORKSPACE_PAGE_DESCRIPTIONS['/settings/graphs']
        }
        actions={<UsersExportMenu onExport={exportShown} disabled={shown.length === 0} />}
      />
      {picker}
      {policyPicked && (
        <Notice tone="info">
          <span data-policy-note="">
            {t(`kinds.${kind}.policyNote`)}
          </span>
        </Notice>
      )}
      {error && (
        <Notice tone="error">
          <span role="alert">{text(error)}</span>
        </Notice>
      )}
      <StatusLine marker="resource-notice">{notice}</StatusLine>
      {loading ? (
        <Loading label={t(`kinds.${kind}.loading`)} />
      ) : (
        snapshot && (
          <div className="space-y-4">
            {kind === 'ontologies' && (
              <Card title={t('options')}>
                <fieldset className="flex flex-col gap-2.5" disabled={saving}>
                  <Checkbox
                    checked={!!policy.every}
                    onCheckedChange={(checked) =>
                      changeOption(
                        { every: checked },
                        checked ? t('everyOn') : t('everyOff'),
                      )
                    }
                    label={t('every')}
                  />
                </fieldset>
              </Card>
            )}
            {kind === 'graphs' && (
              <Card title={t('options')}>
                <fieldset className="flex flex-col gap-2.5" disabled={saving}>
                  <Checkbox
                    checked={!!policy.read_all}
                    onCheckedChange={(checked) =>
                      changeOption(
                        { read_all: checked, write_all: checked && !!policy.write_all },
                        t('readAllDone', { on: String(checked) }),
                      )
                    }
                    label={t('readAll')}
                  />
                  <Checkbox
                    checked={!!policy.read_all && !!policy.write_all}
                    disabled={!policy.read_all}
                    onCheckedChange={(checked) =>
                      changeOption({ write_all: checked }, t('editAllDone', { on: String(checked) }))
                    }
                    label={t('editAll')}
                    data-graphs-write-all=""
                  />
                  <Checkbox
                    checked={!!policy.include_owned}
                    onCheckedChange={(checked) =>
                      changeOption(
                        { include_owned: checked, allow_create: checked && policy.allow_create },
                        t('includeOwnedDone', { on: String(checked) }),
                      )
                    }
                    label={t('includeOwned')}
                  />
                  <Checkbox
                    checked={!!policy.allow_create && !!policy.include_owned}
                    disabled={!policy.include_owned}
                    onCheckedChange={(checked) =>
                      changeOption({ allow_create: checked }, t('allowCreateDone', { on: String(checked) }))
                    }
                    label={t('allowCreate')}
                  />
                </fieldset>
              </Card>
            )}
            <SettingsTableToolbar
              search={table.search}
              onSearchChange={table.setSearch}
              searchPlaceholder={t(`kinds.${kind}.search`)}
              // No count above the search: the badge says how many, the pager how many are shown.
              meta={<SettingsTableClear table={table} />}
            />
            <BulkBar
              selection={selection}
              noun={noun}
              plural={plural(2)}
              actions={bulkActions}
              onApply={applyBulk}
              skippedFor={(id) => selection.selected.size - fitting(id).length}
              change={tm('thisChange')}
              disabled={saving}
            />
            <div className="org-settings-users-table-wrap">
              <table className="org-settings-users-table">
                <SettingsTableHead
                  table={table}
                  leading={
                    <SelectAllCell
                      selection={selection}
                      keys={shown.map((row) => row.id)}
                      noun={noun}
                      disabled={saving}
                    />
                  }
                />
                <tbody>
                  {catalog.length === 0 ? (
                    <tr>
                      <td colSpan={columns.length + 1} className="org-settings-users-no-match">
                        {t('noResources')}
                      </td>
                    </tr>
                  ) : (
                    shown.length === 0 && <SettingsTableNoMatch colSpan={columns.length + 1} noun={t(`kinds.${kind}.plural`)} />
                  )}
                  {table.paged.pageRows.map((item) => {
                    const owned = item.ownedIncluded;
                    return (
                      <tr key={item.id} data-resource={item.id}>
                        <SelectRowCell selection={selection} rowKey={item.id} label={item.name} disabled={saving} />
                        <td>
                          <p className="break-words font-medium">{item.name}</p>
                          <p dir="auto" className="break-words text-xs text-muted-foreground own-direction">{item.description}</p>
                          {item.organizationShared && (
                            <p className="text-xs text-muted-foreground" data-organization-shared="">
                              {t('organizationShared')}
                            </p>
                          )}
                          {!item.available && (
                            <p className="text-xs text-amber-600 dark:text-amber-400">
                              {t('unavailableNote')}
                            </p>
                          )}
                          {item.platform && (
                            <p className="text-xs text-muted-foreground" data-platform-ontology="">
                              {text(msg('settings.workspace.ontologies.notes.platform'))}
                            </p>
                          )}
                        </td>
                        {kind === 'ontologies' ? (
                          <td>
                            <Checkbox
                              aria-label={t('enableItem', { name: item.name })}
                              checked={item.enabled}
                              disabled={saving || !!item.platform}
                              onCheckedChange={(checked) => toggleOntology(item.id, checked)}
                            />
                          </td>
                        ) : (
                          <>
                            <td>
                              <Checkbox
                                aria-label={t('readItem', { name: item.name })}
                                title={
                                  policy.read_all
                                    ? t('includedByReadAll')
                                    : owned
                                      ? t('includedOwned')
                                      : item.organizationShared
                                        ? t('sharedByOrganization')
                                        : undefined
                                }
                                checked={item.readable}
                                disabled={saving || !!policy.read_all || owned || item.organizationShared}
                                onCheckedChange={(checked) => toggleGraph(item.id, 'read', checked)}
                              />
                            </td>
                            <td>
                              <Checkbox
                                aria-label={t('editItem', { name: item.name })}
                                title={
                                  item.read_only
                                    ? t('schemaReadOnly')
                                    : owned
                                      ? t('includedOwned')
                                      : policy.read_all && policy.write_all
                                        ? t('includedByEditAll')
                                        : undefined
                                }
                                checked={item.editable}
                                disabled={saving || item.read_only || owned || (!!policy.read_all && !!policy.write_all)}
                                onCheckedChange={(checked) => toggleGraph(item.id, 'write', checked)}
                              />
                            </td>
                          </>
                        )}
                        <td className={item.available ? 'text-muted-foreground' : 'text-amber-600 dark:text-amber-400'}>
                          {item.available ? t('available') : t('unavailable')}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <TablePager total={shown.length} paged={table.paged} />
            <p className="text-xs leading-relaxed text-muted-foreground">
              {t('footer', { saved: String(!!snapshot.updated_by), graphs: String(kind === 'graphs') })}
            </p>
          </div>
        )
      )}
    </section>
  );
}
