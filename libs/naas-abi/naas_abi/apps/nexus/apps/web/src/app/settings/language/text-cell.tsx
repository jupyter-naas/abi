'use client';

import { memo, useId } from 'react';
import { useFormatter, useTranslations } from 'next-intl';
import type { MessageProblem } from '@/i18n/compare';

/** Why a text cannot be saved, in words. */
function useProblemText(): (problem: MessageProblem) => string {
  const t = useTranslations('settings.platform.language.problems');
  const format = useFormatter();
  return (problem) => {
    switch (problem.code) {
      case 'syntax':
        return t('syntax');
      case 'tag-missing':
      case 'tag-extra':
        return t(problem.code, { name: `<${problem.name}>` });
      case 'options':
        return t('options', { name: `{${problem.name}}`, forms: format.list(problem.expected ?? []) });
      default:
        return t(problem.code, { name: `{${problem.name}}` });
    }
  };
}

/**
 * A text of the table, edited in place: a field without a frame, as tall as its text. Empty, it
 * shows the text Nexus uses instead (the original, or the English). Enter leaves the field
 * (Shift+Enter breaks the line), Escape gives the edit up.
 */
export const TextCell = memo(function TextCell({
  id,
  language,
  label,
  value,
  fallback,
  changed,
  problems,
  disabled,
  onEdit,
  onLeave,
  onUndo,
}: {
  id: string;
  language: string;
  label: string;
  value: string;
  fallback: string;
  /** Edited and not saved. */
  changed: boolean;
  problems: readonly MessageProblem[];
  disabled: boolean;
  onEdit: (id: string, value: string) => void;
  onLeave: (id: string) => void;
  onUndo: (id: string) => void;
}) {
  const problemText = useProblemText();
  const reasonId = useId();
  return (
    <td className="platform-language-cell" data-changed={changed || undefined}>
      <textarea
        data-text={id}
        className="platform-language-input"
        lang={language}
        dir="auto"
        // For a browser that does not size a field to its text (`field-sizing`).
        rows={Math.min(8, Math.ceil((value || fallback).length / 36) || 1)}
        value={value}
        placeholder={fallback}
        disabled={disabled}
        aria-label={label}
        aria-invalid={problems.length > 0 || undefined}
        aria-describedby={problems.length > 0 ? reasonId : undefined}
        onChange={(event) => onEdit(id, event.target.value)}
        onBlur={() => onLeave(id)}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
            event.preventDefault();
            event.currentTarget.blur();
          } else if (event.key === 'Escape') {
            // Handled here: Escape on the page leaves Settings.
            event.preventDefault();
            event.stopPropagation();
            onUndo(id);
          }
        }}
      />
      {problems.length > 0 ? (
        <p id={reasonId} role="alert" className="platform-language-problem">
          {problems.map(problemText).join(' ')}
        </p>
      ) : null}
    </td>
  );
});
