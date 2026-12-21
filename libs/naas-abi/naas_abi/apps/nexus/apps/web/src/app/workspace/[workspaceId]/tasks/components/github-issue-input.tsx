'use client';

import { useTranslations } from 'next-intl';
import { ExternalLink } from 'lucide-react';
import { githubIssueRef } from '@/lib/tasks';

/** The shape of a GitHub issue link, shown as the field's example (a URL, the same in every language). */
const GITHUB_ISSUE_EXAMPLE = 'https://github.com/owner/repo/issues/42';

/** True for an empty value (no issue) or a GitHub issue URL the API accepts. */
export const isGithubIssueUrl = (value: string | null | undefined) =>
  !value?.trim() || githubIssueRef(value) !== null;

/** A GitHub issue URL field: says when the link is not an issue, opens it when it is. */
export function GithubIssueInput({
  id,
  value,
  onChange,
  onCommit,
}: {
  id: string;
  value: string;
  onChange: (value: string) => void;
  /** Leaving the field (or Enter): save there, once the value is valid. */
  onCommit?: () => void;
}) {
  const t = useTranslations('tasks.githubIssue');
  const valid = isGithubIssueUrl(value);
  const ref = githubIssueRef(value);
  return (
    <div className="tasks-github-field">
      <div className="tasks-github-field-row">
        <input
          id={id}
          type="url"
          inputMode="url"
          className="tasks-drawer-input"
          value={value}
          maxLength={500}
          placeholder={GITHUB_ISSUE_EXAMPLE}
          aria-invalid={!valid}
          aria-describedby={valid ? undefined : `${id}-error`}
          onChange={(e) => onChange(e.target.value)}
          onBlur={() => valid && onCommit?.()}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              (e.currentTarget as HTMLInputElement).blur();
            }
          }}
        />
        {ref && (
          <a
            href={value.trim()}
            target="_blank"
            rel="noreferrer"
            className="tasks-icon-button tasks-github-open"
            title={t('open', { ref })}
            aria-label={t('open', { ref })}
          >
            <ExternalLink size={13} />
          </a>
        )}
      </div>
      {!valid && (
        <p id={`${id}-error`} className="tasks-github-error">
          {t('invalid', { example: GITHUB_ISSUE_EXAMPLE })}
        </p>
      )}
    </div>
  );
}
