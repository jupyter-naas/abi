'use client';

import { useId, useMemo, useState } from 'react';
import { Check, ChevronRight, Search } from 'lucide-react';
import { useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';
import { mayLeave } from '@/lib/leave-guard';
import {
  groupByOrganization,
  listWorkspaces,
  organizationKey,
  organizationView,
  OTHERS_GROUP,
  spansOrganizations,
  type OrganizationSection,
  type OrganizationView,
  type WorkspaceGroup,
} from '@/lib/workspace-picker';
import { getWorkspaceHomePath } from '@/lib/feature-access';
import { useWorkspaceStore, type Workspace } from '@/stores/workspace';
import { useWorkspaceOrganizationsStore } from '@/stores/workspace-organizations';
import { WorkspaceMark, WorkspaceMarkFrame } from '../workspace-mark';
import { shellTokens } from '../tokens';

export function WorkspacesSection({ onPicked }: { onPicked?: () => void }) {
  const t = useTranslations('shell.sidebar.workspaces');
  const router = useRouter();
  const [query, setQuery] = useState('');
  const workspaces = useWorkspaceStore((s) => s.workspaces);
  const currentWorkspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const setCurrentWorkspace = useWorkspaceStore((s) => s.setCurrentWorkspace);
  const setActiveConversation = useWorkspaceStore((s) => s.setActiveConversation);
  const closeWorkspacesPanel = useWorkspaceStore((s) => s.closeWorkspacesPanel);
  const collapsedOrganizations = useWorkspaceOrganizationsStore((s) => s.collapsedOrganizations);
  const toggleOrganization = useWorkspaceOrganizationsStore((s) => s.toggleOrganization);

  const listed = useMemo(() => listWorkspaces(workspaces, query), [workspaces, query]);
  const currentOrganizationId = workspaces.find((w) => w.id === currentWorkspaceId)?.organizationId;
  // Grouped by organization, then by workspace group (Settings → General; no group
  // shows under "Others"). The organization headings show only when the person's
  // workspaces span more than one organization (personal ones counting as one).
  const showOrganizations = useMemo(() => spansOrganizations(workspaces), [workspaces]);
  const sections = useMemo(
    () => groupByOrganization(listed, currentOrganizationId),
    [listed, currentOrganizationId],
  );

  const pick = (workspace: Workspace) => {
    if (workspace.id === currentWorkspaceId) {
      closeWorkspacesPanel();
      onPicked?.();
      return;
    }
    mayLeave(() => {
      setActiveConversation(null);
      setCurrentWorkspace(workspace.id);
      router.push(getWorkspaceHomePath(workspace.id));
      onPicked?.();
    });
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex shrink-0 items-center gap-2 border-b border-border bg-background px-3 py-2">
        <Search size={14} className="shrink-0 opacity-70 text-muted-foreground" />
        <input
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={t('search')}
          autoFocus
          className="min-w-0 flex-1 bg-transparent text-sm text-foreground outline-none focus-visible:ring-0 placeholder:text-muted-foreground"
          aria-label={t('search')}
        />
      </div>

      <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto scrollbar-none">
        {listed.length === 0 ? (
          <p className="px-2 py-2 text-xs text-muted-foreground">{t('noMatches')}</p>
        ) : showOrganizations ? (
          // Each organization folds on its heading (kept per browser); a search opens
          // every one it finds workspaces in, and a folded one still shows the current workspace.
          sections.map((section) => (
            <OrganizationBlock
              key={organizationKey(section)}
              section={section}
              view={organizationView(section, collapsedOrganizations, {
                searching: query.trim() !== '',
                currentWorkspaceId,
              })}
              onToggle={() => toggleOrganization(organizationKey(section))}
              logoUrl={
                section.organizationId
                  ? workspaces.find((w) => w.organizationId === section.organizationId)
                      ?.organizationLogoUrl
                  : undefined
              }
              currentWorkspaceId={currentWorkspaceId}
              onPick={pick}
            />
          ))
        ) : (
          <GroupList
            groups={sections.flatMap((section) => section.groups)}
            currentWorkspaceId={currentWorkspaceId}
            onPick={pick}
          />
        )}
      </div>
    </div>
  );
}

function OrganizationBlock({
  section,
  view,
  onToggle,
  logoUrl,
  currentWorkspaceId,
  onPick,
}: {
  section: OrganizationSection<Workspace>;
  view: OrganizationView<Workspace>;
  onToggle: () => void;
  logoUrl?: string;
  currentWorkspaceId: string | null;
  onPick: (workspace: Workspace) => void;
}) {
  const t = useTranslations('shell.sidebar.workspaces');
  const workspacesId = useId();
  // The workspaces in no organization are "Personal", in the page's language.
  const name = section.organizationId === null ? t('personal') : section.name;
  const count = section.groups.reduce((total, group) => total + group.workspaces.length, 0);
  // The organization is the parent: its heading reads larger than the rows it holds, and its
  // workspaces (and their groups) sit indented under it, along a guide line. The heading is a
  // button that folds them; the chevron sits at its end so the mark stays over the guide line.
  return (
    <section
      aria-label={name}
      data-organization=""
      className="flex flex-col gap-1 border-b border-border/50 pb-2 last:border-b-0"
    >
      <h2 className="pt-2.5 pb-0.5 text-sm font-semibold text-foreground">
        <button
          type="button"
          onClick={onToggle}
          aria-expanded={view.open}
          aria-controls={workspacesId}
          title={view.open ? t('foldOrganization', { name }) : t('openOrganization', { name })}
          className="flex w-full items-center gap-2 rounded-md px-2 py-0.5 text-start transition-colors hover:bg-workspace-accent-5"
        >
          {section.organizationId ? (
            <WorkspaceMarkFrame
              backgroundColor={logoUrl ? undefined : '#64748b'}
              className="h-6 w-6"
            >
              <WorkspaceMark
                name={name}
                logoUrl={logoUrl}
                letterClassName="text-caption text-white"
              />
            </WorkspaceMarkFrame>
          ) : null}
          <span dir="auto" className="min-w-0 flex-1 truncate own-direction">{name}</span>
          <span className="tabular-nums text-caption font-normal text-muted-foreground">{count}</span>
          <ChevronRight
            size={14}
            aria-hidden
            className={cn('shrink-0 text-muted-foreground transition-transform', view.open && 'rotate-90')}
          />
        </button>
      </h2>
      <div
        id={workspacesId}
        role="group"
        aria-label={t('workspacesOf', { name })}
        hidden={view.groups.length === 0}
        className={cn(
          'ms-5 flex flex-col gap-1 border-s border-border/70 ps-1',
          view.groups.length === 0 && 'hidden',
        )}
      >
        {/* An organization whose workspaces have no group lists them without "Others". */}
        <GroupList groups={view.groups} currentWorkspaceId={currentWorkspaceId} onPick={onPick} />
      </div>
    </section>
  );
}

/** Groups of workspaces; with no named group, the workspaces alone, without an "Others"
 * subheading (the same rule as an organization's, ``OrganizationBlock``). */
function GroupList({
  groups,
  currentWorkspaceId,
  onPick,
}: {
  groups: WorkspaceGroup<Workspace>[];
  currentWorkspaceId: string | null;
  onPick: (workspace: Workspace) => void;
}) {
  if (groups.length === 1 && groups[0].group === OTHERS_GROUP) {
    return (
      <>
        {groups[0].workspaces.map((workspace) => (
          <WorkspaceRow
            key={workspace.id}
            workspace={workspace}
            current={workspace.id === currentWorkspaceId}
            onPick={onPick}
          />
        ))}
      </>
    );
  }
  return (
    <>
      {groups.map((group) => (
        <GroupBlock
          key={group.group}
          group={group}
          currentWorkspaceId={currentWorkspaceId}
          onPick={onPick}
        />
      ))}
    </>
  );
}

function GroupBlock({
  group,
  currentWorkspaceId,
  onPick,
}: {
  group: WorkspaceGroup<Workspace>;
  currentWorkspaceId: string | null;
  onPick: (workspace: Workspace) => void;
}) {
  const t = useTranslations('shell.sidebar.workspaces');
  // The workspaces of no group list under "Others", in the page's language.
  const name = group.group === OTHERS_GROUP ? t('others') : group.group;
  return (
    <section aria-label={name} className="flex flex-col gap-1">
      <h3 className="px-2 pt-2 text-caption font-medium uppercase tracking-wide text-muted-foreground">
        {name}
        <span className="ms-1.5 tabular-nums opacity-70">{group.workspaces.length}</span>
      </h3>
      {group.workspaces.map((workspace) => (
        <WorkspaceRow
          key={workspace.id}
          workspace={workspace}
          current={workspace.id === currentWorkspaceId}
          onPick={onPick}
        />
      ))}
    </section>
  );
}

function WorkspaceRow({
  workspace,
  current,
  onPick,
}: {
  workspace: Workspace;
  current: boolean;
  onPick: (workspace: Workspace) => void;
}) {
  return (
    <button
      type="button"
      onClick={() => onPick(workspace)}
      aria-current={current ? 'true' : undefined}
      className={cn(
        'flex w-full items-center gap-3 py-1.5 ps-2 pe-4 text-start text-sm transition-colors',
        shellTokens.sidebar.listRow,
        'hover:bg-workspace-accent-10',
        current && 'bg-workspace-accent-5',
      )}
    >
      <WorkspaceMarkFrame
        backgroundColor={
          workspace.theme?.logoUrl ? undefined : (workspace.theme?.primaryColor || '#22c55e')
        }
        className="h-6 w-6"
      >
        <WorkspaceMark
          name={workspace.name}
          icon={workspace.icon}
          logoUrl={workspace.theme?.logoUrl}
          logoEmoji={workspace.theme?.logoEmoji}
          letterClassName="text-xs text-white"
        />
      </WorkspaceMarkFrame>
      <span dir="auto" className="min-w-0 flex-1 truncate font-medium own-direction">{workspace.name}</span>
      {current && <Check size={14} className="flex-shrink-0 text-workspace-accent" />}
    </button>
  );
}
