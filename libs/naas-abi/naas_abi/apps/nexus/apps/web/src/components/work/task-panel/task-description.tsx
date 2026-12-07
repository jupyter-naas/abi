'use client';

/**
 * The task's description (Markdown; `e` edits it) and its summary. A save sends the edit count
 * the edit started from; a stale save shows the saved text, and keep mine or take theirs.
 */
import { Check, Pencil } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/input';
import { Spinner } from '@/components/ui/spinner';
import { may } from '@/lib/work/types';
import { Markdown } from './markdown';
import { StaleEditNotice } from './stale-edit-notice';
import type { PanelState } from './panel-state';
import type { TextEdit } from './use-text-edit';

export function TaskDescription({ panel, edit }: { panel: PanelState; edit: TextEdit }) {
  const { task, detail, definition, allowed } = panel;
  const canEdit = may(allowed, 'UpdateTask');
  return (
    <>
      <section className="work-panel-section" aria-labelledby="work-panel-description">
        <div className="work-panel-section-head">
          <h2 id="work-panel-description" className="work-panel-section-title">
            Description
          </h2>
          {canEdit && !edit.editing && (
            <Button size="sm" variant="ghost" onClick={edit.start} data-testid="work-description-edit" title="Edit (E)">
              <Pencil size={12} aria-hidden="true" />
              Edit
            </Button>
          )}
        </div>
        {edit.editing ? (
          <form
            className="work-panel-editor"
            onSubmit={(event) => {
              event.preventDefault();
              void edit.save();
            }}
          >
            <Textarea
              aria-label="Description (Markdown)"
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
                history={detail.history}
                definition={definition}
                saving={edit.saving}
                onKeepMine={() => void edit.keepMine()}
                onTakeTheirs={edit.takeTheirs}
              />
            )}
            <div className="work-panel-actions">
              <Button type="submit" size="sm" disabled={edit.saving || edit.stale !== null} data-testid="work-description-save">
                {edit.saving ? <Spinner size={12} /> : <Check size={12} aria-hidden="true" />}
                Save
              </Button>
              <Button size="sm" variant="ghost" onClick={edit.cancel}>
                Cancel
              </Button>
              <span className="work-panel-hint">Markdown. Ctrl+Enter saves.</span>
            </div>
          </form>
        ) : task.description ? (
          <Markdown text={task.description} />
        ) : (
          <p className="work-panel-none">No description.</p>
        )}
      </section>
      {task.summary && (
        <section className="work-panel-section" aria-labelledby="work-panel-summary">
          <h2 id="work-panel-summary" className="work-panel-section-title">
            Summary
          </h2>
          <Markdown text={task.summary} />
        </section>
      )}
    </>
  );
}
