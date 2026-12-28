'use client';

/** The task's notes, newest last, with who wrote each and when; a person who may add one writes it in Markdown. */
import { useState } from 'react';
import { Send } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { dateTime, formatter } from '@/i18n/format';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/input';
import { Spinner } from '@/components/ui/spinner';
import { timeAgo } from '@/lib/notifications/inbox-model';
import { authorLabel, notesInOrder } from '@/lib/work/task-panel';
import { may } from '@/lib/work/types';
import { Markdown } from './markdown';
import type { PanelState } from './panel-state';
import { CommentList } from './task-changes';

export function TaskNotes({ panel }: { panel: PanelState }) {
  const t = useTranslations('work.notes');
  const { api, task, detail, definition, allowed } = panel;
  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  const notes = notesInOrder(detail.notes);
  const canAdd = may(allowed, 'AddNote');

  const send = async () => {
    const body = draft.trim();
    if (!body || sending) return;
    setSending(true);
    try {
      await api.addNote(task.id, body);
      setDraft('');
      panel.done();
    } catch (error) {
      panel.report(error, t('notAdded'));
    } finally {
      setSending(false);
    }
  };

  return (
    <section className="work-panel-section" aria-labelledby="work-panel-notes">
      <h2 id="work-panel-notes" className="work-panel-section-title">
        {t('title')}{' '} {notes.length > 0 && <span className="work-panel-count">{notes.length}</span>}
      </h2>
      {notes.length === 0 ? (
        <p className="work-panel-none">{t('none')}</p>
      ) : (
        <ol className="work-panel-notes" aria-label={t('title')}>
          {notes.map((note) => (
            <li key={note.id} className="work-panel-note" data-testid="work-note">
              <p className="work-panel-note-meta">
                <span className="work-panel-note-author">{authorLabel(note, definition)}</span>
                <time dateTime={note.created_at} title={dateTime(formatter(), note.created_at)}>
                  {timeAgo(note.created_at)}
                </time>
              </p>
              {note.body && <Markdown text={note.body} />}
              {note.comments && note.comments.length > 0 && <CommentList comments={note.comments} />}
            </li>
          ))}
        </ol>
      )}
      {canAdd && (
        <form
          className="work-panel-note-form"
          onSubmit={(event) => {
            event.preventDefault();
            void send();
          }}
        >
          <Textarea
            aria-label={t('new')}
            placeholder={t('placeholder')}
            rows={3}
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
                event.preventDefault();
                void send();
              }
            }}
            data-testid="work-note-draft"
          />
          <Button type="submit" size="sm" disabled={sending || !draft.trim()} data-testid="work-note-add">
            {sending ? <Spinner size={12} /> : <Send size={12} aria-hidden="true" />}
            {t('add')}
          </Button>
        </form>
      )}
    </section>
  );
}
