'use client';

/** A thread on one subject, with an agent of its own: its title and the first message. */
import { useState } from 'react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Input, Textarea } from '@/components/ui/input';
import { errorMessage } from '@/lib/work/api';
import { MAX_MESSAGE, MAX_THREAD_TITLE } from '@/lib/work/coordinators';

export function NewThreadDialog({ onClose, onOpen }: { onClose: () => void; onOpen: (title: string, text: string) => Promise<void> }) {
  const tr = useTranslations('work.coordinators.chat');
  const tCommon = useTranslations('common');
  const [title, setTitle] = useState('');
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const ready = title.trim().length > 0 && text.trim().length > 0 && !busy;
  const submit = async () => {
    if (!ready) return;
    setBusy(true);
    setError(null);
    try {
      await onOpen(title.trim(), text.trim());
    } catch (err) {
      setError(errorMessage(err));
      setBusy(false);
    }
  };
  return (
    <Dialog
      title={tr('newThread')}
      description={tr('newThreadDetail')}
      onClose={onClose}
      onSubmit={() => void submit()}
      dismissible={!busy}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>
            {tCommon('cancel')}
          </Button>
          <Button onClick={() => void submit()} disabled={!ready} data-testid="thread-open">
            {tr('openThread')}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <Field label={tr('subject')} htmlFor="thread-title">
          <Input
            id="thread-title"
            value={title}
            maxLength={MAX_THREAD_TITLE}
            onChange={(e) => setTitle(e.target.value)}
            data-testid="thread-title"
          />
        </Field>
        <Field label={tr('firstMessage')} htmlFor="thread-text">
          <Textarea
            id="thread-text"
            rows={4}
            value={text}
            maxLength={MAX_MESSAGE}
            onChange={(e) => setText(e.target.value)}
            data-testid="thread-text"
          />
        </Field>
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
      </div>
    </Dialog>
  );
}
