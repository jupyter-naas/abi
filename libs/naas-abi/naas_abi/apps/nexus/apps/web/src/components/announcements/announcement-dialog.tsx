'use client';

import { useState } from 'react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Input, Textarea } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { Tabs } from '@/components/ui/tabs';
import { failureText, msg, useText, type Text } from '@/i18n/message';
import {
  ANNOUNCEMENT_TYPES,
  MAX_MESSAGE,
  MAX_TITLE,
  moveAnnouncement,
  saveAnnouncement,
  type Announcement,
  type AnnouncementPlace,
} from '@/lib/announcements';
import { ANNOUNCEMENT_ICONS, AnnouncementBar } from './announcement-bar';
import AnnouncementMessage from './announcement-message';
import { dateProblem, defaultEnd, fromField, toField, type AnnouncementForm } from './announcement-dates';

/** The error is under the last field: on a low window the form scrolls to it. */
const reveal = (node: HTMLDivElement | null) => node?.scrollIntoView?.({ block: 'nearest' });

/** Write an announcement, or edit one, under the banner it makes. */
export function AnnouncementDialog({
  place,
  announcement,
  onClose,
  onSaved,
}: {
  place: AnnouncementPlace;
  /** The one to edit; none: a new one. */
  announcement?: Announcement;
  onClose: () => void;
  onSaved: () => void;
}) {
  const t = useTranslations('settings.announcements');
  const tc = useTranslations('common');
  const types = useTranslations('shell.announcements.types');
  const text = useText();
  // A published one is only saved: its people see the change at once.
  const published = announcement !== undefined && !['draft', 'withdrawn'].includes(announcement.state);
  const [form, setForm] = useState<AnnouncementForm>(() => ({
    type: announcement?.type ?? 'info',
    title: announcement?.title ?? '',
    message: announcement?.message ?? '',
    // Published without a start of its own, it started then: the date the list shows.
    starts: toField(announcement?.starts_at ?? (published ? announcement.published_at : null)),
    ends: announcement ? toField(announcement.ends_at) : defaultEnd(),
  }));
  // Once written, a second try (its publication failed) edits it.
  const [id, setId] = useState(announcement?.id ?? null);
  const [error, setError] = useState<Text | null>(null);
  const [saving, setSaving] = useState(false);

  const set = (change: Partial<AnnouncementForm>) => {
    setForm((now) => ({ ...now, ...change }));
    setError(null);
  };
  const complete = form.title.trim() !== '' && form.ends !== '';

  const save = async (publish: boolean) => {
    if (!complete || saving) return;
    const problem = dateProblem(form, publish);
    const ends_at = fromField(form.ends);
    if (problem || !ends_at) {
      setError(msg(`settings.announcements.dialog.${problem ?? 'endMissing'}`));
      return;
    }
    setSaving(true);
    setError(null);
    const { type, title, message } = form;
    try {
      const saved = await saveAnnouncement(place, id, { type, title, message, starts_at: fromField(form.starts), ends_at });
      setId(saved.id);
      if (publish) await moveAnnouncement(place, saved.id, 'publish');
      onSaved();
    } catch (reason) {
      setError(failureText(reason, msg('settings.announcements.saveFailed')));
      setSaving(false);
    }
  };

  return (
    <Dialog
      title={announcement ? t('dialog.editTitle') : t('new')}
      size="lg"
      onClose={onClose}
      dismissible={!saving}
      data-dialog="announcement"
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={saving}>
            {tc('cancel')}
          </Button>
          {published ? null : (
            <Button variant="secondary" disabled={!complete || saving} onClick={() => void save(false)} data-action="save">
              {announcement?.state === 'withdrawn' ? tc('save') : t('dialog.saveDraft')}
            </Button>
          )}
          <Button type="submit" form="announcement" disabled={!complete || saving} data-action={published ? 'save' : 'publish'}>
            {published ? tc('save') : t('publish')}
          </Button>
        </>
      }
    >
      <form
        id="announcement"
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          void save(!published);
        }}
      >
        <section aria-label={tc('preview')} data-announcement-preview="" className="border border-border">
          <AnnouncementBar
            type={form.type}
            title={form.title.trim() || <span className="opacity-70">{t('dialog.titlePlaceholder')}</span>}
          />
          {form.message.trim() ? (
            <div className="px-3 py-2 text-sm">
              <AnnouncementMessage>{form.message}</AnnouncementMessage>
            </div>
          ) : null}
        </section>
        <div className="space-y-1.5">
          <Tabs
            variant="segmented"
            fill
            label={tc('type')}
            value={form.type}
            onChange={(type) => set({ type })}
            items={ANNOUNCEMENT_TYPES.map((type) => {
              const Icon = ANNOUNCEMENT_ICONS[type];
              return { id: type, label: types(type), icon: <Icon size={14} aria-hidden="true" /> };
            })}
          />
          <p className="text-xs text-muted-foreground">
            {form.type === 'critical' ? t('dialog.staysHint') : t('dialog.closableHint')}
          </p>
        </div>
        <Field label={tc('title')} htmlFor="announcement-title">
          <Input
            id="announcement-title"
            data-autofocus=""
            dir="auto"
            value={form.title}
            maxLength={MAX_TITLE}
            autoComplete="off"
            onChange={(event) => set({ title: event.target.value })}
          />
        </Field>
        <Field label={t('dialog.message')} hint={t('dialog.messageHint')} htmlFor="announcement-message">
          <Textarea
            id="announcement-message"
            dir="auto"
            rows={4}
            value={form.message}
            maxLength={MAX_MESSAGE}
            onChange={(event) => set({ message: event.target.value })}
          />
        </Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label={t('starts')} hint={t('dialog.startsHint')} htmlFor="announcement-starts">
            <Input
              id="announcement-starts"
              type="datetime-local"
              value={form.starts}
              onChange={(event) => set({ starts: event.target.value })}
            />
          </Field>
          <Field label={t('ends')} htmlFor="announcement-ends">
            <Input
              id="announcement-ends"
              type="datetime-local"
              required
              value={form.ends}
              onChange={(event) => set({ ends: event.target.value })}
            />
          </Field>
        </div>
        {error ? (
          <div ref={reveal}>
            <Notice tone="error">{text(error)}</Notice>
          </div>
        ) : null}
      </form>
    </Dialog>
  );
}
