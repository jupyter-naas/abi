'use client';

import { useMemo, useState, type ReactNode } from 'react';
import { useTranslations } from 'next-intl';
import { Bell, FileText, Folder, Inbox, MoreHorizontal, Plus, RefreshCw, Trash2, Users } from 'lucide-react';
import { Badge, CountBadge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import { CopyButton } from '@/components/ui/copy-button';
import { Dialog, type DialogSide, type DialogSize } from '@/components/ui/dialog';
import { useConfirm, usePrompt } from '@/components/ui/dialogs';
import { EmptyState } from '@/components/ui/empty-state';
import { RequestCard } from '@/components/ui/request-card';
import { SideSheet } from '@/components/ui/side-sheet';
import { Skeleton, SkeletonGroup } from '@/components/ui/skeleton';
import { StageLine, StageSegments } from '@/components/ui/stage-progress';
import { SIGN_STATES, STATE_TEXT, StateSign } from '@/components/ui/state-sign';
import { Field } from '@/components/ui/field';
import { Fold } from '@/components/ui/fold';
import { useHoverTip } from '@/components/ui/hover-tip';
import { Input, Select, Textarea } from '@/components/ui/input';
import { KpiCard } from '@/components/ui/kpi-card';
import { Ltr } from '@/components/ui/ltr';
import { Menu, MenuBar, type MenuEntry } from '@/components/ui/menu';
import { LoadError, Notice } from '@/components/ui/notice';
import { PageHeader } from '@/components/ui/page-header';
import { SearchBox } from '@/components/ui/search-box';
import { StatusLine } from '@/components/ui/status-line';
import { Progress } from '@/components/ui/progress';
import { Loading, Spinner } from '@/components/ui/spinner';
import { ColumnResizeHandle, useColumnResize } from '@/components/ui/split-pane';
import { Switch } from '@/components/ui/switch';
import { Tabs } from '@/components/ui/tabs';
import { toast } from '@/components/ui/toast';
import { Toolbar, ToolbarGroup, ToolbarSeparator } from '@/components/ui/toolbar';
import { TreeRow, TreeTwisty, treeRowClass } from '@/components/ui/tree-row';
import { settingsTable, SettingsPageHeader } from '@/components/settings/settings-ui';
import { themeSections, type KitEntry } from './theme-model';

/** One section of the page: what the entries are for, where they live, then the specimens. */
function Specimen({ id, entries, children }: { id: string; entries: KitEntry[]; children: ReactNode }) {
  const t = useTranslations('settings.platform.theme.kit');
  return (
    <Card
      title={<span id={id}>{entries.map((e) => t(`${e.module}.label`)).join(' · ')}</span>}
      description={entries.map((e) => t(`${e.module}.use`)).join(' ')}
      actions={
        <span className="hidden gap-1 sm:flex">
          {entries.map((e) => (
            <Badge key={e.module} variant="outline" mono>
              ui/{e.module}
            </Badge>
          ))}
        </span>
      }
      bodyClassName="space-y-4"
    >
      {children}
    </Card>
  );
}

/** A link with the Settings column's tip, after a short pause. */
function HoverTipDemo() {
  const d = useTranslations('settings.platform.theme.demo');
  const tCommon = useTranslations('common');
  const tip = useHoverTip({ title: tCommon('agents'), description: d('tipDescription'), delay: 300 });
  return (
    <>
      <button type="button" ref={tip.ref} {...tip.anchorProps} className="border border-border px-3 py-2 text-sm">
        {d('hoverMe')}
      </button>
      {tip.tip}
    </>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center gap-3">
      <span className="w-24 shrink-0 text-xs text-muted-foreground">{label}</span>
      {children}
    </div>
  );
}

type DemoText = (key: string) => string;

/** Values that read left to right in every language: a ratio, a range, a version, a path, a figure and its unit. */
const LTR_SAMPLES = ['13 / 16', '21–40', 'v8.27.0', '/workspace/acme/files', '−12.5 %'];

/** The File menu of the demo, its words from the page's language. */
function menuItems(d: DemoText): MenuEntry[] {
  return [
    { id: 'new', label: d('menu.newFile'), shortcut: '⌘N' },
    { id: 'open', label: d('menu.open'), shortcut: '⌘O' },
    { id: 'sep', kind: 'separator' },
    { id: 'heading', kind: 'heading', label: d('menu.view') },
    { id: 'grid', label: d('grid'), checked: true },
    { id: 'list', label: d('list'), checked: false },
    { id: 'more', kind: 'submenu', label: d('menu.export'), items: [{ id: 'csv', label: d('menu.csv') }, { id: 'xlsx', label: d('menu.excel') }] },
    {
      id: 'spacing',
      kind: 'submenu',
      label: d('menu.spacing'),
      value: d('menu.compact'),
      items: [
        { id: 'compact', label: d('menu.compact'), checked: true },
        { id: 'spacious', label: d('menu.spacious'), checked: false },
      ],
    },
    { id: 'sep2', kind: 'separator' },
    { id: 'pin', label: d('menu.pin'), keepOpen: true },
    { id: 'archive', label: d('archive'), destructive: true },
    { id: 'disabled', label: d('menu.notAvailable'), disabled: true, title: d('menu.disabledWhy') },
    { id: 'why', kind: 'note', label: d('menu.note') },
  ];
}

function SplitDemo() {
  const d = useTranslations('settings.platform.theme.demo');
  const [width, setWidth] = useState(160);
  const { isDragging, handleDragStart } = useColumnResize(width, (next) => setWidth(Math.min(320, Math.max(96, next))));
  return (
    <div className="flex h-28 border border-border">
      <div style={{ width }} className="shrink-0 bg-muted/40 p-3 text-xs text-muted-foreground">
        {d('leftPane', { width: Math.round(width) })}
      </div>
      <ColumnResizeHandle onMouseDown={handleDragStart} label={d('dragToResize')} isActive={isDragging} />
      <div className="flex-1 p-3 text-xs text-muted-foreground">{d('rightPane')}</div>
    </div>
  );
}

/**
 * Platform Settings › Theme: every kit component in its states, with this platform's tokens
 * and branding. A component that is not here does not exist yet: add it to `components/ui`,
 * to `theme-model.ts`, then here.
 */
export default function ThemePage() {
  const t = useTranslations('settings.platform.theme');
  const tk = useTranslations('settings.platform.theme.kit');
  const d = useTranslations('settings.platform.theme.demo');
  const tc = useTranslations('common');
  const signs = useTranslations('ui.stateSign');
  const menu = useMemo(() => menuItems((key) => d(key as never)), [d]);
  const [search, setSearch] = useState('');
  const [digest, setDigest] = useState(true);
  const [tab, setTab] = useState<'all' | 'mine' | 'shared'>('all');
  const [segment, setSegment] = useState<'grid' | 'list'>('grid');
  const [dialog, setDialog] = useState<DialogSize | null>(null);
  const [dialogSide, setDialogSide] = useState<DialogSide>('center');
  const [saving, setSaving] = useState(false);
  const [expanded, setExpanded] = useState(true);
  const { confirm, dialog: confirmDialog } = useConfirm();
  const { prompt, dialog: promptDialog } = usePrompt();
  const sections = Object.fromEntries(themeSections().map((s) => [s.id, s.entries]));

  return (
    <div className="space-y-6">
      <PageHeader
        title={tc('theme')}
        badge={t('sections', { count: themeSections().length })}
        description={t('description')}
      />

      <nav aria-label={t('sectionsLabel')} className="flex flex-wrap gap-2 text-xs">
        {themeSections().map((s) => (
          <a key={s.id} href={`#${s.id}`} className="border border-border px-2 py-1 text-muted-foreground hover:bg-muted hover:text-foreground">
            {tk(`${s.entries[0].module}.label`)}
          </a>
        ))}
      </nav>

      <Specimen id="buttons" entries={sections.buttons}>
        <Row label={d('rows.mdHeader')}>
          <Button>{d('primary')}</Button>
          <Button variant="secondary">{d('secondary')}</Button>
          <Button variant="ghost">{d('ghost')}</Button>
          <Button variant="destructive">{tc('delete')}</Button>
          <Button variant="destructive-ghost">{tc('remove')}</Button>
          <Button variant="link">{d('link')}</Button>
        </Row>
        <Row label={d('rows.smInline')}>
          <Button size="sm"><Plus size={14} /> {tc('add')}</Button>
          <Button size="sm" variant="secondary">{tc('cancel')}</Button>
          <Button size="sm" disabled>{tc('disabled')}</Button>
          <Button size="sm" disabled><Spinner size={14} /> {tc('saving')}</Button>
        </Row>
        <Row label={d('rows.icon')}>
          <Button size="icon" variant="ghost" aria-label={tc('refresh')}><RefreshCw size={14} /></Button>
          <Button size="icon" variant="secondary" aria-label={tc('more')}><MoreHorizontal size={14} /></Button>
          <Button size="icon" variant="destructive-ghost" aria-label={tc('delete')}><Trash2 size={14} /></Button>
        </Row>
        <Row label={d('rows.copy')}>
          <CopyButton value="usr_8f2c" label={d('copyId')} />
        </Row>
      </Specimen>

      <Specimen id="badges" entries={sections.badges}>
        <Row label={d('rows.variants')}>
          <Badge>{d('neutral')}</Badge>
          <Badge variant="primary">{d('primary')}</Badge>
          <Badge variant="success">{d('running')}</Badge>
          <Badge variant="info">{d('queued')}</Badge>
          <Badge variant="warning">{d('degraded')}</Badge>
          <Badge variant="destructive">{d('failed')}</Badge>
          <Badge variant="outline">{d('outline')}</Badge>
          <Badge mono>{'usr_8f2c'}</Badge>
        </Row>
        <Row label={d('rows.onIcon')}>
          <span className="relative inline-flex h-8 w-8 items-center justify-center text-muted-foreground">
            <Bell size={16} />
            <CountBadge count="3" />
          </span>
          <span className="relative inline-flex h-8 w-8 items-center justify-center text-muted-foreground">
            <Bell size={16} />
            <CountBadge />
          </span>
        </Row>
      </Specimen>

      <Specimen id="fields" entries={sections.fields}>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label={tc('name')} hint={d('nameHint')} htmlFor="theme-name">
            <Input id="theme-name" placeholder={d('acme')} />
          </Field>
          <Field label={tc('email')} error={d('emailError')} htmlFor="theme-email">
            <Input id="theme-email" defaultValue="acme" aria-invalid className="border-destructive" />
          </Field>
          <Field label={tc('role')} htmlFor="theme-role">
            <Select id="theme-role" defaultValue="member">
              <option value="member">{tc('member')}</option>
              <option value="admin">{d('admin')}</option>
            </Select>
          </Field>
          <Field label={tc('disabled')} htmlFor="theme-disabled">
            <Input id="theme-disabled" disabled defaultValue={d('readOnly')} />
          </Field>
          <Field label={tc('description')} htmlFor="theme-description" className="sm:col-span-2">
            <Textarea id="theme-description" rows={3} placeholder={d('descriptionPlaceholder')} />
          </Field>
          <Checkbox label={d('weeklyDigest')} defaultChecked />
          <Checkbox label={d('someRowsSelected')} indeterminate />
          <div className="flex items-center gap-4">
            <Switch label={d('switch.label')} checked={digest} onChange={setDigest} />
            <Switch label={d('switch.label')} checked disabled reason={d('switch.reason')} onChange={() => undefined} />
            <Switch label={d('switch.label')} checked={false} disabled reason={d('switch.reason')} onChange={() => undefined} />
          </div>
        </div>
      </Specimen>

      <Specimen id="search" entries={sections.search}>
        <Row label="md">
          <SearchBox value={search} onChange={setSearch} placeholder={d('searchPeople')} className="w-72" />
        </Row>
        <Row label="sm">
          <SearchBox value={search} onChange={setSearch} placeholder={tc('filter')} size="sm" className="w-56" />
        </Row>
      </Specimen>

      <Specimen id="notices" entries={sections.notices}>
        <Notice tone="success">{d('noticeSuccess')}</Notice>
        <Notice tone="error">{d('noticeError')}</Notice>
        <LoadError onRetry={() => toast({ tone: 'info', title: d('readAgain') })}>{d('loadError')}</LoadError>
        <Notice tone="warning">{d('noticeWarning')}</Notice>
        <Notice tone="info">{d('noticeInfo')}</Notice>
        <Row label={d('rows.statusLine')}>
          <StatusLine>{d('statusLine')}</StatusLine>
        </Row>
      </Specimen>

      <Specimen id="empty" entries={sections.empty}>
        <div className="grid gap-4 sm:grid-cols-2">
          <EmptyState
            framed
            icon={<Inbox size={22} />}
            title={d('emptyKeysTitle')}
            description={d('emptyKeysDescription')}
            action={<Button size="sm"><Plus size={14} /> {d('createKey')}</Button>}
          />
          <EmptyState icon={<Users size={22} />} title={d('noMemberMatches', { query: 'zed' })} description={d('clearSearch')} />
        </div>
      </Specimen>

      <Specimen id="loading" entries={sections.loading}>
        <Row label={d('rows.inline')}><Spinner /> <Spinner size={12} /></Row>
        <Loading label={d('loadingMembers')} className="border border-dashed border-border py-6" />
        <Row label={d('rows.progress')}>
          <div className="flex w-64 flex-col gap-2">
            <Progress value={1200} max={4800} label={d('preparingArchive')} />
            <Progress label={d('waitingToStart')} />
          </div>
        </Row>
        <Row label={d('rows.skeleton')}>
          <SkeletonGroup label={d('loadingMembers')} className="w-64">
            <Skeleton className="w-24" />
            <Skeleton className="mt-3 h-4" />
            <Skeleton className="mt-3 w-40" />
          </SkeletonGroup>
        </Row>
      </Specimen>

      <Specimen id="states" entries={sections.states}>
        <Row label={d('rows.signs')}>
          {SIGN_STATES.map((state) => (
            <span key={state} className="inline-flex items-center gap-1.5 text-sm">
              <StateSign state={state} hidden />
              <span className={STATE_TEXT[state]}>{signs(state)}</span>
            </span>
          ))}
        </Row>
        <Row label={d('rows.segments')}>
          <StageSegments className="w-64" total={6} at={2} state="need" label={d('stages.at')} />
          <StageSegments className="w-64" total={6} at={4} state="run" label={d('stages.at')} />
        </Row>
        <Row label={d('rows.stages')}>
          <StageLine
            className="w-full max-w-lg"
            label={d('stages.label')}
            current="review"
            steps={[
              { id: 'plan', name: d('stages.plan'), state: 'done' },
              { id: 'build', name: d('stages.build'), state: 'done' },
              { id: 'review', name: d('stages.review'), state: 'need' },
              { id: 'done', name: d('stages.done'), state: 'wait' },
            ]}
          />
        </Row>
      </Specimen>

      <Specimen id="requests" entries={sections.requests}>
        <div className="grid gap-4 sm:grid-cols-2">
          <RequestCard
            title={d('request.title')}
            reason={d('request.reason')}
            command="git push origin fix/export"
            actions={
              <>
                <Button size="sm">{d('request.allow')}</Button>
                <Button size="sm" variant="ghost">{d('request.reject')}</Button>
              </>
            }
          />
          <RequestCard tone="fail" title={d('request.failTitle')} reason={d('request.failReason')} actions={<Button size="sm">{d('request.again')}</Button>} />
          <RequestCard tone="wait" title={d('request.waitTitle')} reason={d('request.waitReason')} />
        </div>
      </Specimen>

      <Specimen id="cards" entries={sections.cards}>
        <div className="grid gap-4 sm:grid-cols-3">
          <KpiCard label={tc('members')} value={42} hint={d('inWorkspaces', { count: 3 })} icon={Users} trend={{ value: 12, label: d('vsLastWeek') }} />
          <KpiCard label={d('failedRuns')} value={3} trend={{ value: -40 }} />
          <Card title={d('card')} description={d('paddedBody')} actions={<Button size="sm" variant="secondary">{tc('edit')}</Button>}>
            <p className="text-sm text-muted-foreground">{d('bodyText')}</p>
          </Card>
        </div>
      </Specimen>

      <Specimen id="page-header" entries={sections['page-header']}>
        <PageHeader title={tc('members')} badge="42" description={d('membersDescription')} actions={<Button><Plus size={14} /> {d('invite')}</Button>} />
        <SettingsPageHeader title={d('inSettings')} description={d('settingsHeaderDescription')} actions={<Button>{tc('save')}</Button>} />
      </Specimen>

      <Specimen id="toolbar" entries={sections.toolbar}>
        <div className="border border-border">
          <Toolbar
            label={d('demoToolbar')}
            end={
              <>
                <Button size="icon" variant="ghost" aria-label={tc('refresh')}><RefreshCw size={14} /></Button>
                <Button size="sm"><Plus size={14} /> {tc('new')}</Button>
              </>
            }
          >
            <ToolbarGroup>
              <SearchBox value={search} onChange={setSearch} size="sm" placeholder={d('searchFiles')} className="w-48" />
            </ToolbarGroup>
            <ToolbarSeparator />
            <Tabs
              label={tc('layout')}
              variant="segmented"
              value={segment}
              onChange={setSegment}
              items={[{ id: 'grid', label: d('grid') }, { id: 'list', label: tc('list') }]}
            />
          </Toolbar>
          <table className={settingsTable.table}>
            <thead>
              <tr className={settingsTable.headRow}>
                <th className={settingsTable.th}>{tc('name')}</th>
                <th className={settingsTable.th}>{tc('status')}</th>
              </tr>
            </thead>
            <tbody>
              {['report.pdf', 'notes.md'].map((name) => (
                <tr key={name} className={settingsTable.row}>
                  <td className={settingsTable.td}>{name}</td>
                  <td className={settingsTable.td}><Badge variant="success">{d('synced')}</Badge></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Specimen>

      <Specimen id="tabs" entries={sections.tabs}>
        <Tabs
          label={tc('scope')}
          value={tab}
          onChange={setTab}
          items={[
            { id: 'all', label: tc('all'), count: 12 },
            { id: 'mine', label: d('mine'), count: 3 },
            { id: 'shared', label: d('sharedWithMe') },
          ]}
        />
      </Specimen>

      <Specimen id="menus" entries={sections.menus}>
        <Row label={d('rows.menuBar')}>
          <MenuBar label={d('demoMenus')} title={tc('files')}>
            <Menu label={tc('file')} items={menu} testId="theme-menu-file" itemTestIdPrefix="theme-menuitem-" />
            <Menu label={tc('edit')} items={[{ id: 'undo', label: tc('undo'), shortcut: '⌘Z' }]} />
            <Menu label={d('menu.view')} disabled title={d('menu.nothingToView')} items={[]} />
          </MenuBar>
        </Row>
        <Row label={d('rows.overflow')}>
          <Menu
            align="end"
            trigger={<Button size="icon" variant="ghost" aria-label={tc('moreActions')}><MoreHorizontal size={14} /></Button>}
            items={[{ id: 'rename', label: tc('rename') }, { id: 'archive', label: tc('archive'), destructive: true }]}
          />
        </Row>
      </Specimen>

      <Specimen id="hover-tip" entries={sections['hover-tip']}>
        <Row label={d('rows.link')}>
          <HoverTipDemo />
        </Row>
      </Specimen>

      <Specimen id="tree" entries={sections.tree}>
        <ul className="w-64 list-none space-y-0.5 border border-border p-2">
          <li>
            <TreeRow
              twisty={<TreeTwisty expanded={expanded} label={d('toggleProjects')} onToggle={() => setExpanded(!expanded)} />}
              actions={<Button size="icon" variant="ghost" className="h-5 w-5" aria-label={tc('more')}><MoreHorizontal size={12} /></Button>}
            >
              <button type="button" className={treeRowClass()}><Folder size={11} /> <span className="truncate">{d('projects')}</span></button>
            </TreeRow>
            {expanded ? (
              <ul className="ms-3 list-none space-y-0.5 p-0">
                <li>
                  <TreeRow twisty={<TreeTwisty />}>
                    <button type="button" className={treeRowClass({ active: true })}><FileText size={11} /> <span className="truncate">{d('roadmapOpen')}</span></button>
                  </TreeRow>
                </li>
                <li>
                  <TreeRow twisty={<TreeTwisty />}>
                    <span className={treeRowClass({ inert: true })}><FileText size={11} /> <span className="truncate">{d('projectInert')}</span></span>
                  </TreeRow>
                </li>
              </ul>
            ) : null}
          </li>
        </ul>
      </Specimen>

      <Specimen id="split" entries={sections.split}>
        <SplitDemo />
      </Specimen>

      <Specimen id="side-sheet" entries={sections['side-sheet']}>
        <div className="flex h-56 border border-border phone:relative phone:[&>aside]:absolute phone:[&>aside]:z-0">
          <p className="flex-1 p-4 text-sm text-muted-foreground">{d('sheet.page')}</p>
          <SideSheet label={d('sheet.title')}>
            <p className="p-4 text-sm">{d('sheet.title')}</p>
          </SideSheet>
        </div>
        <Fold summary={d('fold.summary')}>
          <p>{d('fold.detail')}</p>
        </Fold>
      </Specimen>

      <Specimen id="dialogs" entries={sections.dialogs}>
        <Row label={d('rows.sizes')}>
          {(['sm', 'md', 'lg', 'xl', 'full'] as DialogSize[]).map((size) => (
            <Button key={size} size="sm" variant="secondary" onClick={() => { setDialogSide('center'); setDialog(size); }}>
              {size}
            </Button>
          ))}
        </Row>
        <Row label={d('rows.side')}>
          <Button size="sm" variant="secondary" onClick={() => { setDialogSide('end'); setDialog('md'); }}>
            {d('sideRight')}
          </Button>
        </Row>
        <Row label={d('rows.confirm')}>
          <Button size="sm" variant="secondary" onClick={() => void confirm({ title: d('archiveConfirm'), description: d('archiveDetail'), confirmLabel: tc('archive'), destructive: false })}>
            {tc('confirm')}
          </Button>
          <Button size="sm" variant="destructive" onClick={() => void confirm({ title: d('deleteWorkspaceConfirm', { name: 'acme' }), description: d('deleteWorkspaceDetail'), confirmText: 'acme' })}>
            {d('typeToConfirm')}
          </Button>
          <Button size="sm" variant="secondary" onClick={() => void prompt({ title: tc('rename'), defaultValue: d('roadmap'), confirmLabel: tc('rename') })}>
            {d('prompt')}
          </Button>
        </Row>
        {confirmDialog}
        {promptDialog}
        <Dialog
          open={dialog !== null}
          size={dialog ?? 'md'}
          side={dialogSide}
          title={dialogSide === 'end' ? d('dialogRight') : d('dialogTitle', { size: dialog ?? '' })}
          description={d('dialogDescription')}
          dismissible={!saving}
          onClose={() => setDialog(null)}
          onSubmit={() => setDialog(null)}
          footer={
            <>
              <span className="text-xs text-muted-foreground">{d('submitShortcut')}</span>
              <Button variant="ghost" onClick={() => setDialog(null)} disabled={saving}>{tc('cancel')}</Button>
              <Button variant="secondary" onClick={() => { setSaving(true); window.setTimeout(() => setSaving(false), 2000); }} disabled={saving}>
                {saving ? tc('saving') : d('notDismissible')}
              </Button>
              <Button onClick={() => setDialog(null)} disabled={saving}>{tc('save')}</Button>
            </>
          }
        >
          <Field label={tc('name')} htmlFor="theme-dialog-name">
            <Input id="theme-dialog-name" defaultValue={d('roadmap')} />
          </Field>
        </Dialog>
      </Specimen>

      <Specimen id="toasts" entries={sections.toasts}>
        <Row label={d('rows.tones')}>
          <Button size="sm" variant="secondary" onClick={() => toast.success(tc('saved'), d('toastSavedDetail'))}>{d('success')}</Button>
          <Button size="sm" variant="secondary" onClick={() => toast.error(d('toastDeleteFailed'), d('toastDeleteFailedDetail'))}>{tc('error')}</Button>
          <Button size="sm" variant="secondary" onClick={() => toast({ title: d('toastExportStarted'), detail: d('toastExportDetail') })}>{d('info')}</Button>
          <Button
            size="sm"
            variant="secondary"
            onClick={() =>
              toast({
                tone: 'success',
                title: d('toastArchiveReady'),
                detail: d('toastArchiveDetail'),
                duration: 0,
                action: { label: tc('download'), onClick: () => toast({ title: d('toastDownloading') }) },
              })
            }
          >
            {d('withAction')}
          </Button>
        </Row>
      </Specimen>

      <Specimen id="ltr" entries={sections.ltr}>
        <Row label={d('rows.ltr')}>
          {LTR_SAMPLES.map((sample) => (
            <Ltr key={sample} className="font-mono text-xs">
              {sample}
            </Ltr>
          ))}
        </Row>
        {/* The same values, not isolated: in a right-to-left page "13 / 16" reads "16 / 13". */}
        <Row label={d('rows.ltrBare')}>
          {LTR_SAMPLES.map((sample) => (
            <span key={sample} className="font-mono text-xs">
              {sample}
            </span>
          ))}
        </Row>
      </Specimen>
    </div>
  );
}
