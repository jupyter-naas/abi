'use client';

import { useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { useFormatter, useTranslations } from 'next-intl';
import {
  Check,
  Copy,
  GitBranch,
  GitPullRequest,
  KeyRound,
  Loader2,
  Lock,
  Plus,
  RefreshCw,
  Trash2,
  UploadCloud,
} from 'lucide-react';
import { StartSessionLink } from '@/components/agent-session/start-session-link';
import { useConfirm } from '@/components/ui/dialogs';
import { authFetch } from '@/stores/auth';
import { readCodeRepos } from '@/lib/code-repos';
import { useEnsureSelectedRepo } from '@/stores/code';
import { ltrText } from '@/i18n/bidi';
import { useText, type Text } from '@/i18n/message';
import { failureText, readJson } from '../pulls/_components/prkit';

interface Branch {
  name: string;
  protected: boolean;
}

interface GitToken {
  username: string;
  token: string;
  /** When it stops working; null when the forge needs no token. */
  expires_at: string | null;
}

export default function BranchesPage() {
  const t = useTranslations('code.branches');
  const tc = useTranslations('common');
  const text = useText();
  const params = useParams();
  const workspaceId = typeof params?.workspaceId === 'string' ? params.workspaceId : '';
  const wsQuery = `workspace_id=${encodeURIComponent(workspaceId)}`;
  const codeBase = `/workspace/${workspaceId}/code`;
  const selectedRepoId = useEnsureSelectedRepo(workspaceId);
  const repoParam = selectedRepoId ? `&repo_id=${encodeURIComponent(selectedRepoId)}` : '';

  const format = useFormatter();
  const [branches, setBranches] = useState<Branch[]>([]);
  const [loading, setLoading] = useState(true);
  const [source, setSource] = useState('main');
  const [newName, setNewName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Text | null>(null);
  const [cloneUrl, setCloneUrl] = useState('');
  const [token, setToken] = useState<GitToken | null>(null);
  const [tokenBusy, setTokenBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const { confirm, dialog: confirmDialog } = useConfirm();

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const data = await readJson<Branch[]>(
        await authFetch(`/api/coding-environments/branches?${wsQuery}${repoParam}`),
      );
      setBranches(data);
      setSource((prev) => (data.some((b) => b.name === prev) ? prev : (data[0]?.name ?? 'main')));
    } catch (e) {
      setError(failureText(e));
    } finally {
      setLoading(false);
    }
  }, [wsQuery, repoParam]);

  const fetchCloneUrl = useCallback(async () => {
    try {
      const res = await readCodeRepos(workspaceId);
      if (!res.ok) return;
      const repos = (await res.json()) as Array<{ repo_id: string; clone_url: string }>;
      setCloneUrl(repos.find((r) => r.repo_id === selectedRepoId)?.clone_url ?? '');
    } catch {
      // ignore
    }
  }, [workspaceId, selectedRepoId]);

  useEffect(() => {
    if (!workspaceId) return;
    setToken(null);
    void refresh();
    void fetchCloneUrl();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workspaceId, selectedRepoId]);

  const generateToken = async () => {
    setTokenBusy(true);
    setError(null);
    try {
      const data = await readJson<GitToken>(
        await authFetch('/api/coding-environments/git-token', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ workspace_id: workspaceId, repo_id: selectedRepoId || null }),
        }),
      );
      setToken(data);
    } catch (e) {
      setError(failureText(e));
    } finally {
      setTokenBusy(false);
    }
  };

  const create = async () => {
    if (!newName.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await readJson<Branch>(
        await authFetch('/api/coding-environments/branches', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            workspace_id: workspaceId,
            name: newName.trim(),
            source_branch: source,
            repo_id: selectedRepoId || null,
          }),
        }),
      );
      setNewName('');
      await refresh();
    } catch (e) {
      setError(failureText(e));
    } finally {
      setBusy(false);
    }
  };

  const remove = async (name: string) => {
    if (!(await confirm({ title: t('deleteTitle', { name }), description: t('deleteDescription') }))) return;
    setBusy(true);
    setError(null);
    try {
      const res = await authFetch(
        `/api/coding-environments/branches?${wsQuery}${repoParam}&name=${encodeURIComponent(name)}`,
        { method: 'DELETE' },
      );
      await readJson(res);
      await refresh();
    } catch (e) {
      setError(failureText(e));
    } finally {
      setBusy(false);
    }
  };

  const repoName = selectedRepoId.split('/')[1] ?? 'repo';
  // Embed the token in the remote URL once generated, so the commands work
  // without a credential prompt.
  const pushUrl =
    token && cloneUrl
      ? `https://${token.username}:${token.token}@${cloneUrl.replace(/^https?:\/\//, '')}`
      : cloneUrl;
  const remoteCommand = `git remote add origin ${pushUrl}`;
  // On local dev the TLS cert is self-signed (Caddy's local CA), so trust it for
  // this host. Skipped for real domains (valid certs).
  const httpsBase = cloneUrl ? `${cloneUrl.split('/').slice(0, 3).join('/')}/` : '';
  const sslLine =
    httpsBase.includes('.localhost') ? `git config http.${httpsBase}.sslVerify false\n` : '';

  const copyRemote = async () => {
    try {
      await navigator.clipboard.writeText(remoteCommand);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      // clipboard may be unavailable; the text is still selectable
    }
  };

  return (
    <div className="flex h-full flex-col">
      {confirmDialog}
      <div className="flex flex-shrink-0 items-center gap-3 border-b border-border/50 px-4 py-2">
        <button
          onClick={() => void refresh()}
          className="ms-auto flex items-center gap-1.5 rounded-md border border-border px-2.5 py-1 text-xs font-medium hover:bg-workspace-accent-10"
        >
          <RefreshCw size={14} />
          {tc('refresh')}
        </button>
      </div>

      {error && (
        <div className="border-b border-red-500/20 bg-red-500/10 px-4 py-2 text-xs text-red-600">
          {text(error)}
        </div>
      )}

      <div className="flex-1 overflow-auto p-6">
        <div className="mx-auto max-w-2xl space-y-6">
          {!loading && branches.length === 0 ? (
            <section className="space-y-4 rounded-lg border border-border/60 p-5">
              <div className="flex items-center gap-2">
                <UploadCloud size={16} className="text-workspace-accent" />
                <h2 className="text-sm font-medium">{t('setup.title')}</h2>
              </div>
              <p className="text-xs text-muted-foreground">{t('setup.description')}</p>

              {!token ? (
                <div className="space-y-2">
                  <button
                    onClick={generateToken}
                    disabled={tokenBusy}
                    className="flex items-center gap-1.5 rounded-md bg-workspace-accent px-3 py-1.5 text-xs font-medium text-white hover:opacity-90 disabled:opacity-50"
                  >
                    {tokenBusy ? (
                      <Loader2 size={14} className="animate-spin" />
                    ) : (
                      <KeyRound size={14} />
                    )}
                    {t('setup.generateToken')}
                  </button>
                  <p className="text-[11px] text-muted-foreground">{t('setup.generateHint')}</p>
                </div>
              ) : (
                <>
                  <div className="space-y-2 rounded-md border border-amber-500/30 bg-amber-500/10 p-3 text-xs">
                    <p className="font-medium text-amber-700">{t('setup.generated')}</p>
                    <p className="break-all">
                      {t.rich('setup.credentials', {
                        username: token.username,
                        token: token.token,
                        code: (chunks) => <code className="font-mono">{chunks}</code>,
                      })}
                    </p>
                    {token.expires_at && (
                      <p className="text-muted-foreground">
                        {t('setup.tokenEnds', {
                          date: format.dateTime(new Date(token.expires_at), { dateStyle: 'long' }),
                        })}
                      </p>
                    )}
                    <div>
                      <div className="mb-1 flex items-center justify-between">
                        <span className="font-medium text-muted-foreground">{t('setup.remote')}</span>
                        <button
                          onClick={copyRemote}
                          className="flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] hover:bg-workspace-accent-10"
                        >
                          {copied ? <Check size={12} /> : <Copy size={12} />}
                          {copied ? tc('copied') : tc('copy')}
                        </button>
                      </div>
                      <code className="block break-all rounded bg-background/60 px-2 py-1 font-mono">
                        {remoteCommand}
                      </code>
                    </div>
                  </div>

                  <div className="space-y-1">
                    <span className="block text-xs font-medium text-muted-foreground">{t('setup.pushExisting')}</span>
                    <pre className="overflow-auto rounded-md border border-border bg-muted/30 p-3 text-[11px] leading-relaxed">
                      {`git remote add origin ${pushUrl}\n${sslLine}git branch -M main\ngit push -u origin main`}
                    </pre>
                  </div>

                  <div className="space-y-1">
                    <span className="block text-xs font-medium text-muted-foreground">{t('setup.createNew')}</span>
                    <pre className="overflow-auto rounded-md border border-border bg-muted/30 p-3 text-[11px] leading-relaxed">
                      {`echo "# ${repoName}" >> README.md\ngit init\ngit add README.md\ngit commit -m "first commit"\ngit branch -M main\ngit remote add origin ${pushUrl}\n${sslLine}git push -u origin main`}
                    </pre>
                  </div>

                  <p className="text-[11px] text-muted-foreground">
                    {t.rich('setup.noCommits', {
                      code: (chunks) => <code className="font-mono">{chunks}</code>,
                    })}
                    {sslLine ? ` ${t('setup.selfSigned')}` : ''}
                  </p>
                </>
              )}
            </section>
          ) : (
            <>
              <section className="space-y-3 rounded-lg border border-border/60 p-4">
                <h2 className="text-sm font-medium">{t('newBranch')}</h2>
            <div className="flex flex-wrap items-end gap-2">
              <label className="space-y-1">
                <span className="block text-xs font-medium text-muted-foreground">{t('from')}</span>
                <select
                  value={source}
                  onChange={(e) => setSource(e.target.value)}
                  className="rounded-md border border-border bg-transparent px-2.5 py-1.5 text-sm outline-none focus:border-workspace-accent"
                >
                  {branches.map((b) => (
                    <option key={b.name} value={b.name}>
                      {ltrText(b.name)}
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex-1 space-y-1">
                <span className="block text-xs font-medium text-muted-foreground">{tc('name')}</span>
                <input
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  placeholder="feature/my-change"
                  className="w-full rounded-md border border-border bg-transparent px-2.5 py-1.5 text-sm outline-none focus:border-workspace-accent"
                />
              </label>
              <button
                onClick={create}
                disabled={busy || !newName.trim()}
                className="flex items-center gap-1.5 rounded-md bg-workspace-accent px-3 py-1.5 text-sm font-medium text-white hover:opacity-90 disabled:opacity-50"
              >
                {busy ? <Loader2 size={14} className="animate-spin" /> : <Plus size={14} />}
                {tc('create')}
              </button>
            </div>
          </section>

          <section className="space-y-2">
            <h2 className="text-sm font-medium">{t('all')}</h2>
            {loading ? (
              <div className="flex items-center gap-2 text-sm text-muted-foreground">
                <Loader2 size={16} className="animate-spin" />
                {tc('loading')}
              </div>
            ) : branches.length === 0 ? (
              <p className="text-xs text-muted-foreground">{t('empty')}</p>
            ) : (
              <ul className="space-y-2">
                {branches.map((b) => {
                  const deletable = !b.protected && b.name !== 'main';
                  return (
                    <li
                      key={b.name}
                      className="flex flex-wrap items-center gap-3 rounded-lg border border-border/60 p-3"
                    >
                      <GitBranch size={16} className="flex-shrink-0 text-muted-foreground" />
                      <span dir="ltr" className="min-w-0 flex-1 truncate text-sm font-medium own-direction">{b.name}</span>
                      {b.protected && (
                        <span className="flex items-center gap-1 rounded-full bg-amber-500/15 px-2 py-0.5 text-[11px] font-medium text-amber-600">
                          <Lock size={11} />
                          {t('protected')}
                        </span>
                      )}
                      <StartSessionLink
                        workspaceId={workspaceId}
                        repoId={selectedRepoId}
                        branch={b.name}
                        className="flex items-center gap-1.5 border border-border px-2.5 py-1.5 text-xs font-medium hover:bg-workspace-accent-10"
                      />
                      <Link
                        href={`${codeBase}/pulls?new=1&source=${encodeURIComponent(b.name)}`}
                        className="flex items-center gap-1.5 rounded-md border border-border px-2.5 py-1.5 text-xs font-medium hover:bg-workspace-accent-10"
                      >
                        <GitPullRequest size={13} />
                        {t('newPullRequest')}
                      </Link>
                      <button
                        onClick={() => remove(b.name)}
                        disabled={busy || !deletable}
                        title={deletable ? t('delete', { name: b.name }) : t('notDeletable')}
                        className="flex items-center rounded-md border border-border px-2 py-1.5 text-xs font-medium text-red-600 hover:bg-red-500/10 disabled:opacity-30"
                        aria-label={t('delete', { name: b.name })}
                      >
                        <Trash2 size={14} />
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
