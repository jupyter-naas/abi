'use client';

import { useEffect, useState } from 'react';
import { GitPullRequest } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Notice } from '@/components/ui/notice';
import { toast } from '@/components/ui/toast';
import {
  NOT_LINKED,
  githubLinkPath,
  linkRequest,
  linkSavable,
  readGitHubLink,
  refusal,
  type GitHubLink,
} from '@/lib/github-link';
import { authFetch } from '@/stores/auth';

/**
 * Settings › General, for the workspace's owners and admins (#2210): the GitHub repository and
 * folder its module is published to by pull request, and the token, kept as a workspace secret
 * and never shown again. Publish itself is on the workspace's Code repository.
 */
export function GitHubLinkSettings({ workspaceId }: { workspaceId: string }) {
  const t = useTranslations('settings.workspace.general.github');
  const tc = useTranslations('common');
  // undefined: loading; null: the code section is not open to the caller here (no card).
  const [link, setLink] = useState<GitHubLink | null | undefined>(undefined);
  const [repo, setRepo] = useState('');
  const [folder, setFolder] = useState('');
  const [token, setToken] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    let cancelled = false;
    void readGitHubLink(workspaceId).then((next) => {
      if (cancelled) return;
      setLink(next);
      setRepo(next?.repo ?? '');
      setFolder(next?.folder ?? '');
    });
    return () => {
      cancelled = true;
    };
  }, [workspaceId]);

  const draft = { repo, folder, token };
  const dirty =
    !!link && (repo.trim() !== (link.repo ?? '') || folder.trim() !== (link.folder ?? '') || token.trim() !== '');

  const save = async () => {
    setBusy(true);
    setError('');
    try {
      const res = await authFetch(githubLinkPath(workspaceId), {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(linkRequest(draft)),
      });
      if (!res.ok) {
        setError((await refusal(res)) ?? t('saveFailed'));
        return;
      }
      const next = (await res.json()) as GitHubLink;
      setLink(next);
      setRepo(next.repo ?? '');
      setFolder(next.folder ?? '');
      setToken('');
      toast.success(t('saved'));
    } finally {
      setBusy(false);
    }
  };

  const unlink = async () => {
    setBusy(true);
    setError('');
    try {
      const res = await authFetch(githubLinkPath(workspaceId), { method: 'DELETE' });
      if (!res.ok) {
        setError((await refusal(res)) ?? t('unlinkFailed'));
        return;
      }
      setLink(NOT_LINKED);
      setRepo('');
      setFolder('');
      setToken('');
      toast.success(t('unlinked'));
    } finally {
      setBusy(false);
    }
  };

  if (link === null) return null;

  return (
    <Card
      title={
        <span className="flex items-center gap-2">
          <GitPullRequest size={16} className="text-muted-foreground" />
          {t('title')}
        </span>
      }
      description={t('description')}
      actions={
        link ? (
          <>
            {link.linked && (
              <Button variant="destructive-ghost" size="sm" onClick={() => void unlink()} disabled={busy}>
                {t('unlink')}
              </Button>
            )}
            <Button size="sm" onClick={() => void save()} disabled={busy || !dirty || !linkSavable(draft, link)}>
              {tc('save')}
            </Button>
          </>
        ) : undefined
      }
    >
      {error && <Notice tone="error">{error}</Notice>}
      <div className="account-profile-form-grid">
        <div className="account-profile-field">
          <label className="account-profile-field-label" htmlFor="github-repo">
            {t('repo')}
          </label>
          <input
            id="github-repo"
            type="text"
            value={repo}
            onChange={(event) => setRepo(event.target.value)}
            placeholder={t('repoPlaceholder')}
            maxLength={300}
            disabled={!link || busy}
            className="account-profile-field-input"
          />
        </div>
        <div className="account-profile-field">
          <label className="account-profile-field-label" htmlFor="github-folder">
            {t('folder')}
          </label>
          <input
            id="github-folder"
            type="text"
            value={folder}
            onChange={(event) => setFolder(event.target.value)}
            placeholder={t('folderPlaceholder')}
            maxLength={500}
            disabled={!link || busy}
            className="account-profile-field-input"
          />
          <p className="account-profile-field-hint">{t('folderHint')}</p>
        </div>
      </div>
      <div className="account-profile-field">
        <label className="account-profile-field-label" htmlFor="github-token">
          {t('token')}
        </label>
        <input
          id="github-token"
          type="password"
          autoComplete="off"
          value={token}
          onChange={(event) => setToken(event.target.value)}
          placeholder={link?.token_set ? t('tokenSaved') : t('tokenPlaceholder')}
          maxLength={500}
          disabled={!link || busy}
          className="account-profile-field-input"
        />
        <p className="account-profile-field-hint">{t('tokenHint')}</p>
      </div>
    </Card>
  );
}
