'use client';

/**
 * The task's description (Markdown; `e` edits it) and its summary. A save sends the edit count
 * the edit started from; a stale save shows the saved text, and keep mine or take theirs.
 */
import { Check, Pencil } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/input';
import { Spinner } from '@/components/ui/spinner';
import { may } from '@/lib/work/types';
import { Markdown } from './markdown';
import { StaleEditNotice } from './stale-edit-notice';
import type { PanelState } from './panel-state';
import { Section } from './section';
import type { TextEdit } from './use-text-edit';

export function TaskDescription({ panel, edit }: { panel: PanelState; edit: TextEdit }) {
  const tCommon = useTranslations('common');
  const t = useTranslations('work.description');
  const { task, definition } = panel;
  return (
    <>
      <section className="work-panel-section" aria-label={tCommon('description')}>
        {edit.editing ? (
          <form
            className="work-panel-editor"
            onSubmit={(event) => {
              event.preventDefault();
              void edit.save();
            }}
          >
            <Textarea
              aria-label={t('field')}
              autoFocus
              rows={10}
              value={edit.draft}
              onChange={(event) => edit.setDraft(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
                  event.preventDefault();
                  void edit.save();
                } else if (event.key === 'Escape' && edit.draft === task.description) {
                  // Nothing typed: Esc leaves. With a draft, Cancel does (no draft lost by a key).
                  event.stopPropagation();
                  edit.cancel();
                }
              }}
              data-testid="work-description-draft"
            />
            {edit.stale && (
              <StaleEditNotice
                field="description"
                stale={edit.stale}
                definition={definition}
                saving={edit.saving}
                onKeepMine={() => void edit.keepMine()}
                onTakeTheirs={edit.takeTheirs}
              />
            )}
            <div className="work-panel-actions">
              <Button type="submit" size="sm" disabled={edit.saving || edit.stale !== null} data-testid="work-description-save">
                {edit.saving ? <Spinner size={12} /> : <Check size={12} aria-hidden="true" />}
                {tCommon('save')}
              </Button>
              <Button size="sm" variant="ghost" onClick={edit.cancel}>
                {tCommon('cancel')}
              </Button>
              <span className="work-panel-hint">{t('hint')}</span>
            </div>
          </form>
        ) : task.description ? (
          <Markdown text={task.description} />
        ) : (
          <p className="work-panel-none">{t('none')}</p>
        )}
      </section>
      {task.summary && (
        <Section title={t('summary')}>
          <Markdown text={task.summary} />
        </Section>
      )}
    </>
  );
}

/** Edit the description, at the end of the line of tabs. */
export function EditDescription({ panel, edit }: { panel: PanelState; edit: TextEdit }) {
  const t = useTranslations('work.description');
  const tCommon = useTranslations('common');
  if (!may(panel.allowed, 'UpdateTask') || edit.editing) return null;
  return (
    <Button size="icon" variant="ghost" onClick={edit.start} aria-label={tCommon('edit')} title={t('editKey')} data-testid="work-description-edit">
      <Pencil size={14} aria-hidden="true" />
    </Button>
  );
}
