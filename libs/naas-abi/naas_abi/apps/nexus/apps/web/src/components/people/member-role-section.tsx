'use client';

import { useEffect, useMemo, useState } from 'react';
import { AlertCircle, Plus, Trash2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, useText, type Text } from '@/i18n/message';
import { failureText } from '@/lib/invitations';
import { Button } from '@/components/ui/button';
import { useConfirm } from '@/components/ui/dialogs';
import {
  addable,
  createMemberRolesApi,
  heldItems,
  roleProblem,
  withRoles,
  withoutRole,
  type HeldItem,
  type HeldRoles,
  type MemberRolesApi,
  type RoleManaged,
  type RoleOption,
  type RoleOptions,
  type RoleScope,
  type RoleSelection,
} from '@/lib/member-roles';
import { RolePickerDialog, roleHint } from './role-picker-dialog';
import { Notice } from '@/components/ui/notice';
import { Card } from '@/components/ui/card';

const NOTHING: HeldRoles = { groups: [], policies: [], names: {} };

type PickerKind = 'workspaces' | 'groups' | 'policies';

// Why a group cannot be removed here is said in its place: `people.memberRoles.managed.<RoleManaged>`.

/** A person as their page names them, once found among the people of the scope. */
export type PersonRef = { userId: string; name: string; email: string | null };

/**
 * A person's Role at a workspace, an organization or the platform, on their page (Users › a
 * person): lists of what they hold there, Groups and Policies (and first, at an organization,
 * the Workspaces its workspaces' groups place them in). Removing one asks for a
 * confirmation; the add button opens a search of the ones they may be given, one or several
 * picked. Each change is saved at once (`PUT …/roles`), what the API would refuse said before
 * asking (`roleProblem`). At a workspace the page names them by their IAM id (`principalId`):
 * they are found among its members (an organization's admin reaches it without a level).
 */
export function MemberRoleSection({
  scope,
  userId,
  principalId,
  nonce = 0,
  onChanged,
  onPerson,
  api,
  onLeave,
}: {
  scope: RoleScope;
  /** Their Nexus id (an organization's, the platform's page; the platform takes their IAM id too). */
  userId?: string;
  /** At a workspace: their IAM id, looked up among its members. */
  principalId?: string;
  /** Bumped to read it all again (the page's Refresh). */
  nonce?: number;
  onChanged?: () => void;
  /** At a workspace: the member found, so the page names them. */
  onPerson?: (person: PersonRef | null) => void;
  api?: MemberRolesApi;
  /** At a workspace: takes them out of it (the page's own route, as its Users list does).
   *  Their membership row offers it, after a confirmation; without it the row is kept. */
  onLeave?: () => Promise<void>;
}) {
  const t = useTranslations('people.memberRoles');
  const tc = useTranslations('common');
  const text = useText();
  const roles = useMemo(() => api ?? createMemberRolesApi(), [api]);
  const { confirm, dialog: confirmDialog } = useConfirm();
  const [person, setPerson] = useState<(PersonRef & { reachesOtherwise: boolean }) | null | undefined>(undefined);
  const [options, setOptions] = useState<RoleOptions>({ groups: [], policies: [] });
  const [held, setHeld] = useState<HeldRoles>(NOTHING);
  const [error, setError] = useState<Text>('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [picker, setPicker] = useState<PickerKind | null>(null);
  const scopeKey = scope.kind === 'platform' ? 'platform' : `${scope.kind}:${scope.id}`;

  useEffect(() => {
    let live = true;
    setError('');
    (async () => {
      let found: (PersonRef & { reachesOtherwise: boolean }) | null = null;
      if (scope.kind === 'workspace' && principalId && !userId) {
        const member = await roles.member(scope.id, principalId);
        found = member
          ? { userId: member.userId, name: member.name, email: member.email, reachesOtherwise: member.source === 'organization' }
          : null;
        if (live) onPerson?.(found);
      } else if (userId) {
        found = { userId, name: '', email: null, reachesOtherwise: scope.kind === 'platform' };
      }
      if (!live) return;
      setPerson(found);
      if (!found) return;
      const [offered, mine] = await Promise.all([roles.options(scope), roles.held(scope, found.userId)]);
      if (!live) return;
      setOptions(offered);
      setHeld(mine);
    })().catch((e: unknown) => live && setError(failureText(e, msg('people.memberRoles.loadFailed'))));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `scope` is read through its key
  }, [roles, scopeKey, userId, principalId, nonce]);

  if (person === null) return null; // not one of its people: their page says the rest
  const reachesOtherwise = !!person?.reachesOtherwise;
  const items = heldItems(options, held);
  const more = addable(options, held);
  const who = person?.name || '';
  const ready = person !== undefined && !busy;

  const save = async (next: RoleSelection, done: string) => {
    if (!person) return;
    await roles.set(scope, person.userId, { groups: next.groups, policies: next.policies });
    setHeld(await roles.held(scope, person.userId));
    setError('');
    setNotice(done);
    onChanged?.();
  };

  // Their membership group is the workspace itself: leaving it takes them out of the
  // workspace, with their level and what is attached to them there. Asked first.
  const leave = async () => {
    if (!onLeave) return;
    const name = person?.name || person?.email || '';
    const ok = await confirm({
      title: name ? t('leave.title', { name }) : t('leave.titleNoName'),
      description: t('leave.description'),
      confirmLabel: t('leave.confirm'),
    });
    if (!ok) return;
    setError('');
    try {
      await onLeave();
    } catch (e) {
      setError(failureText(e, msg('people.memberRoles.leave.failed')));
    }
  };

  const remove = async (option: RoleOption) => {
    setNotice('');
    const next = withoutRole(held, option);
    const problem = roleProblem(options, next, reachesOtherwise);
    if (problem) {
      setError(problem);
      return;
    }
    const ok = await confirm({
      title: option.kind === 'policy' ? t('detach.title', { name: option.name }) : t('removeGroup.title', { name: option.name }),
      description:
        option.kind === 'policy'
          ? t('detach.description', { hasWho: who ? 'yes' : 'no', who, name: option.name })
          : t('removeGroup.description', { hasWho: who ? 'yes' : 'no', who, name: option.name }),
      confirmLabel: option.kind === 'policy' ? t('detach.confirm') : tc('remove'),
    });
    if (!ok) return;
    setBusy(true);
    try {
      await save(next, t('removed', { name: option.name }));
    } catch (e) {
      setError(failureText(e, msg('people.memberRoles.changeFailed')));
    } finally {
      setBusy(false);
    }
  };

  const add = async (picked: RoleOption[]) => {
    setNotice('');
    setBusy(true);
    try {
      await save(withRoles(options, held, picked), t('added', { count: picked.length, name: picked[0]?.name ?? '' }));
      setPicker(null);
    } finally {
      setBusy(false);
    }
  };

  const list = (found: HeldItem[], empty: string) =>
    found.length === 0 ? (
      <p className="text-sm text-muted-foreground">{empty}</p>
    ) : (
      <ul className="divide-y divide-border">
        {found.map((option) => {
          const hint = roleHint(option);
          return (
            <li
              key={`${option.kind}:${option.id}`}
              className="flex items-center justify-between gap-3 py-2"
              data-role-item={option.id}
              data-role={option.kind}
            >
              <span className="min-w-0">
                <span dir="auto" className="block truncate text-sm text-foreground own-direction">{option.name}</span>
                {hint && <span className="block text-xs text-muted-foreground">{text(hint)}</span>}
              </span>
              {option.managed ? (
                <span className="shrink-0 text-xs text-muted-foreground" title={t(`managed.${option.managed}.title`)} data-managed={option.managed}>
                  {t(`managed.${option.managed}.label`)}
                </span>
              ) : option.kind === 'own' && onLeave && scope.kind === 'workspace' ? (
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={!ready}
                  onClick={() => void leave()}
                  data-action="remove-from-workspace"
                >
                  <Trash2 size={14} />
                  {t('removeFromWorkspace')}
                </Button>
              ) : option.kind === 'own' ? (
                <span
                  className="shrink-0 text-xs text-muted-foreground"
                  title={
                    scope.kind === 'workspace' ? t('ownHint.workspace') : t('ownHint.other')
                  }
                >
                  {t('kept')}
                </span>
              ) : (
                <Button
                  variant="ghost"
                  size="icon"
                  aria-label={t('removeAria', { name: option.name })}
                  title={option.kind === 'policy' ? t('detach.confirm') : tc('remove')}
                  disabled={!ready}
                  onClick={() => void remove(option)}
                  data-action="remove-role"
                >
                  <Trash2 size={15} />
                </Button>
              )}
            </li>
          );
        })}
      </ul>
    );

  const addLabel = (kind: PickerKind) => t(`add.${kind}`);
  const addButton = (kind: PickerKind, offered: RoleOption[]) => (
    <Button
      variant="secondary"
      size="sm"
      onClick={() => {
        setNotice('');
        setPicker(kind);
      }}
      disabled={!ready || offered.length === 0}
      title={offered.length === 0 ? t('nothingMore') : undefined}
      data-action={`add-${kind}`}
    >
      {/* A text button, as every section's "+ …" (UX-06): the icon alone said nothing. */}
      <Plus size={14} />
      {addLabel(kind)}
    </Button>
  );

  // At an organization, its workspaces' groups are a section of their own.
  const split = scope.kind === 'organization';
  const inWorkspace = (o: RoleOption) => split && !!o.workspace;
  const heldWorkspaces = items.groups.filter(inWorkspace).sort((a, b) => a.name.localeCompare(b.name));
  const heldGroups = items.groups.filter((o) => !inWorkspace(o));
  const moreWorkspaces = more.filter(inWorkspace);
  const moreGroups = more.filter((o) => o.kind !== 'policy' && !inWorkspace(o));
  const morePolicies = more.filter((o) => o.kind === 'policy');
  const offered: Record<PickerKind, RoleOption[]> = { workspaces: moreWorkspaces, groups: moreGroups, policies: morePolicies };
  const loading = <p className="text-sm text-muted-foreground">{tc('loading')}</p>;
  const problemOf = (picked: RoleOption[]) => roleProblem(options, withRoles(options, held, picked), reachesOtherwise);

  return (
    <div className="space-y-4" data-member-role="">
      {error && (
        <Notice tone="error" icon={<AlertCircle size={14} />}>
          {text(error)}
        </Notice>
      )}
      {notice && <Notice tone="info">{notice}</Notice>}
      {split && (
        <Card title={tc('workspaces')} description={t('workspacesHelp')} actions={addButton('workspaces', moreWorkspaces)}>
          <div data-role-list="workspaces">{person === undefined ? loading : list(heldWorkspaces, t('empty.workspaces'))}</div>
        </Card>
      )}
      <Card title={tc('groups')} description={t(`groupsHelp.${scope.kind}`)} actions={addButton('groups', moreGroups)}>
        <div data-role-list="groups">{person === undefined ? loading : list(heldGroups, t('empty.groups'))}</div>
      </Card>
      <Card title={tc('policies')} description={t(`policiesHelp.${scope.kind}`)} actions={addButton('policies', morePolicies)}>
        <div data-role-list="policies">{person === undefined ? loading : list(items.policies, t('empty.policies'))}</div>
      </Card>
      {picker && (
        <RolePickerDialog
          open
          title={addLabel(picker)}
          options={offered[picker]}
          onClose={() => setPicker(null)}
          onAdd={add}
          problemOf={problemOf}
        />
      )}
      {confirmDialog}
    </div>
  );
}
