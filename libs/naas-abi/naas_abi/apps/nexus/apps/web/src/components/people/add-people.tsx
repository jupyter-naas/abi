'use client';

import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { AlertCircle, Mail, Search, UserPlus } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { getApiUrl } from '@/lib/config';
import { cn } from '@/lib/utils';
import {
  CANDIDATE_DELAY_MS,
  CANDIDATE_MIN_CHARS,
  candidateLabel,
  candidateQuery,
  createPeopleApi,
  createUserHref,
  type MemberCandidate,
  type PeopleApi,
} from '@/lib/people';
import { InvitedBadge } from './member-status';
import {
  addPeopleListing,
  moveActive,
  optionText,
  type AddPeopleOption,
  type FoundPeople,
} from './add-people-model';
import { Notice } from '@/components/ui/notice';

function avatarUrl(avatar: string | null | undefined): string {
  if (!avatar) return '';
  return avatar.startsWith('/') ? `${getApiUrl()}${avatar}` : avatar;
}

function Avatar({ name, avatar }: { name: string; avatar?: string | null }) {
  const src = avatarUrl(avatar);
  if (src) {
    // eslint-disable-next-line @next/next/no-img-element
    return <img src={src} alt="" className="h-8 w-8 shrink-0 object-cover" />;
  }
  return (
    <span
      aria-hidden
      className="flex h-8 w-8 shrink-0 items-center justify-center bg-primary text-sm text-primary-foreground"
    >
      {(name || '?').charAt(0).toUpperCase()}
    </span>
  );
}

const NO_MEMBERS: ReadonlySet<string> = new Set();

/**
 * Add people (Workspace settings › Members): a search box over the workspace's organization.
 * It asks from two characters on, once the typing stops; a suggestion shows avatar, name and
 * email. Picking one offers to add them to the workspace, or to add them and send them an
 * invitation: they keep their level (Member when they have none), and their roles are changed on
 * their page (Edit). With no
 * match (or an email no suggestion has), "Create user '<text>'" in the list, or the Create user
 * button under the box, opens the create page prefilled. The listbox follows the
 * WAI-ARIA combobox pattern: arrows, Home and End move, Enter picks, Escape closes.
 */
export function AddPeople({
  workspaceId,
  memberIds = NO_MEMBERS,
  onAdded,
  navigate,
  api,
  searchDelayMs = CANDIDATE_DELAY_MS,
  autoFocus = false,
}: {
  workspaceId: string;
  /** Members already here: never suggested, even when the API still lists them. */
  memberIds?: ReadonlySet<string>;
  /** `pending`: they were asked to join (#905: someone who signed in and is not of the
   *  organization joins once they accept), not added. */
  onAdded: (candidate: MemberCandidate, emailSent: boolean, pending: boolean) => void | Promise<void>;
  /** Opens the create page (the router's push). */
  navigate: (href: string) => void;
  /** Tests pass fakes. */
  api?: Pick<PeopleApi, 'candidates' | 'addMember'>;
  searchDelayMs?: number;
  /** Focus the box on mount (the Add people dialog). */
  autoFocus?: boolean;
}) {
  const client = useMemo(() => api ?? createPeopleApi(), [api]);
  const id = useId();
  const listId = `${id}-listbox`;
  const optionId = (index: number) => `${id}-option-${index}`;
  const inputRef = useRef<HTMLInputElement>(null);
  const refocus = useRef(false);

  const [text, setText] = useState('');
  const [found, setFound] = useState<FoundPeople>({ text: '', items: [] });
  const [searchError, setSearchError] = useState('');
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const [picked, setPicked] = useState<MemberCandidate | null>(null);
  const [adding, setAdding] = useState<MemberCandidate | null>(null);
  const [addError, setAddError] = useState('');

  const query = candidateQuery(text);
  useEffect(() => {
    if (!query) {
      setFound({ text: '', items: [] });
      setSearchError('');
      return;
    }
    const controller = new AbortController();
    const timer = setTimeout(() => {
      client
        .candidates(workspaceId, query, controller.signal)
        .then((items) => {
          if (controller.signal.aborted) return;
          setFound({ text: query, items });
          setSearchError('');
        })
        .catch((error: unknown) => {
          if (controller.signal.aborted) return;
          setFound({ text: query, items: [] });
          setSearchError(error instanceof Error ? error.message : 'Failed to search people');
        });
    }, searchDelayMs);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [client, workspaceId, query, searchDelayMs]);

  const listing = addPeopleListing(text, found, memberIds);
  const options = listing.options;
  const createOption = listing.ready && !adding && !picked ? options.find((o) => o.kind === 'create') : undefined;
  const matched = options.some((o) => o.kind === 'candidate');
  const expanded = open && query !== null && !adding && !picked;
  const activeIndex = active < options.length ? active : -1;

  const choose = (option: AddPeopleOption) => {
    setOpen(false);
    setActive(-1);
    if (option.kind === 'create') {
      navigate(createUserHref(workspaceId, option.text));
      return;
    }
    setPicked(option.candidate);
    setAddError('');
  };

  // Back in the box once an add is done or a pick is cancelled (it is disabled meanwhile).
  useEffect(() => {
    if (!adding && !picked && refocus.current) {
      refocus.current = false;
      inputRef.current?.focus();
    }
  }, [adding, picked]);

  /** Into the workspace: their level kept (Member when they have none), no admin, no group; with
   *  `notify`, sent an invitation. */
  const add = async (candidate: MemberCandidate, notify: boolean) => {
    setAdding(candidate);
    setAddError('');
    try {
      const { emailSent, pending } = await client.addMember(workspaceId, {
        userId: candidate.user_id,
        level: null,
        admin: false,
        capabilities: [],
        notify,
      });
      await onAdded(candidate, emailSent, pending === true);
      setPicked(null);
      setText('');
      setFound({ text: '', items: [] });
    } catch (error) {
      setAddError(error instanceof Error ? error.message : 'Failed to add the member');
    } finally {
      refocus.current = true;
      setAdding(null);
    }
  };

  const onKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Escape') {
      if (expanded) {
        event.preventDefault();
        setOpen(false);
        setActive(-1);
      } else if (text) {
        event.preventDefault();
        setText('');
      }
      return;
    }
    if (event.key === 'Enter') {
      if (expanded && activeIndex >= 0) {
        event.preventDefault();
        choose(options[activeIndex]);
      }
      return;
    }
    if (['ArrowDown', 'ArrowUp'].includes(event.key) || (expanded && ['Home', 'End'].includes(event.key))) {
      event.preventDefault();
      setOpen(true);
      setActive((current) => moveActive(current, event.key, options.length));
    }
  };

  return (
    <div className="space-y-3" data-add-people>
      <div className="relative">
        <label htmlFor={`${id}-input`} className="sr-only">
          Add people
        </label>
        <Search
          size={14}
          aria-hidden
          className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground"
        />
        <Input
          ref={inputRef}
          id={`${id}-input`}
          type="text"
          role="combobox"
          aria-autocomplete="list"
          aria-expanded={expanded}
          aria-controls={expanded ? listId : undefined}
          aria-activedescendant={expanded && activeIndex >= 0 ? optionId(activeIndex) : undefined}
          autoComplete="off"
          autoFocus={autoFocus}
          value={text}
          disabled={!!adding || !!picked}
          onChange={(event) => {
            setText(event.target.value);
            setOpen(true);
            setActive(-1);
          }}
          onFocus={() => setOpen(true)}
          onBlur={() => setOpen(false)}
          onKeyDown={onKeyDown}
          placeholder={`Search the organization by name or email (${CANDIDATE_MIN_CHARS}+ characters)`}
          className="pl-9"
        />
        {expanded && (
          <ul
            id={listId}
            role="listbox"
            aria-label="People"
            className="absolute left-0 right-0 top-full z-20 mt-1 max-h-80 overflow-auto border border-border bg-popover text-popover-foreground shadow-md"
          >
            {!listing.ready ? (
              <li role="presentation" className="px-3 py-2 text-xs text-muted-foreground">
                Searching…
              </li>
            ) : (
              options.map((option, index) => (
                <li
                  key={option.key}
                  id={optionId(index)}
                  role="option"
                  aria-selected={index === activeIndex}
                  data-option={option.kind}
                  // Keeps the focus in the box: the click picks, the blur does not close first.
                  onMouseDown={(event) => event.preventDefault()}
                  onMouseEnter={() => setActive(index)}
                  onClick={() => choose(option)}
                  className={cn(
                    'flex cursor-pointer items-center gap-3 px-3 py-2 text-sm',
                    index === activeIndex ? 'bg-accent text-accent-foreground' : 'hover:bg-muted'
                  )}
                >
                  {option.kind === 'candidate' ? (
                    <>
                      <Avatar name={candidateLabel(option.candidate)} avatar={option.candidate.avatar} />
                      <span className="min-w-0 flex-1">
                        <span className="flex items-center gap-2 truncate font-medium">
                          {candidateLabel(option.candidate)}
                          <InvitedBadge status={option.candidate.status} />
                        </span>
                        <span className="block truncate text-xs text-muted-foreground">{option.candidate.email}</span>
                      </span>
                    </>
                  ) : (
                    <>
                      <span
                        aria-hidden
                        className="flex h-8 w-8 shrink-0 items-center justify-center border border-dashed border-border text-muted-foreground"
                      >
                        <UserPlus size={14} />
                      </span>
                      <span className="min-w-0 flex-1 truncate">{optionText(option)}</span>
                    </>
                  )}
                </li>
              ))
            )}
            {listing.ready && listing.excluded > 0 && (
              <li role="presentation" className="border-t border-border px-3 py-2 text-xs text-muted-foreground" data-excluded>
                {listing.excluded === 1
                  ? '1 match is already a member here.'
                  : `${listing.excluded} matches are already members here.`}
              </li>
            )}
          </ul>
        )}
      </div>
      {searchError && (
        <Notice tone="error" icon={<AlertCircle size={14} />}>
          {searchError}
        </Notice>
      )}
      {createOption?.kind === 'create' && (
        <div
          className="flex items-center justify-between gap-3 border border-dashed border-border px-3 py-2 text-sm"
          data-add-people-create
        >
          <span className="min-w-0 truncate text-muted-foreground">
            {matched
              ? `'${createOption.text}' is not in this organization yet.`
              : `No one in this organization matches '${createOption.text}'.`}
          </span>
          <Button
            size="sm"
            onClick={() => navigate(createUserHref(workspaceId, createOption.text))}
            data-action="create"
          >
            <UserPlus size={14} />
            Create user
          </Button>
        </div>
      )}
      <p className="text-xs text-muted-foreground">
        Suggests people of this workspace&apos;s organization who are not members here yet. For
        someone else, type their email, then Create user.
      </p>

      {picked && (
        <div className="flex flex-col gap-3 border border-border bg-card p-3 sm:flex-row sm:items-center" data-add-people-pick>
          <div className="flex min-w-0 flex-1 items-center gap-3">
            <Avatar name={candidateLabel(picked)} avatar={picked.avatar} />
            <div className="min-w-0">
              <p className="flex items-center gap-2 truncate text-sm font-medium">
                {candidateLabel(picked)}
                <InvitedBadge status={picked.status} />
              </p>
              <p className="truncate text-xs text-muted-foreground">{picked.email}</p>
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button size="sm" variant="secondary" onClick={() => void add(picked, false)} disabled={!!adding} data-action="add">
              Add to workspace
            </Button>
            <Button size="sm" onClick={() => void add(picked, true)} disabled={!!adding} data-action="invite">
              <Mail size={14} />
              Invite &amp; send invitation
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setPicked(null);
                refocus.current = true;
              }}
              disabled={!!adding}
              data-action="cancel-pick"
            >
              Cancel
            </Button>
          </div>
        </div>
      )}
      {adding && (
        <p className="text-xs text-muted-foreground" role="status" data-adding>
          Adding {candidateLabel(adding)}…
        </p>
      )}
      {addError && (
        <Notice tone="error" icon={<AlertCircle size={14} />}>
          {addError}
        </Notice>
      )}
    </div>
  );
}
