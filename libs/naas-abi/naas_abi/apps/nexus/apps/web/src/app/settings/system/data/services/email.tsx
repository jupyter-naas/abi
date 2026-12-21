'use client';

import './email.css';

import { useState } from 'react';
import { Mail, Paperclip, Send } from 'lucide-react';
import { formatBytes } from '../data-model';
import type { ResourceDetail } from '../data-types';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input, Textarea } from '@/components/ui/input';
import { Tabs } from '@/components/ui/tabs';
import { Kbd, RelativeTime } from '../data-ui';
import { EmailView } from '../viewers/email-view';
import { useTranslations } from 'next-intl';
import { dm, navLabel, noun, Say } from '../data-text';
import type { CreateProps, ServiceView } from './types';

const ADDRESS = /^[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+$/;

/** Addresses from a comma- or semicolon-separated field, and the ones that are not valid. */
export function parseAddresses(value: string): { valid: string[]; invalid: string[] } {
  const parts = value
    .split(/[,;\n]/)
    .map((p) => p.trim())
    .filter(Boolean);
  return { valid: parts.filter((p) => ADDRESS.test(p)), invalid: parts.filter((p) => !ADDRESS.test(p)) };
}

/** The JSON message the API sends (see the email adapter's write format). */
export function buildMessage(fields: {
  to: string;
  cc: string;
  subject: string;
  text: string;
  html: string;
  withHtml: boolean;
}): string {
  const message: Record<string, unknown> = {
    to: parseAddresses(fields.to).valid,
    subject: fields.subject.trim(),
    text: fields.text,
  };
  const cc = parseAddresses(fields.cc).valid;
  if (cc.length) message.cc = cc;
  if (fields.withHtml && fields.html.trim()) message.html = fields.html;
  return JSON.stringify(message);
}

function slug(subject: string): string {
  return (
    subject
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 48) || 'message'
  );
}

export function Composer({ busy, submit, close }: CreateProps) {
  const t = useTranslations('settings.platform.system.data.services.email');
  const tc = useTranslations('common');
  const [to, setTo] = useState('');
  const [cc, setCc] = useState('');
  const [subject, setSubject] = useState('');
  const [text, setText] = useState('');
  const [withHtml, setWithHtml] = useState(false);
  const [html, setHtml] = useState('');
  const [previewHtml, setPreviewHtml] = useState(false);
  const [tried, setTried] = useState(false);

  const recipients = parseAddresses(to);
  const copies = parseAddresses(cc);
  const errors = {
    to: !recipients.valid.length
      ? t('errors.noRecipient')
      : recipients.invalid.length
        ? t('errors.notAddress', { addresses: recipients.invalid.join(', ') })
        : null,
    cc: copies.invalid.length ? t('errors.notAddress', { addresses: copies.invalid.join(', ') }) : null,
    subject: subject.trim() ? null : t('errors.noSubject'),
    body: text.trim() || (withHtml && html.trim()) ? null : t('errors.noBody'),
  };
  const ready = !errors.to && !errors.cc && !errors.subject && !errors.body && !busy;

  const send = async () => {
    setTried(true);
    if (!ready) return;
    await submit(slug(subject), buildMessage({ to, cc, subject, text, html, withHtml }));
  };

  const show = (error: string | null) => (tried && error ? <p className="data-field-error">{error}</p> : null);
  const invalid = (error: string | null) => (tried && error ? { 'aria-invalid': true, className: 'border-destructive' } : {});

  return (
    <form
      className="data-mail-composer"
      onSubmit={(e) => {
        e.preventDefault();
        void send();
      }}
      onKeyDown={(e) => {
        if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
          e.preventDefault();
          void send();
        }
      }}
    >
      <label className="data-mail-field">
        <span className="data-mail-label">{t('to')}</span>
        <Input
          {...invalid(errors.to)}
          value={to}
          onChange={(e) => setTo(e.target.value)}
          placeholder="ops@example.com, cto@example.com"
          aria-label={t('to')}
          autoComplete="off"
          data-autofocus
        />
      </label>
      {show(errors.to)}
      <label className="data-mail-field">
        <span className="data-mail-label">{t('cc')}</span>
        <Input
          {...invalid(errors.cc)}
          value={cc}
          onChange={(e) => setCc(e.target.value)}
          placeholder={tc('optional')}
          aria-label={t('cc')}
          autoComplete="off"
        />
      </label>
      {show(errors.cc)}
      <label className="data-mail-field">
        <span className="data-mail-label">{t('subject')}</span>
        <Input
          {...invalid(errors.subject)}
          value={subject}
          onChange={(e) => setSubject(e.target.value)}
          aria-label={t('subject')}
          autoComplete="off"
        />
      </label>
      {show(errors.subject)}
      <Textarea
        className="data-mail-body"
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder={t('bodyPlaceholder')}
        aria-label={t('message')}
        rows={9}
      />
      <Checkbox className="w-fit" checked={withHtml} onCheckedChange={setWithHtml} label={t('withHtml')} />
      {withHtml && (
        <div className="data-mail-html">
          <Tabs
            variant="segmented"
            label={t('htmlVersion')}
            className="w-fit"
            value={previewHtml ? 'preview' : 'html'}
            onChange={(id) => setPreviewHtml(id === 'preview')}
            items={[
              { id: 'html', label: t('html') },
              { id: 'preview', label: tc('preview') },
            ]}
          />
          {previewHtml ? (
            <iframe className="data-mail-html-preview" title={t('htmlPreview')} sandbox="" srcDoc={html} />
          ) : (
            <Textarea
              className="data-mail-body data-mail-html-source"
              value={html}
              onChange={(e) => setHtml(e.target.value)}
              placeholder={t('htmlPlaceholder', { open: '<p>', close: '</p>' })}
              aria-label={t('htmlVersion')}
              rows={7}
              spellCheck={false}
            />
          )}
        </div>
      )}
      {show(errors.body)}
      <footer className="data-mail-footer">
        <span className="data-modal-hint">
          {t('footer')} · <Kbd>⌘</Kbd>
          <Kbd>↵</Kbd>
        </span>
        <Button variant="secondary" onClick={close}>
          {tc('cancel')}
        </Button>
        <Button type="submit" disabled={busy}>
          <Send size={14} aria-hidden="true" /> {busy ? t('sending') : t('send')}
        </Button>
      </footer>
    </form>
  );
}

function EmailPreview({ detail }: { detail: ResourceDetail }) {
  const t = useTranslations('settings.platform.system.data.services.email');
  if (!detail.view || detail.view.type !== 'email') return null;
  const { attachments, ...mail } = detail.view as Parameters<typeof EmailView>[0] & {
    attachments?: { name: string; type: string }[];
  };
  return (
    <div className="data-mail-preview">
      <EmailView {...mail} />
      {attachments && attachments.length > 0 && (
        <section className="data-section">
          <h4 className="data-section-title">{t('attachments', { count: attachments.length })}</h4>
          <span className="data-mail-attachments">
            {attachments.map((a, i) => (
              <Badge key={`${a.name}-${i}`} title={a.type}>
                <Paperclip size={11} aria-hidden="true" /> {a.name}
              </Badge>
            ))}
          </span>
        </section>
      )}
    </div>
  );
}

export const emailView: ServiceView = {
  name: 'email',
  label: navLabel('email'),
  description: dm('services.email.description'),
  icon: Mail,
  noun: noun('email'),
  entryIcon: () => Mail,
  level: () => ({
    noun: noun('email'),
    columns: [
      {
        id: 'to',
        label: dm('services.email.to'),
        width: 'minmax(140px, 0.6fr)',
        render: (e) => (
          <span className="data-mail-to" title={e.attributes.to}>
            {e.attributes.to}
          </span>
        ),
      },
      {
        id: 'size',
        label: dm('columns.size'),
        width: '72px',
        align: 'end',
        render: (e) => <span className="data-num">{formatBytes(e.size)}</span>,
      },
      { id: 'sent', label: dm('services.email.sent'), width: '110px', render: (e) => <RelativeTime iso={e.modified} /> },
    ],
    emptyTitle: dm('services.email.emptyTitle'),
    emptyText: dm('services.email.emptyText'),
  }),
  summary: (entry) =>
    entry.attributes.from ? <Say text={dm('services.email.from', { from: entry.attributes.from })} /> : entry.attributes.summary,
  facts: (detail) => [
    { label: dm('services.email.to'), value: detail.entry.attributes.to ?? '—' },
    { label: dm('services.email.sent'), value: <RelativeTime iso={detail.entry.modified} /> },
    { label: dm('columns.size'), value: formatBytes(detail.entry.size) },
  ],
  preview: (detail) => (detail.view?.type === 'email' ? <EmailPreview detail={detail} /> : null),
  createLabel: dm('services.email.compose'),
  create: (props) => <Composer {...props} />,
  deleteWarning: () => dm('services.email.deleteWarning'),
};
