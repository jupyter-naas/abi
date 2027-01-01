'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { useParams, useSearchParams } from 'next/navigation';
import { useFormatter, useTranslations } from 'next-intl';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { linkedImages, MarkdownImage } from '@/components/markdown/markdown-image';
import {
  ChevronDown,
  ChevronRight,
  Code,
  File as FileIcon,
  Folder,
  GitBranch,
  History,
  KeyRound,
  Loader2,
  UploadCloud,
} from 'lucide-react';
import { CopyButton } from '@/components/ui/copy-button';
import { StartSessionLink } from '@/components/agent-session/start-session-link';
import { Dialog } from '@/components/ui/dialog';
import { authFetch } from '@/stores/auth';
import { readCodeRepos } from '@/lib/code-repos';
import { useCodeStore } from '@/stores/code';
import { ltrText } from '@/i18n/bidi';
import { msg, UserError, useText, type Text } from '@/i18n/message';
import { fileSize } from '@/i18n/format';
import { failureText, useTimeAgo } from './pulls/_components/prkit';
import { PublishToGitHub } from './publish-to-github';

interface Entry {
  name: string;
  path: string;
  type: 'file' | 'dir';
  size: number;
}
interface FileContent {
  path: string;
  name: string;
  size: number;
  text: string | null;
  is_binary: boolean;
}
interface Branch {
  name: string;
  protected: boolean;
}
interface Commit {
  sha: string;
  message: string;
  author: string;
  date: string | null;
}

/** Why the API refused a read, in its own words when it gives them. */
async function refusal(res: Response): Promise<Error> {
  const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
  if (typeof body?.detail === 'string' && body.detail) return new Error(body.detail);
  return new UserError(msg('code.errors.failed', { status: res.status }));
}

export default function RepoCodePage() {
  const t = useTranslations('code.repo');
  const tc = useTranslations('common');
  const text = useText();
  const format = useFormatter();
  const timeAgo = useTimeAgo();
  const params = useParams();
  const workspaceId = typeof params?.workspaceId === 'string' ? params.workspaceId : '';
  const owner = typeof params?.owner === 'string' ? params.owner : '';
  const repo = typeof params?.repo === 'string' ? params.repo : '';
  const repoId = `${owner}/${repo}`;
  const codeBase = `/workspace/${workspaceId}/code`;
  const q = `workspace_id=${encodeURIComponent(workspaceId)}&repo_id=${encodeURIComponent(repoId)}`;

  const [branches, setBranches] = useState<Branch[]>([]);
  // `?ref=` opens a branch (a session's link to its branch).
  const askedRef = useSearchParams()?.get('ref') ?? '';
  const [ref, setRef] = useState(askedRef);
  const [path, setPath] = useState('');
  const [entries, setEntries] = useState<Entry[]>([]);
  const [file, setFile] = useState<FileContent | null>(null);
  const [readme, setReadme] = useState<string | null>(null);
  const [cloneUrl, setCloneUrl] = useState('');
  const [empty, setEmpty] = useState(false);
  const [latest, setLatest] = useState<Commit | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<Text | null>(null);
  // Clone dialog + on-demand personal access token (private repos need auth).
  const [cloneOpen, setCloneOpen] = useState(false);
  const [isPrivate, setIsPrivate] = useState(true);
  const [gitToken, setGitToken] = useState<{
    username: string;
    token: string;
    expires_at: string | null;
  } | null>(null);
  const [tokenBusy, setTokenBusy] = useState(false);
  const [tokenErr, setTokenErr] = useState<Text | null>(null);

  // Resolve branches + clone url + default ref once.
  useEffect(() => {
    if (!workspaceId || !repoId) return;
    void (async () => {
      try {
        const [bRes, rRes] = await Promise.all([
          authFetch(`/api/coding-environments/branches?${q}`),
          // Live (a push changes `empty` and the default branch), shared with the layout's read.
          readCodeRepos(workspaceId, { force: true }),
        ]);
        const bs = bRes.ok ? ((await bRes.json()) as Branch[]) : [];
        setBranches(bs);
        // A link to a branch that is gone opens the default one.
        if (askedRef && bs.length > 0 && !bs.some((b) => b.name === askedRef)) setRef('');
        if (rRes.ok) {
          const repos = (await rRes.json()) as Array<{
            repo_id: string;
            clone_url: string;
            default_branch: string;
            empty: boolean;
            private: boolean;
          }>;
          const m = repos.find((r) => r.repo_id === repoId);
          if (m) {
            setCloneUrl(m.clone_url);
            setEmpty(m.empty);
            setIsPrivate(m.private);
            setRef((prev) => prev || m.default_branch || bs[0]?.name || 'main');
          }
        }
      } catch (e) {
        setError(failureText(e));
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workspaceId, repoId]);

  // Publish the browsed ref to the shell status footer (real Forgejo branch).
  useEffect(() => {
    if (!ref) return;
    useCodeStore.getState().setSelectedRepoId(repoId);
    useCodeStore.getState().setActiveBranch(ref);
  }, [ref, repoId]);

  // The folder (and its branch) that the entries and the README on the page belong to.
  const shownDir = useRef('');

  const loadDir = useCallback(
    async (dirPath: string, atRef: string) => {
      const dir = `${atRef}:${dirPath}`;
      setLoading(true);
      setFile(null);
      setError(null);
      try {
        const res = await authFetch(
          `/api/coding-environments/repo-contents?${q}&path=${encodeURIComponent(dirPath)}&ref=${encodeURIComponent(atRef)}`,
        );
        if (!res.ok) throw await refusal(res);
        const data = (await res.json()) as Entry[];
        setEntries(data);
        if (shownDir.current !== dir) setReadme(null);
        shownDir.current = dir;
        const readmeEntry = data.find((e) => e.type === 'file' && /^readme\.md$/i.test(e.name));
        if (readmeEntry) {
          const fr = await authFetch(
            `/api/coding-environments/repo-file?${q}&path=${encodeURIComponent(readmeEntry.path)}&ref=${encodeURIComponent(atRef)}`,
          );
          if (!fr.ok) throw await refusal(fr);
          setReadme(((await fr.json()) as FileContent).text);
        } else {
          setReadme(null);
        }
      } catch (e) {
        setError(failureText(e));
        // A failed read empties no folder: what was read of this one before stays.
        if (shownDir.current !== dir) {
          setEntries([]);
          setReadme(null);
          shownDir.current = '';
        }
      } finally {
        setLoading(false);
      }
    },
    [q],
  );

  useEffect(() => {
    if (ref) void loadDir(path, ref);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ref, path]);

  // Latest commit on this branch — the GitHub-style header above the files.
  useEffect(() => {
    if (!ref) return;
    void (async () => {
      try {
        const res = await authFetch(
          `/api/coding-environments/repo-commits?${q}&ref=${encodeURIComponent(ref)}&limit=1`,
        );
        const data = res.ok ? ((await res.json()) as Commit[]) : [];
        setLatest(data[0] ?? null);
      } catch {
        setLatest(null);
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ref]);

  const openFile = async (entry: Pick<Entry, 'path'>) => {
    setLoading(true);
    setError(null);
    try {
      const res = await authFetch(
        `/api/coding-environments/repo-file?${q}&path=${encodeURIComponent(entry.path)}&ref=${encodeURIComponent(ref)}`,
      );
      if (!res.ok) throw await refusal(res); // A submodule, for example.
      setFile((await res.json()) as FileContent);
    } catch (e) {
      setError(failureText(e));
    } finally {
      setLoading(false);
    }
  };

  // Refresh in the footer reads what is open again: the file, else the folder.
  useEffect(() => {
    const onRefresh = () => {
      if (file) void openFile(file);
      else if (ref) void loadDir(path, ref);
    };
    window.addEventListener('nexus-code-refresh', onRefresh);
    return () => window.removeEventListener('nexus-code-refresh', onRefresh);
  });

  // Local Forgejo serves a self-signed cert, so a clone against a *.localhost
  // host needs TLS verification turned off for that one command. Match the host
  // only (not the whole URL) so a repo name containing "localhost" can't trip it.
  const insecureClone = (() => {
    try {
      const host = cloneUrl ? new URL(cloneUrl).hostname : '';
      return host === 'localhost' || host.endsWith('.localhost');
    } catch {
      return false;
    }
  })();
  const gitClone = (url: string) =>
    url ? `git clone ${insecureClone ? '-c http.sslVerify=false ' : ''}${url}` : '';
  // Once a token is minted, embed `username:token` after the URL's scheme so the
  // clone needs no interactive credential prompt (mirrors the Branches push panel).
  const authedUrl =
    gitToken && cloneUrl
      ? cloneUrl.replace(
          /^(https?:\/\/)/,
          `$1${encodeURIComponent(gitToken.username)}:${encodeURIComponent(gitToken.token)}@`,
        )
      : '';

  const generateToken = async () => {
    setTokenBusy(true);
    setTokenErr(null);
    try {
      const res = await authFetch('/api/coding-environments/git-token', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ workspace_id: workspaceId, repo_id: repoId }),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: string };
        if (body?.detail) throw new Error(body.detail);
        throw new UserError(msg('code.errors.failed', { status: res.status }));
      }
      setGitToken((await res.json()) as NonNullable<typeof gitToken>);
    } catch (e) {
      setTokenErr(failureText(e));
    } finally {
      setTokenBusy(false);
    }
  };

  const crumbs = path ? path.split('/') : [];

  if (empty) {
    return (
      <div className="flex h-full items-center justify-center p-6">
        <div className="max-w-md space-y-3 text-center">
          <UploadCloud size={28} className="mx-auto text-workspace-accent" />
          <h2 className="text-sm font-medium">{t('emptyTitle')}</h2>
          <p className="text-xs text-muted-foreground">{t('emptyDescription')}</p>
          <Link
            href={`${codeBase}/r/${repoId}/branches`}
            className="inline-flex items-center gap-1.5 rounded-md bg-workspace-accent px-3 py-1.5 text-xs font-medium text-white hover:opacity-90"
          >
            {t('setUp')}
          </Link>
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col">
      <div className="flex flex-wrap items-center gap-2 border-b border-border/50 px-4 py-2">
        <div className="flex items-center gap-1.5 rounded-md border border-border px-2 py-1 text-xs">
          <GitBranch size={13} className="text-muted-foreground" />
          <select
            value={ref}
            onChange={(e) => {
              setPath('');
              setRef(e.target.value);
            }}
            className="bg-transparent outline-none"
          >
            {branches.map((b) => (
              <option key={b.name} value={b.name}>
                {ltrText(b.name)}
              </option>
            ))}
          </select>
        </div>
        <div className="ms-auto flex flex-wrap items-center gap-2">
          <StartSessionLink
            workspaceId={workspaceId}
            repoId={repoId}
            branch={ref}
            className="flex items-center gap-1.5 border border-border px-3 py-1 text-xs font-medium hover:bg-workspace-accent-10"
          />
          <PublishToGitHub workspaceId={workspaceId} repoId={repoId} />
          <button
            onClick={() => setCloneOpen((v) => !v)}
            className="flex items-center gap-1.5 rounded-md bg-workspace-accent px-3 py-1 text-xs font-medium text-white hover:opacity-90"
          >
            <Code size={13} />
            {t('clone.button')}
            <ChevronDown size={13} />
          </button>

          <Dialog
            open={cloneOpen}
            title={t('clone.title')}
            onClose={() => setCloneOpen(false)}
            description={
              isPrivate
                ? t.rich('clone.private', {
                    strong: (chunks) => <span className="font-medium text-foreground">{chunks}</span>,
                  })
                : t('clone.public')
            }
          >
            <div className="space-y-3 text-xs">
              {/* Plain URL — works, but git will prompt for the credentials above. */}
              <div>
                <div className="mb-1 text-caption font-medium uppercase tracking-wide text-muted-foreground">
                  {t('clone.command')}
                </div>
                <div className="flex items-start gap-2 rounded-md border border-border bg-muted/30 p-2">
                  <code className="min-w-0 flex-1 break-all font-mono">{gitClone(cloneUrl)}</code>
                  <CopyButton value={gitClone(cloneUrl)} label={t('clone.copyCommand')} className="-my-1 shrink-0" />
                </div>
              </div>

              {isPrivate &&
                (!gitToken ? (
                <div className="space-y-2">
                  <button
                    onClick={generateToken}
                    disabled={tokenBusy}
                    className="flex w-full items-center justify-center gap-1.5 rounded-md border border-workspace-accent px-2.5 py-1.5 font-medium text-workspace-accent hover:bg-workspace-accent-10 disabled:opacity-50"
                  >
                    {tokenBusy ? (
                      <Loader2 size={13} className="animate-spin" />
                    ) : (
                      <KeyRound size={13} />
                    )}
                    {t('clone.generateToken')}
                  </button>
                  <p className="text-muted-foreground">{t('clone.generateHint')}</p>
                </div>
              ) : (
                <div className="space-y-2">
                  <div>
                    <div className="mb-1 flex items-center gap-1.5 text-caption font-medium uppercase tracking-wide text-workspace-accent">
                      <KeyRound size={11} />
                      {t('clone.ready')}
                    </div>
                    <div className="flex items-start gap-2 rounded-md border border-workspace-accent/40 bg-workspace-accent-5 p-2">
                      <code className="min-w-0 flex-1 break-all font-mono">
                        {gitClone(authedUrl)}
                      </code>
                      <CopyButton
                        value={gitClone(authedUrl)}
                        label={t('clone.copyCommandWithToken')}
                        className="-my-1 shrink-0"
                      />
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-muted-foreground">
                    <span>
                      {t('clone.username')}{' '}
                      <span className="font-mono text-foreground">{gitToken.username}</span>
                    </span>
                    <span className="inline-flex items-center gap-1">
                      {t('clone.token')}{' '}
                      <span className="font-mono text-foreground">
                        {gitToken.token.slice(0, 6)}…
                      </span>
                      <CopyButton value={gitToken.token} label={t('clone.copyToken')} className="-my-1" />
                    </span>
                  </div>
                  <p className="text-amber-600 dark:text-amber-500">{t('clone.saveToken')}</p>
                  {gitToken.expires_at && (
                    <p className="text-muted-foreground">
                      {t('clone.tokenEnds', {
                        date: format.dateTime(new Date(gitToken.expires_at), { dateStyle: 'long' }),
                      })}
                    </p>
                  )}
                  <p className="text-muted-foreground">
                    {t.rich('clone.tokenStored', {
                      code: (chunks) => <code className="font-mono">{chunks}</code>,
                    })}
                  </p>
                </div>
              ))}

              {tokenErr && <p className="text-red-600">{text(tokenErr)}</p>}
            </div>
          </Dialog>
        </div>
      </div>

      {error && (
        <div className="border-b border-red-500/20 bg-red-500/10 px-4 py-2 text-xs text-red-600">
          {text(error)}
        </div>
      )}

      <div className="flex-1 overflow-auto">
        <div className="mx-auto max-w-3xl space-y-4 p-4">
          {/* Breadcrumb */}
          <div className="flex items-center gap-1 text-sm">
            <button
              onClick={() => {
                setPath('');
                setFile(null);
              }}
              className="font-medium text-workspace-accent hover:underline"
            >
              {repo}
            </button>
            {crumbs.map((c, i) => (
              <span key={i} className="flex items-center gap-1">
                <ChevronRight size={13} className="text-muted-foreground" />
                <button
                  onClick={() => {
                    setPath(crumbs.slice(0, i + 1).join('/'));
                    setFile(null);
                  }}
                  dir="ltr"
                  className="hover:underline"
                >
                  {c}
                </button>
              </span>
            ))}
            {file && (
              <span className="flex items-center gap-1">
                <ChevronRight size={13} className="text-muted-foreground" />
                <span dir="ltr" className="font-medium">{file.name}</span>
              </span>
            )}
          </div>

          {loading ? (
            <div className="flex items-center gap-2 text-sm text-muted-foreground">
              <Loader2 size={16} className="animate-spin" />
              {tc('loading')}
            </div>
          ) : file ? (
            <div className="overflow-hidden rounded-lg border border-border/60">
              <div className="border-b border-border/50 bg-muted/30 px-3 py-1.5 text-xs text-muted-foreground">
                <span dir="ltr">{file.name}</span> · {fileSize(format, file.size)}
              </div>
              {file.is_binary || file.text === null ? (
                <p className="p-4 text-xs text-muted-foreground">{t('binary')}</p>
              ) : /\.md$/i.test(file.name) ? (
                <div dir="auto" className="markdown-body p-4 text-sm">
                  <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[linkedImages]} components={{ img: MarkdownImage }}>{file.text}</ReactMarkdown>
                </div>
              ) : (
                <div dir="ltr" className="overflow-auto bg-muted/10 font-mono text-[12px] leading-[1.5]">
                  {file.text.split('\n').map((line, i) => (
                    <div key={i} className="flex hover:bg-workspace-accent-5">
                      <span className="w-12 flex-shrink-0 select-none border-e border-border/40 px-2 text-end text-muted-foreground/50">
                        {i + 1}
                      </span>
                      <code className="whitespace-pre px-3">{line || ' '}</code>
                    </div>
                  ))}
                </div>
              )}
            </div>
          ) : (
            <>
              <div className="overflow-hidden rounded-lg border border-border/60">
                {latest && (
                  <div className="flex items-center gap-2 border-b border-border/50 bg-muted/30 px-3 py-1.5 text-xs">
                    <span className="font-medium text-foreground">{latest.author}</span>
                    <span dir="auto" className="truncate text-muted-foreground">{latest.message}</span>
                    <Link
                      href={`${codeBase}/r/${repoId}/commits?ref=${encodeURIComponent(ref)}`}
                      className="ms-auto flex flex-shrink-0 items-center gap-1 text-muted-foreground hover:text-workspace-accent"
                    >
                      <History size={12} />
                      <span className="font-mono">{latest.sha.slice(0, 7)}</span>
                      <span>· {timeAgo(latest.date)}</span>
                    </Link>
                  </div>
                )}
                <ul>
                  {entries.length === 0 && !error && (
                  <li className="px-3 py-3 text-xs text-muted-foreground">{t('emptyDirectory')}</li>
                )}
                {entries.map((e) => (
                  <li key={e.path} className="border-b border-border/30 last:border-0">
                    <button
                      onClick={() => {
                        if (e.type === 'dir') {
                          setPath(e.path);
                          setFile(null);
                        } else {
                          void openFile(e);
                        }
                      }}
                      className="flex w-full items-center gap-2 px-3 py-1.5 text-start text-sm hover:bg-workspace-accent-5"
                    >
                      {e.type === 'dir' ? (
                        <Folder size={14} className="text-workspace-accent" />
                      ) : (
                        <FileIcon size={14} className="text-muted-foreground" />
                      )}
                      <span dir="ltr" className="truncate">{e.name}</span>
                    </button>
                  </li>
                ))}
                </ul>
              </div>

              {readme !== null && (
                <div className="overflow-hidden rounded-lg border border-border/60">
                  <div className="border-b border-border/50 bg-muted/30 px-3 py-1.5 text-xs font-medium text-muted-foreground">
                    README.md
                  </div>
                  <div dir="auto" className="markdown-body p-4 text-sm">
                    <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[linkedImages]} components={{ img: MarkdownImage }}>{readme}</ReactMarkdown>
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
