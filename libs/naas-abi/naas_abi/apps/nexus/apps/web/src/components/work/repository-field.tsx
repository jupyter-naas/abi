'use client';

/**
 * The choice of a project's repository, in its settings and in "New project": those that the person
 * may read, the workspace's own first. A repository that is chosen and not in the list keeps its
 * place. A forge that does not answer, or a list that cannot be read, is said, and closes nothing.
 */
import { useId } from 'react';
import { useTranslations } from 'next-intl';
import { Field } from '@/components/ui/field';
import { Select } from '@/components/ui/input';
import { LoadError } from '@/components/ui/notice';
import { forgeSilent, repositoryOf, repositoryPath, sameRepository, type Read } from '@/lib/work/project-page';
import type { RepositoryList, RepositoryOption } from '@/lib/work/types';

/** A repository in words: its path, and its forge when it is not the platform's. */
export function useRepositoryLabel(): (option: RepositoryOption) => string {
  const t = useTranslations('work.projects');
  return (option) =>
    option.forge_label ? t('repositoryOnForge', { repository: repositoryPath(option.id), forge: option.forge_label }) : repositoryPath(option.id);
}

export function RepositoryField({
  value,
  repositories,
  none,
  hint,
  error,
  disabled,
  onChange,
  onAgain,
}: {
  /** As the project stores it; '' for none. */
  value: string;
  repositories: Read<RepositoryList>;
  /** The words of "none". */
  none: string;
  hint?: string;
  error: string | null;
  disabled?: boolean;
  onChange: (repository: string) => void;
  onAgain: () => void;
}) {
  const t = useTranslations('work.projects');
  const id = useId();
  const labelOf = useRepositoryLabel();
  const listed = repositoryOf(repositories, value);
  const list = repositories.state === 'read' ? repositories.value : null;
  const option = (item: RepositoryOption) => (
    <option key={item.id} value={item.id} disabled={item.empty && !sameRepository(item.id, value)}>
      {item.empty ? t('emptyRepository', { repository: labelOf(item) }) : labelOf(item)}
    </option>
  );
  const own = list?.items.filter((item) => item.in_workspace) ?? [];
  const others = list?.items.filter((item) => !item.in_workspace) ?? [];
  return (
    <>
      <Field
        label={t('repository')}
        htmlFor={id}
        error={error}
        hint={
          list && !list.available
            ? t('ready.noForge')
            : list && list.unanswered.length > 0
              ? t('unanswered', { forges: list.unanswered.map((f) => f.label || t('defaultForge')).join(', ') })
              : hint
        }
      >
        <Select
          id={id}
          value={listed?.id ?? value}
          disabled={disabled}
          onChange={(event) => onChange(event.target.value)}
          aria-invalid={error ? true : undefined}
          data-testid="work-project-repository"
        >
          <option value="">{none}</option>
          {value !== '' && !listed && (
            <option value={value}>{list && !forgeSilent(list, value) ? t('notListed', { repository: value }) : value}</option>
          )}
          {own.length > 0 && <optgroup label={t('ofWorkspace')}>{own.map(option)}</optgroup>}
          {others.length > 0 && <optgroup label={t('ofOthers')}>{others.map(option)}</optgroup>}
        </Select>
      </Field>
      {(repositories.state === 'failed' || repositories.state === 'gone') && (
        <LoadError onRetry={onAgain}>{t('repositoriesNotRead')}</LoadError>
      )}
    </>
  );
}
