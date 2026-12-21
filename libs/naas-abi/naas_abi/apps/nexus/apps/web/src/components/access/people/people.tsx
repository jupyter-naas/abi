'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { X } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { translate, UserError } from '@/i18n/message';
import type { AttachmentView, PrincipalView } from '@/lib/iam-admin/types';
import { useAuthStore } from '@/stores/auth';
import { SearchBox } from '@/components/ui/search-box';
import type { ScopeMember } from '../access-directory';
import type { AccessViewProps } from '../access-props';
import { AttachForm, type PrincipalChoice } from '../attachments/attach-form';
import {
  assignableRoles,
  changeMemberRole,
  roleChangeable,
  type BuiltInRole,
  type RoleTarget,
  useRoleLabel,
} from '../roles/role-change';
import { usePlatformAccessLabel } from '../builtins';
import { principalLabel } from '../attachments/attachments-model';
import { groupHolders, peopleAt, type PersonRow } from './people-model';
import './people.css';

const message = (e: unknown) =>
  e instanceof UserError ? translate(e.text) : e instanceof Error ? e.message : String(e);

type Props = AccessViewProps & {
  /** Changes a member's role (tests pass a fake); the membership routes by default. */
  changeRole?: (target: RoleTarget, userId: string, role: BuiltInRole) => Promise<void>;
  /** How long the search waits for the typing to stop (tests pass 0). */
  searchDelayMs?: number;
};

/** Whom the platform's search asks IAM for: a text this long or longer. */
const SEARCH_MIN = 2;

function roleTarget(scope: AccessViewProps['scope']): RoleTarget | null {
  if (scope.level === 'workspace' && scope.workspaceId) return { level: 'workspace', workspaceId: scope.workspaceId };
  if (scope.level === 'organization' && scope.organizationId) {
    return { level: 'organization', organizationId: scope.organizationId };
  }
  return null;
}

/**
 * Who holds which role or policy at the scope: directly, or through a group that holds
 * policies there. A role that comes from the organization is shown read-only. Roles change as
 * memberships (`changeMemberRole`, the code Members uses), other policies are attached and
 * detached here; IAM decides every call. Platform › Users shows it to whoever may list the
 * attachments and not the accounts; each name opens the person's page.
 */
export function PeopleView({
  api,
  can,
  scope,
  directory,
  nonce = 0,
  open,
  changeRole = changeMemberRole,
  searchDelayMs = 250,
}: Props) {
  const t = useTranslations('access.people');
  const platformAccess = usePlatformAccessLabel();
  const tc = useTranslations('common');
  const roleLabel = useRoleLabel();
  const selfId = useAuthStore((s) => s.user?.id ?? null);
  const [attachments, setAttachments] = useState<AttachmentView[] | null>(null);
  const [members, setMembers] = useState<ScopeMember[]>([]);
  const [rows, setRows] = useState<PersonRow[]>([]);
  const [error, setError] = useState<string | null>(null);
  // What could not be read while the rest did: shown above the table, never swallowed.
  const [notices, setNotices] = useState<string[]>([]);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [filter, setFilter] = useState('');
  // The platform finds anyone IAM lets the caller list (`GET /principals?q=`), not only
  // those who hold something at the platform.
  const searches = scope.level === 'platform' && can('iam:ListPrincipals');
  // The results of a search, for the text they answer: while the next one is pending, the
  // previous text's are not shown, nor clicked.
  const [found, setFound] = useState<{ text: string; items: PrincipalView[] }>({ text: '', items: [] });
  const wanted = filter.trim();
  useEffect(() => {
    if (!searches || wanted.length < SEARCH_MIN) {
      setFound({ text: '', items: [] });
      return;
    }
    let cancelled = false;
    const timer = setTimeout(() => {
      api
        .listPrincipals('user', undefined, wanted)
        .then((page) => !cancelled && setFound({ text: wanted, items: page.items }))
        .catch(() => !cancelled && setFound({ text: wanted, items: [] }));
    }, searchDelayMs);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [api, searches, wanted, searchDelayMs]);

  const load = useCallback(async () => {
    try {
      const missing: string[] = [];
      const [found, people] = await Promise.all([
        api.listAttachments(scope.value ? { scope: scope.value } : {}),
        directory.members(scope).catch((e: unknown) => {
          missing.push(t('membersFailed', { error: e instanceof UserError ? translate(e.text) : message(e) }));
          return [] as ScopeMember[];
        }),
      ]);
      // At the platform, what is attached everywhere; an org's or a workspace's attachments are theirs.
      const here = found.items.filter((a) => a.scope === scope.value);
      const groups = await Promise.all(
        groupHolders(here).map((id) =>
          api.getGroup(id).catch((e: unknown) => {
            const name = here.find((a) => a.principal_id === id)?.principal?.name ?? id;
            missing.push(t('groupMembersFailed', { name, error: message(e) }));
            return null;
          }),
        ),
      );
      setAttachments(here);
      setMembers(people);
      setRows(peopleAt(here, people, groups.flatMap((g) => (g ? [g] : []))));
      setNotices(missing);
      setError(null);
    } catch (e) {
      setAttachments([]);
      setError(message(e));
    }
  }, [api, directory, scope, t]);

  useEffect(() => {
    void load();
  }, [load, nonce]);

  const choices = useMemo<PrincipalChoice[]>(() => {
    const seen = new Map<string, PrincipalChoice>();
    for (const m of members) seen.set(m.userId, { id: m.userId, label: m.name || m.email || m.userId, kind: 'user' });
    for (const r of rows) if (!seen.has(r.id)) seen.set(r.id, { id: r.id, label: r.label, kind: r.kind });
    return [...seen.values()];
  }, [members, rows]);

  const target = roleTarget(scope);
  const roles = assignableRoles(scope.level);
  const mayAttach = can('iam:AttachPolicy');
  const mayDetach = can('iam:DetachPolicy');

  const run = async (call: () => Promise<unknown>) => {
    try {
      await call();
      setError(null);
      await load();
    } catch (e) {
      setError(message(e));
    }
  };

  if (attachments === null) {
    return error ? <p className="access-source-note" role="alert">{error}</p> : <p className="access-empty">{tc('loading')}</p>;
  }

  const query = filter.trim().toLowerCase();
  const shown = rows.filter((r) => !query || `${r.label} ${r.email} ${r.id} ${r.principalId}`.toLowerCase().includes(query));
  const listed = new Set(rows.flatMap((r) => [r.id, r.principalId]).filter(Boolean));
  const others = found.text === wanted ? found.items.filter((p) => !listed.has(p.id)) : [];
  // A person's page takes their IAM id; a group's, its id.
  // A row opens its page only by its IAM id: never a member's Nexus id.
  const opens = (row: PersonRow) => (!row.principalId ? undefined : row.kind === 'group' ? open?.group : open?.person);

  return (
    <div className="access-people">
      <div className="access-people-toolbar">
        <SearchBox
          className="access-input-grow"
          label={t('filterLabel')}
          placeholder={searches ? t('findPlaceholder') : t('filterPlaceholder')}
          value={filter}
          onChange={setFilter}
        />
      </div>
      {error && <p className="access-source-note" role="alert">{error}</p>}
      {notices.map((notice) => (
        <p key={notice} className="access-source-note" role="status" data-people-notice="">
          {notice}
        </p>
      ))}
      <div className="access-table-wrap">
        <table className="access-table">
          <thead>
            <tr>
              <th>{tc('who')}</th>
              <th>{tc('role')}</th>
              <th>{t('columns.policies')}</th>
              <th>{t('columns.viaGroups')}</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((person) => {
              const changeable =
                !!target &&
                mayAttach &&
                person.member &&
                roles.length > 0 &&
                roleChangeable({ role: person.role, inherited: person.inherited, userId: person.id, selfId });
              return (
                <tr key={person.id} className="access-table-row" data-person={person.id}>
                  <td>
                    {opens(person) ? (
                      <button
                        type="button"
                        className="access-people-open"
                        aria-label={t('openNamed', { name: person.label })}
                        onClick={() => opens(person)?.(person.principalId, person.label)}
                      >
                        {person.label}
                      </button>
                    ) : (
                      <span className="access-people-name">{person.label}</span>
                    )}
                    {person.kind !== 'user' && <span className="access-people-kind">{t('kind', { kind: person.kind })}</span>}
                    {person.email && person.email !== person.label && <span className="access-people-sub">{person.email}</span>}
                  </td>
                  <td>
                    {changeable && target ? (
                      <select
                        className="access-input"
                        aria-label={t('roleOf', { name: person.label })}
                        value={person.role ?? ''}
                        onChange={(e) => void run(() => changeRole(target, person.id, e.target.value as BuiltInRole))}
                      >
                        {person.role === null && <option value="">{tc('noRole')}</option>}
                        {roles.map((role) => (
                          <option key={role} value={role}>
                            {roleLabel(role)}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <span data-role={person.role ?? ''}>
                        {person.role ? roleLabel(person.role) : '–'}
                        {person.inherited && (
                          <span
                            className="access-people-badge"
                            title={t('inheritedTitle')}
                          >
                            {t('fromOrganization')}
                          </span>
                        )}
                      </span>
                    )}
                    {person.withRole.length > 0 && (
                      <p
                        className="access-people-with-role"
                        data-with-role=""
                        title={t('withRoleTitle')}
                      >
                        {t('withRole', { name: platformAccess })}
                      </p>
                    )}
                  </td>
                  <td>
                    <ul className="access-people-chips">
                      {person.direct.map((a) => (
                        <li key={a.id} className="access-people-chip" data-held={a.policy_id}>
                          {a.policy_name ?? a.policy_id}
                          {mayDetach &&
                            (confirming === a.id ? (
                              <>
                                <button
                                  type="button"
                                  className="access-button access-att-button-danger"
                                  onClick={() => {
                                    setConfirming(null);
                                    void run(() =>
                                      api.detach({ policy_id: a.policy_id, principal_id: a.principal_id, scope: a.scope }),
                                    );
                                  }}
                                >
                                  {t('confirmDetach')}
                                </button>
                                <button type="button" className="access-button" onClick={() => setConfirming(null)}>
                                  {t('keep')}
                                </button>
                              </>
                            ) : (
                              <button
                                type="button"
                                className="access-people-chip-remove"
                                aria-label={t('detachNamed', { policy: a.policy_name ?? a.policy_id, name: person.label })}
                                onClick={() => setConfirming(a.id)}
                              >
                                <X size={12} />
                              </button>
                            ))}
                        </li>
                      ))}
                    </ul>
                  </td>
                  <td>
                    {person.viaGroups.map((g) => (
                      <p key={g.groupId} className="access-people-via" data-via={g.groupId}>
                        {open?.group ? (
                          <button type="button" className="access-holding-link" onClick={() => open.group?.(g.groupId, g.groupLabel)}>
                            <strong>{g.groupLabel}</strong>
                          </button>
                        ) : (
                          <strong>{g.groupLabel}</strong>
                        )}
                        : {g.policies.map((p) => p.name).join(', ')}
                      </p>
                    ))}
                  </td>
                </tr>
              );
            })}
            {shown.length === 0 && others.length === 0 && (
              <tr>
                <td colSpan={4} className="access-empty">
                  {query ? t('nobodyMatches') : t('nobodyHolds')}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {others.length > 0 && (
        <section className="access-person-section" aria-label={t('othersAria')}>
          <h4 className="access-person-heading">{t('othersHeading')}</h4>
          <ul className="access-person-groups">
            {others.map((p) => (
              <li key={p.id} data-found={p.id}>
                {open?.person ? (
                  <button type="button" className="access-people-open" aria-label={t('openNamed', { name: principalLabel(p, p.id) })} onClick={() => open.person?.(p.id, principalLabel(p, p.id))}>
                    {principalLabel(p, p.id)}
                  </button>
                ) : (
                  principalLabel(p, p.id)
                )}{' '}
                {p.email && p.email !== principalLabel(p, p.id) && <span className="access-people-sub">{p.email}</span>}
              </li>
            ))}
          </ul>
        </section>
      )}
      {mayAttach && <AttachForm api={api} scope={scope.value} principals={choices} onAttached={() => void load()} />}
    </div>
  );
}
