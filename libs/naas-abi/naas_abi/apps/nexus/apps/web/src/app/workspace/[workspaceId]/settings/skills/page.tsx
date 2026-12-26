'use client';

import { Ltr } from '@/components/ui/ltr';
import { StatusLine } from '@/components/ui/status-line';
import { useEffect, useMemo, useState } from 'react';
import { useFormatter, useTranslations } from 'next-intl';
import { msg, useText, type Text } from '@/i18n/message';
import { useWorkspaceSettingsText } from '@/components/shell/settings-nav';
import { BulkBar, SelectAllCell, SelectRowCell, onOffActions, useRowSelection } from '@/components/settings/bulk-access';
import { useParams, useRouter } from 'next/navigation';
import { Plus, Trash2, XCircle, Zap } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { useConfirm } from '@/components/ui/dialogs';
import { SettingsPageHeader, SettingsTableToolbar, settingsExportItem } from '@/components/settings/settings-ui';
import { Notice } from '@/components/ui/notice';
import {
  SettingsTableClear,
  SettingsTableHead,
  SettingsTableNoMatch,
  useSettingsTable,
} from '@/components/settings/users-table/settings-table';
import { TablePager } from '@/components/settings/users-table/table-pager';
import { downloadTableExport, type UsersExportFormat } from '@/components/settings/users-table/users-table-export';
import { useSkillsStore } from '@/stores/skills';
import { useAuthStore } from '@/stores/auth';
import {
  SKILL_COLUMN_SPECS,
  SKILL_EXPORT_COLUMNS,
  lastUsedDay,
  skillCellValues,
  skillExportRow,
  skillSearchTexts,
  skillSortValue,
  type SkillText,
} from './skills-model';
import { usePolicyHref } from '@/components/settings/use-policy-href';

export default function SkillsSettingsPage() {
  // Links keep the policy picked (`?policy=`).
  const policyHref = usePolicyHref();
  const t = useTranslations('settings.workspace.skills');
  const tc = useTranslations('common');
  const text = useText();
  const format = useFormatter();
  const pages = useWorkspaceSettingsText();
  /** The batch actions: enable or disable the skills selected. */
  const bulkActions = useMemo(() => onOffActions({ on: t('enable'), off: t('disable') }), [t]);
  const params = useParams();
  const router = useRouter();
  const workspaceId = params.workspaceId as string;

  const { skillsByWorkspace, fetchSkills, updateSkill, deleteSkill } = useSkillsStore();
  const currentUserId = useAuthStore((s) => s.user?.id);

  const [actionError, setActionError] = useState<Text | null>(null);
  const [notice, setNotice] = useState<Text>('');
  const [switching, setSwitching] = useState(false);
  const { confirm: confirmDelete, dialog: confirmDialog } = useConfirm();
  useEffect(() => {
    if (workspaceId) void fetchSkills(workspaceId, true);
  }, [workspaceId, fetchSkills]);

  const skills = useMemo(
    () => skillsByWorkspace[workspaceId] ?? [],
    [skillsByWorkspace, workspaceId]
  );

  const cellText = useMemo<SkillText>(
    () => ({
      scope: (scope) => t(`scopes.${scope}`),
      status: (on) => (on ? tc('enabled') : tc('disabled')),
      yesNo: (on) => (on ? tc('yes') : tc('no')),
      never: tc('never'),
      format,
    }),
    [t, tc, format]
  );
  const columns = useMemo(
    () =>
      SKILL_COLUMN_SPECS.map((column) => ({
        ...column,
        label: column.id === 'enabled' ? tc('enabled') : t(`columns.${column.id}`),
      })),
    [t, tc]
  );
  const table = useSettingsTable({
    rows: skills,
    columns,
    cellValues: (skill, column) => skillCellValues(skill, column, cellText),
    searchTexts: (skill) => skillSearchTexts(skill, cellText),
    sortValue: (skill, column) => skillSortValue(skill, column, cellText),
    initialSort: 'skill',
  });

  const exportShown = (exportFormat: UsersExportFormat) => {
    const date = new Date().toISOString().slice(0, 10);
    const headers = SKILL_EXPORT_COLUMNS.map((id) =>
      id === 'description' ? tc('description') : id === 'enabled' ? tc('enabled') : t(`columns.${id}`)
    );
    downloadTableExport(
      headers,
      table.shown.map((skill) => skillExportRow(skill, cellText)),
      exportFormat,
      `skills_${date}`,
      pages.item('skills')
    );
  };

  // A table of switches: each change saved at once, and said.
  const handleToggleEnabled = async (id: string, enabled: boolean) => {
    setActionError(null);
    setNotice('');
    try {
      await updateSkill(id, { enabled });
      const skill = skills.find((s) => s.id === id);
      setNotice(msg('settings.workspace.skills.toggled', { slug: skill?.slug ?? id, on: String(enabled) }));
    } catch (err) {
      setActionError(err instanceof Error ? err.message : msg('settings.workspace.skills.updateFailed'));
    }
  };

  // The skills checked for a batch change (the rows shown: select all takes them).
  const selection = useRowSelection(useMemo(() => table.shown.map((skill) => skill.id), [table.shown]));
  const canModifySkill = (skill: (typeof skills)[number]) => skill.scope !== 'user' || skill.userId === currentUserId;
  /** Enable or disable every selected skill the caller may change, one after the other. */
  const applyBulk = async (id: string) => {
    const enabled = id === 'on';
    const picked = skills.filter((s) => selection.selected.has(s.id) && canModifySkill(s) && s.enabled !== enabled);
    setActionError(null);
    setNotice('');
    setSwitching(true);
    let done = 0;
    try {
      for (const skill of picked) {
        await updateSkill(skill.id, { enabled });
        done += 1;
      }
      setNotice(msg('settings.workspace.skills.bulkDone', { count: done, on: String(enabled) }));
    } catch (err) {
      setActionError(
        msg('settings.workspace.skills.bulkFailed', {
          reason: err instanceof Error ? err.message : t('updateFailed'),
          done,
          total: picked.length,
        })
      );
    } finally {
      setSwitching(false);
    }
  };

  const handleDelete = async (id: string, slug: string) => {
    const ok = await confirmDelete({ title: t('deleteConfirm', { slug }), confirmLabel: tc('delete') });
    if (!ok) return;
    setActionError(null);
    try {
      await deleteSkill(id);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : msg('settings.workspace.skills.deleteFailed'));
    }
  };

  return (
    <div className="space-y-6">
      <SettingsPageHeader
        title={pages.item('skills')}
        // One total: how many skills (the Enabled column says which are on).
        badge={t('count', { count: skills.length })}
        description={<>{t('description')}</>}
        secondary={[settingsExportItem({ onExport: exportShown, disabled: table.shown.length === 0 })]}
        actions={
          <>
            {/* A page, as Create workspace: the skill's page opens once it is created. */}
            <Button onClick={() => router.push(policyHref(`/workspace/${workspaceId}/settings/skills/new`))} data-action="create">
              <Plus size={16} />
              {t('create')}
            </Button>
          </>
        }
      />

      {actionError && (
        <Notice tone="error" icon={<XCircle size={14} />}>
          {text(actionError)}
        </Notice>
      )}
      <StatusLine marker="skills-notice">{text(notice)}</StatusLine>

      <div className="space-y-4">
      <SettingsTableToolbar
        search={table.search}
        onSearchChange={table.setSearch}
        searchPlaceholder={t('search')}
        // No count above the search: the badge says how many, the pager how many are shown.
        meta={<SettingsTableClear table={table} />}
      />
      <BulkBar
        selection={selection}
        noun={t('noun')}
        plural={t('plural')}
        actions={bulkActions}
        onApply={applyBulk}
        skippedFor={() => skills.filter((s) => selection.selected.has(s.id) && !canModifySkill(s)).length}
        change={t('thisChange')}
        disabled={switching}
      />

      <div className="org-settings-users-table-wrap">
        <table className="org-settings-users-table">
          <SettingsTableHead
            table={table}
            leading={
              <SelectAllCell
                selection={selection}
                keys={table.shown.filter(canModifySkill).map((skill) => skill.id)}
                noun={t('noun')}
                disabled={switching}
              />
            }
            trailing={<th aria-label={tc('actions')} className="w-24" />}
          />
          <tbody>
            {skills.length === 0 ? (
              <tr>
                <td colSpan={SKILL_COLUMN_SPECS.length + 2} className="org-settings-users-no-match">
                  {t('empty')}
                </td>
              </tr>
            ) : (
              table.shown.length === 0 && <SettingsTableNoMatch colSpan={SKILL_COLUMN_SPECS.length + 2} noun={t('plural')} />
            )}
            {table.paged.pageRows.map((skill) => {
              const canModify = skill.scope !== 'user' || skill.userId === currentUserId;
              return (
                <tr
                  key={skill.id}
                  data-skill={skill.slug}
                  onClick={() => router.push(policyHref(`/workspace/${workspaceId}/settings/skills/${skill.id}`))}
                  className="cursor-pointer"
                >
                  <SelectRowCell
                    selection={selection}
                    rowKey={skill.id}
                    label={skill.name}
                    disabled={switching || !canModify}
                  />
                  <td>
                    <div className="flex items-center gap-3">
                      <div className="flex h-9 w-9 shrink-0 items-center justify-center bg-muted">
                        <Zap size={16} className="text-muted-foreground" />
                      </div>
                      <div className="min-w-0">
                        <p className="font-medium">{skill.name}</p>
                        {skill.description && (
                          <p dir="auto" className="truncate text-xs text-muted-foreground own-direction">{skill.description}</p>
                        )}
                      </div>
                    </div>
                  </td>
                  <td className="font-mono text-primary"><Ltr>/{skill.slug}</Ltr></td>
                  <td>
                    <Badge variant="outline">{t(`scopes.${skill.scope}`)}</Badge>
                  </td>
                  <td className="text-muted-foreground">{lastUsedDay(skill, format) || '—'}</td>
                  <td data-field="enabled" onClick={(e) => e.stopPropagation()}>
                    <Checkbox
                      checked={skill.enabled}
                      onCheckedChange={(checked) => handleToggleEnabled(skill.id, checked)}
                      disabled={!canModify}
                      aria-label={skill.enabled ? t('disable') : t('enable')}
                      title={skill.enabled ? t('disable') : t('enable')}
                    />
                  </td>
                  <td className="whitespace-nowrap text-end" onClick={(e) => e.stopPropagation()}>
                    {canModify && (
                      <Button
                        variant="destructive-ghost"
                        size="icon"
                        onClick={() => handleDelete(skill.id, skill.slug)}
                        title={tc('delete')}
                      >
                        <Trash2 size={14} />
                      </Button>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <TablePager total={table.shown.length} paged={table.paged} />
      </div>
      {confirmDialog}
    </div>
  );
}
