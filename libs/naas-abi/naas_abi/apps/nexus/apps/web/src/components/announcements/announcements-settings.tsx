'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { useFormatter, useTranslations } from 'next-intl';
import { Megaphone, MoreHorizontal, Plus } from 'lucide-react';
import { SettingsPageHeader, SettingsTableToolbar } from '@/components/settings/settings-ui';
import {
  SettingsTableClear,
  SettingsTableHead,
  SettingsTableNoMatch,
  useSettingsTable,
  type SettingsColumn,
} from '@/components/settings/users-table/settings-table';
import { TablePager } from '@/components/settings/users-table/table-pager';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { useConfirm } from '@/components/ui/dialogs';
import { EmptyState } from '@/components/ui/empty-state';
import { Menu, type MenuEntry } from '@/components/ui/menu';
import { LoadError, Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { dateTime, type Formatter } from '@/i18n/format';
import { failureText, msg, useText, type Text } from '@/i18n/message';
import {
  announcementsChanged,
  deleteAnnouncement,
  listAnnouncements,
  moveAnnouncement,
  type Announcement,
  type AnnouncementPlace,
  type AnnouncementState,
} from '@/lib/announcements';
import { ANNOUNCEMENT_ICONS } from './announcement-bar';
import { AnnouncementDialog } from './announcement-dialog';

const STATE_BADGES = {
  draft: 'neutral',
  scheduled: 'info',
  live: 'success',
  ended: 'outline',
  withdrawn: 'outline',
} as const satisfies Record<AnnouncementState, string>;

type Column = 'title' | 'type' | 'state' | 'starts' | 'ends' | 'author';

/** When it starts to show: its own start, else its publication. */
const startOf = (row: Announcement) => row.starts_at ?? row.published_at;

/**
 * Settings › Announcements (#2366), the same page at the three levels: what was announced there,
 * the past ones too, and the dialog that writes one.
 */
export function AnnouncementsSettings({ place }: { place: AnnouncementPlace }) {
  const t = useTranslations('settings.announcements');
  const tc = useTranslations('common');
  const types = useTranslations('shell.announcements.types');
  const text = useText();
  const format = useFormatter() as Formatter;
  const { confirm, dialog: confirmDialog } = useConfirm();
  const [rows, setRows] = useState<Announcement[] | null>(null);
  const [loadError, setLoadError] = useState<Text | null>(null);
  const [error, setError] = useState<Text | null>(null);
  /** The dialog: a new announcement, or the one it edits. */
  const [writing, setWriting] = useState<Announcement | 'new' | null>(null);

  const { level } = place;
  const holder = place.level === 'platform' ? '' : place.id;
  const here = useMemo(
    () => (level === 'platform' ? { level } : { level, id: holder }) as AnnouncementPlace,
    [level, holder],
  );

  const load = useCallback(async () => {
    setLoadError(null);
    try {
      setRows(await listAnnouncements(here));
    } catch (reason) {
      setLoadError(failureText(reason, msg('settings.announcements.loadFailed')));
    }
  }, [here]);

  useEffect(() => {
    void load();
  }, [load]);

  const changed = () => {
    announcementsChanged();
    void load();
  };

  const run = async (action: Promise<void>) => {
    setError(null);
    try {
      await action;
      changed();
    } catch (reason) {
      setError(failureText(reason, msg('settings.announcements.saveFailed')));
    }
  };

  const remove = async (row: Announcement) => {
    const ok = await confirm({ title: tc('deleteNamedConfirm', { name: row.title }), confirmLabel: tc('delete') });
    if (ok) await run(deleteAnnouncement(here, row.id));
  };

  const actionsOf = (row: Announcement): MenuEntry[] => {
    const edit: MenuEntry = { id: 'edit', label: tc('edit'), onSelect: () => setWriting(row) };
    const publish: MenuEntry = {
      id: 'publish',
      label: t('publish'),
      onSelect: () => void run(moveAnnouncement(here, row.id, 'publish')),
    };
    if (row.state === 'draft') {
      return [edit, publish, { id: 'delete', label: tc('delete'), destructive: true, onSelect: () => void remove(row) }];
    }
    if (row.state === 'withdrawn') return [edit, publish];
    if (row.state === 'ended') return [edit];
    return [
      edit,
      { id: 'withdraw', label: t('withdraw'), onSelect: () => void run(moveAnnouncement(here, row.id, 'withdraw')) },
    ];
  };

  const columns = useMemo<SettingsColumn<Column>[]>(
    () => [
      { id: 'title', label: tc('title') },
      { id: 'type', label: tc('type') },
      { id: 'state', label: tc('status') },
      { id: 'starts', label: t('starts') },
      { id: 'ends', label: t('ends') },
      { id: 'author', label: t('author') },
    ],
    [t, tc],
  );
  const cell = (row: Announcement, column: Column): string => {
    if (column === 'title') return row.title;
    if (column === 'type') return types(row.type);
    if (column === 'state') return t(`states.${row.state}`);
    if (column === 'author') return row.author ?? '';
    return dateTime(format, column === 'starts' ? startOf(row) : row.ends_at);
  };
  const table = useSettingsTable<Announcement, Column>({
    rows: rows ?? [],
    columns,
    cellValues: (row, column) => [cell(row, column)],
    searchTexts: (row) => [row.title, row.message, row.author ?? ''],
    sortValue: (row, column) => {
      // A draft has no start yet: first, as what is still to do.
      if (column === 'starts') return Date.parse(startOf(row) ?? '') || Number.MAX_SAFE_INTEGER;
      return column === 'ends' ? Date.parse(row.ends_at) : cell(row, column);
    },
    initialSort: 'starts',
    initialSortDir: 'desc',
  });

  const create = (
    <Button onClick={() => setWriting('new')} data-action="create">
      <Plus size={16} aria-hidden="true" />
      {t('new')}
    </Button>
  );

  return (
    <div className="space-y-6" data-announcements-settings={level}>
      <SettingsPageHeader
        title={t('title')}
        description={t(`subtitle.${level}`)}
        actions={rows?.length ? create : null}
      />
      {error ? <Notice tone="error">{text(error)}</Notice> : null}
      {loadError ? (
        <LoadError onRetry={() => void load()}>{text(loadError)}</LoadError>
      ) : rows === null ? (
        <Loading />
      ) : rows.length === 0 ? (
        <EmptyState
          framed
          icon={<Megaphone size={24} aria-hidden="true" />}
          title={t('empty')}
          description={t('emptyHint')}
          action={create}
        />
      ) : (
        <div className="space-y-4">
          <SettingsTableToolbar
            search={table.search}
            onSearchChange={table.setSearch}
            searchPlaceholder={t('search')}
            meta={<SettingsTableClear table={table} />}
          />
          <div className="org-settings-users-table-wrap">
            <table className="org-settings-users-table">
              <SettingsTableHead table={table} trailing={<th aria-label={tc('actions')} className="w-12" />} />
              <tbody>
                {table.shown.length === 0 ? <SettingsTableNoMatch colSpan={columns.length + 1} /> : null}
                {table.paged.pageRows.map((row) => {
                  const Icon = ANNOUNCEMENT_ICONS[row.type];
                  return (
                    <tr
                      key={row.id}
                      data-announcement={row.id}
                      data-state={row.state}
                      className="cursor-pointer"
                      onClick={() => setWriting(row)}
                    >
                      <td className="max-w-xs">
                        <p dir="auto" className="truncate font-medium own-direction" title={row.title}>
                          {row.title}
                        </p>
                      </td>
                      <td>
                        <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
                          <Icon size={14} aria-hidden="true" />
                          {cell(row, 'type')}
                        </span>
                      </td>
                      <td>
                        <Badge variant={STATE_BADGES[row.state]}>{cell(row, 'state')}</Badge>
                      </td>
                      <td className="whitespace-nowrap text-muted-foreground">{cell(row, 'starts') || '–'}</td>
                      <td className="whitespace-nowrap text-muted-foreground">{cell(row, 'ends')}</td>
                      <td className="text-muted-foreground">{row.author ?? '–'}</td>
                      <td className="text-end" onClick={(event) => event.stopPropagation()}>
                        <Menu
                          align="end"
                          testId={`announcement-actions-${row.id}`}
                          trigger={
                            <Button variant="ghost" size="icon" aria-label={tc('moreActions')} title={tc('moreActions')}>
                              <MoreHorizontal size={16} aria-hidden="true" />
                            </Button>
                          }
                          items={actionsOf(row)}
                        />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <TablePager total={table.shown.length} paged={table.paged} />
        </div>
      )}
      {writing ? (
        <AnnouncementDialog
          place={here}
          announcement={writing === 'new' ? undefined : writing}
          onClose={() => setWriting(null)}
          onSaved={() => {
            setWriting(null);
            changed();
          }}
        />
      ) : null}
      {confirmDialog}
    </div>
  );
}
