'use client';

/** The task's notes, newest first, with who wrote each and when; and the field where a person who may add one writes it, in Markdown. */
import { useState } from 'react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/input';
import { Spinner } from '@/components/ui/spinner';
import { Since } from '@/components/work/since';
import { authorLabel, notesInOrder } from '@/lib/work/task-panel';
import type { Note } from '@/lib/work/types';
import { Markdown } from './markdown';
import type { PanelState } from './panel-state';
import { CommentList } from './task-changes';

/** Two letters for who wrote it: "Ada Lovelace" gives AL, "Build" gives BU. */
export function initials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  const letters = words.length > 1 ? [...words[0]][0] + [...words[words.length - 1]][0] : [...(words[0] ?? '?')].slice(0, 2).join('');
  return letters.toLocaleUpperCase();
}

export function TaskNotes({ panel }: { panel: PanelState }) {
  const t = useTranslations('work.notes');
  const { detail, definition } = panel;
  const notes = notesInOrder(detail.notes).reverse();
  if (notes.length === 0) return <p className="work-panel-none">{t('none')}</p>;
  return (
    <ol className="work-panel-notes" aria-label={t('title')}>
      {notes.map((note) => (
        <OneNote key={note.id} note={note} author={authorLabel(note, definition)} />
      ))}
    </ol>
  );
}

function OneNote({ note, author }: { note: Note; author: string }) {
  return (
    <li className="work-panel-note" data-testid="work-note">
      <span className="work-panel-avatar" aria-hidden="true">
        {initials(author)}
      </span>
      <div className="work-panel-note-body">
        <p className="work-panel-note-meta">
          <span className="work-panel-note-author">{author}</span>
          <Since at={note.created_at} />
        </p>
        {note.body && <Markdown text={note.body} />}
        {note.comments && note.comments.length > 0 && <CommentList comments={note.comments} />}
      </div>
    </li>
  );
}

/** "Write a note": one line until it is used. `onAdded`: the note is on the task. */
export function NoteField({ panel, onAdded }: { panel: PanelState; onAdded: () => void }) {
  const t = useTranslations('work.notes');
  const { api, task } = panel;
  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  const send = async () => {
    const body = draft.trim();
    if (!body || sending) return;
    setSending(true);
    try {
      await api.addNote(task.id, body);
      setDraft('');
      panel.done();
      onAdded();
    } catch (error) {
      panel.report(error, t('notAdded'));
    } finally {
      setSending(false);
    }
  };
  return (
    <form
      className="work-panel-note-field"
      data-draft={draft ? '' : undefined}
      onSubmit={(event) => {
        event.preventDefault();
        void send();
      }}
    >
      <Textarea
        aria-label={t('new')}
        placeholder={t('write')}
        title={t('placeholder')}
        rows={1}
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
      <Button type="submit" variant="secondary" className="work-panel-note-add" disabled={sending || !draft.trim()} data-testid="work-note-add">
        {sending && <Spinner size={12} />}
        {t('add')}
      </Button>
    </form>
  );
}
