'use client';

// Shared primitives + helpers for the GitHub-style pull-request views.
import { useCallback, useMemo, useState } from 'react';
import { useFormatter, useTranslations } from 'next-intl';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  ChevronDown,
  ChevronRight,
  File,
  Folder,
  FolderOpen,
  GitMerge,
  GitPullRequest,
  GitPullRequestClosed,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { Ltr } from '@/components/ui/ltr';
import { msg, UserError, type Message, type Text, TextError } from '@/i18n/message';
import { mediumDate, parseDate, relativeTime } from '@/i18n/format';

// Stable DOM id for a file's diff card, so the tree can scroll to it.
export const diffAnchorId = (path: string) => `diff:${path}`;

// ---- Types (mirror the /api/code-review/* response shapes) ----------------

export interface Proposal {
  id: string;
  number: number;
  title: string;
  body: string;
  state: string;
  source_branch: string;
  target_branch: string;
  author: string;
  mergeable: boolean;
  approvals: number;
  html_url: string;
}

export interface Comment {
  id: string;
  path: string | null;
  line: number | null;
  body: string;
  author: string;
  created_at: string | null;
}

export interface Review {
  id: string;
  state: string; // approved | changes_requested | comment | pending
  body: string;
  author: string;
  submitted_at: string | null;
}

export interface DiffFile {
  path: string;
  status: string;
  additions: number;
  deletions: number;
  patch?: string | null;
  old_path?: string | null;
}

export interface CommitItem {
  sha: string;
  message: string;
  author: string;
  date: string | null;
}

export interface Branch {
  name: string;
  protected: boolean;
}

// ---- HTTP helper -----------------------------------------------------------

/** A refused request: its status, and what to show (the API's reason as received, else the status). */
export class RequestError extends TextError {
  constructor(
    readonly status: number,
    text: Text,
  ) {
    super(text);
    this.name = 'RequestError';
  }
}

/** The answer's JSON, or a `RequestError` with the API's reason (`detail`), else the status. */
export async function readJson<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail: string | null = null;
    try {
      const body = (await res.json()) as { detail?: string };
      if (body?.detail) detail = body.detail;
    } catch {
      // keep generic
    }
    throw new RequestError(res.status, detail ?? msg('code.errors.requestFailed', { status: res.status }));
  }
  return (await res.json()) as T;
}

/**
 * What to show of a failure: a refused request's text, a `UserError`'s message, the message of
 * another `Error` (the browser's, as received), else `fallback`.
 */
export function failureText(error: unknown, fallback: Message = msg('common.somethingWentWrong')): Text {
  if (error instanceof RequestError) return error.text;
  if (error instanceof UserError) return error.text;
  if (error instanceof Error && error.message) return error.message;
  return fallback;
}

/** "3 minutes ago" in the page's language; a date once older than 30 days. */
export function useTimeAgo(): (iso: string | null | undefined) => string {
  const format = useFormatter();
  return useCallback(
    (iso: string | null | undefined) => {
      const date = parseDate(iso);
      if (!date) return '';
      return Date.now() - date.getTime() < 30 * 86_400_000 ? relativeTime(format, date) : mediumDate(format, date);
    },
    [format],
  );
}

// ---- Avatar ----------------------------------------------------------------

const AVATAR_COLORS = [
  'bg-rose-500',
  'bg-orange-500',
  'bg-amber-500',
  'bg-emerald-500',
  'bg-teal-500',
  'bg-sky-500',
  'bg-indigo-500',
  'bg-violet-500',
  'bg-fuchsia-500',
];

function colorFor(seed: string): string {
  let h = 0;
  for (let i = 0; i < seed.length; i++) h = (h * 31 + seed.charCodeAt(i)) >>> 0;
  return AVATAR_COLORS[h % AVATAR_COLORS.length];
}

export function Avatar({ name, size = 20 }: { name: string; size?: number }) {
  const initial = (name || '?').trim().charAt(0).toUpperCase() || '?';
  return (
    <span
      className={cn(
        'inline-flex flex-shrink-0 items-center justify-center rounded-full font-semibold text-white',
        colorFor(name || '?'),
      )}
      style={{ width: size, height: size, fontSize: Math.round(size * 0.5) }}
      title={name}
    >
      {initial}
    </span>
  );
}

// ---- State badge -----------------------------------------------------------

export function StateBadge({ state, size = 'md' }: { state: string; size?: 'sm' | 'md' }) {
  const t = useTranslations('code.pr.state');
  const cfg =
    state === 'merged'
      ? { tone: 'bg-violet-500/15 text-violet-600', Icon: GitMerge, label: t('merged') }
      : state === 'closed'
        ? { tone: 'bg-red-500/15 text-red-600', Icon: GitPullRequestClosed, label: t('closed') }
        : { tone: 'bg-emerald-500/15 text-emerald-600', Icon: GitPullRequest, label: t('open') };
  const { tone, Icon, label } = cfg;
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-full font-medium',
        tone,
        size === 'sm' ? 'px-2 py-0.5 text-[11px]' : 'px-2.5 py-1 text-xs',
      )}
    >
      <Icon size={size === 'sm' ? 11 : 13} />
      {label}
    </span>
  );
}

// ---- Branch chip -----------------------------------------------------------

export function BranchChip({ name }: { name: string }) {
  return (
    <code dir="ltr" className="rounded bg-workspace-accent-10 px-1.5 py-0.5 font-mono text-[11px] text-foreground">
      {name}
    </code>
  );
}

// ---- Markdown --------------------------------------------------------------

export function Markdown({ children }: { children: string }) {
  return (
    <div
      dir="auto"
      className={cn(
        'prose prose-sm dark:prose-invert max-w-none [&_p]:my-1 [&_ul]:my-1 [&_ol]:my-1 [&_li]:my-0 [&_pre]:my-2 [&_h1]:text-base [&_h2]:text-sm [&_code]:rounded [&_code]:bg-background/60 [&_code]:px-1 [&_code]:text-xs',
        markdownCodeLtr,
      )}
    >
      <ReactMarkdown remarkPlugins={[remarkGfm]}>{children}</ReactMarkdown>
    </div>
  );
}

// ---- Diff viewer (salvaged + line numbers) ---------------------------------

function parseHunkStart(line: string): { oldLn: number; newLn: number } | null {
  // @@ -a,b +c,d @@
  const m = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(line);
  if (!m) return null;
  return { oldLn: parseInt(m[1], 10), newLn: parseInt(m[2], 10) };
}

export function DiffViewer({ files }: { files: DiffFile[] }) {
  const t = useTranslations('code.pr.diff');
  if (files.length === 0) {
    return <p className="text-xs text-muted-foreground">{t('noChanges')}</p>;
  }
  return (
    <div className="space-y-3">
      {files.map((f) => (
        <div
          key={f.path}
          id={diffAnchorId(f.path)}
          className="scroll-mt-2 overflow-hidden rounded-md border border-border/60"
        >
          <div className="flex items-center gap-2 border-b border-border/50 bg-muted/30 px-3 py-1.5 text-xs">
            <span className="rounded border border-border px-1 py-0.5 text-[10px] uppercase text-muted-foreground">
              {f.status}
            </span>
            <span dir="ltr" className="truncate font-mono">
              {f.old_path && f.old_path !== f.path ? `${f.old_path} → ${f.path}` : f.path}
            </span>
            <span className="ms-auto flex-shrink-0 font-mono">
              <Ltr>
                <span className="text-emerald-600">+{f.additions}</span>{' '}
                <span className="text-red-600">−{f.deletions}</span>
              </Ltr>
            </span>
          </div>
          {f.patch ? (
            <div dir="ltr" className="overflow-x-auto font-mono text-[12px] leading-[1.5]">
              {(() => {
                let oldLn = 0;
                let newLn = 0;
                return f.patch.split('\n').map((line, i) => {
                  const hunk = parseHunkStart(line);
                  if (hunk) {
                    oldLn = hunk.oldLn;
                    newLn = hunk.newLn;
                    return (
                      <div
                        key={i}
                        className="flex bg-workspace-accent-5 text-muted-foreground"
                      >
                        <span className="w-[5.5rem] flex-shrink-0 select-none" />
                        <span className="whitespace-pre px-2">{line}</span>
                      </div>
                    );
                  }
                  const isAdd = line.startsWith('+');
                  const isDel = line.startsWith('-');
                  const tone = isAdd
                    ? 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-400'
                    : isDel
                      ? 'bg-red-500/10 text-red-700 dark:text-red-400'
                      : 'text-foreground';
                  const oldCell = isAdd ? '' : String(oldLn);
                  const newCell = isDel ? '' : String(newLn);
                  if (!isAdd) oldLn += 1;
                  if (!isDel) newLn += 1;
                  return (
                    <div key={i} className={cn('flex', tone)}>
                      <span className="flex w-[5.5rem] flex-shrink-0 select-none border-e border-border/40 text-end text-[10px] text-muted-foreground/70">
                        <span className="w-1/2 px-1">{oldCell}</span>
                        <span className="w-1/2 px-1">{newCell}</span>
                      </span>
                      <span className="whitespace-pre px-2">{line || ' '}</span>
                    </div>
                  );
                });
              })()}
            </div>
          ) : (
            <p className="px-3 py-2 text-xs text-muted-foreground">{t('noInlineDiff')}</p>
          )}
        </div>
      ))}
    </div>
  );
}

// ---- Changed-files tree (GitHub-style) -------------------------------------

interface TreeNode {
  name: string;
  path: string;
  file?: DiffFile;
  children: Map<string, TreeNode>;
}

function buildFileTree(files: DiffFile[]): TreeNode {
  const root: TreeNode = { name: '', path: '', children: new Map() };
  for (const f of files) {
    const parts = f.path.split('/');
    let node = root;
    parts.forEach((part, i) => {
      let child = node.children.get(part);
      if (!child) {
        child = { name: part, path: parts.slice(0, i + 1).join('/'), children: new Map() };
        node.children.set(part, child);
      }
      if (i === parts.length - 1) child.file = f;
      node = child;
    });
  }
  return root;
}

function fileStatusColor(status: string): string {
  if (status === 'added') return 'text-emerald-600';
  if (status === 'deleted' || status === 'removed') return 'text-red-600';
  if (status === 'renamed') return 'text-violet-600';
  return 'text-amber-600';
}

function TreeRows({
  node,
  depth,
  collapsed,
  onToggle,
  onSelect,
}: {
  node: TreeNode;
  depth: number;
  collapsed: Set<string>;
  onToggle: (p: string) => void;
  onSelect: (p: string) => void;
}) {
  const entries = [...node.children.values()];
  const dirs = entries.filter((e) => !e.file).sort((a, b) => a.name.localeCompare(b.name));
  const leaves = entries.filter((e) => e.file).sort((a, b) => a.name.localeCompare(b.name));
  return (
    <>
      {dirs.map((d) => {
        const isCollapsed = collapsed.has(d.path);
        return (
          <div key={d.path}>
            <button
              onClick={() => onToggle(d.path)}
              className="flex w-full items-center gap-1 rounded px-1 py-0.5 text-start hover:bg-workspace-accent-10"
              style={{ paddingInlineStart: depth * 12 + 4 }}
            >
              {isCollapsed ? <ChevronRight size={12} /> : <ChevronDown size={12} />}
              {isCollapsed ? (
                <Folder size={12} className="text-muted-foreground" />
              ) : (
                <FolderOpen size={12} className="text-muted-foreground" />
              )}
              <span dir="ltr" className="truncate">{d.name}</span>
            </button>
            {!isCollapsed && (
              <TreeRows
                node={d}
                depth={depth + 1}
                collapsed={collapsed}
                onToggle={onToggle}
                onSelect={onSelect}
              />
            )}
          </div>
        );
      })}
      {leaves.map((l) => (
        <button
          key={l.path}
          onClick={() => onSelect(l.path)}
          className="flex w-full items-center gap-1 rounded px-1 py-0.5 text-start hover:bg-workspace-accent-10"
          style={{ paddingInlineStart: depth * 12 + 4 }}
          title={l.path}
        >
          <File size={12} className={cn('flex-shrink-0', fileStatusColor(l.file!.status))} />
          <span dir="ltr" className="truncate">{l.name}</span>
          <span className="ms-auto flex-shrink-0 whitespace-nowrap font-mono text-[10px]">
            <Ltr>
              <span className="text-emerald-600">+{l.file!.additions}</span>{' '}
              <span className="text-red-600">−{l.file!.deletions}</span>
            </Ltr>
          </span>
        </button>
      ))}
    </>
  );
}

export function DiffFileTree({
  files,
  onSelect,
}: {
  files: DiffFile[];
  onSelect: (path: string) => void;
}) {
  const root = useMemo(() => buildFileTree(files), [files]);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const toggle = (p: string) =>
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(p)) next.delete(p);
      else next.add(p);
      return next;
    });
  if (files.length === 0) return null;
  return (
    <div className="text-xs">
      <TreeRows
        node={root}
        depth={0}
        collapsed={collapsed}
        onToggle={toggle}
        onSelect={onSelect}
      />
    </div>
  );
}

// ---- Small buttons ---------------------------------------------------------

/** A clipped text in its own direction (dir="auto") lines up with its row and shows its beginning;
 * Chrome and Safari know only the prefixed value. Not through `cn`, which would keep one of the two. */
export const ownDirection = '[text-align:match-parent] [text-align:-webkit-match-parent]';
/** Code inside a Markdown text that follows its own direction reads left to right. Only inline
 * code is isolated: in a `pre`, that would add a line for the final newline. */
export const markdownCodeLtr = '[&_pre]:[direction:ltr] [&_:not(pre)>code]:[direction:ltr] [&_:not(pre)>code]:[unicode-bidi:isolate]';

export const btnPrimary =
  'inline-flex items-center justify-center gap-1.5 rounded-md bg-workspace-accent px-3 py-1.5 text-sm font-medium text-white transition-opacity hover:opacity-90 disabled:opacity-50';
export const btnOutline =
  'inline-flex items-center justify-center gap-1.5 rounded-md border border-border px-3 py-1.5 text-sm font-medium transition-colors hover:bg-workspace-accent-10 disabled:opacity-50';
