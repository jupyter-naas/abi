'use client';

import { useEffect, useId, useState } from 'react';
import { Plus, Trash2 } from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Input, Textarea } from '@/components/ui/input';
import {
  HOME_WIDGET_SIZES,
  MAX_LINKS,
  MAX_NOTE_LENGTH,
  isHttpUrl,
  type HomeWidget,
  type HomeWidgetConfig,
  type HomeWidgetLink,
  type HomeWidgetSize,
} from '@/lib/home-widgets';

/** Edit a widget: its size, its title and, for a note or links, its content. Save applies it. */
export function HomeWidgetConfigDialog({
  widget,
  onClose,
  onSave,
}: {
  widget: HomeWidget | null;
  onClose: () => void;
  onSave: (change: { size: HomeWidgetSize; config: HomeWidgetConfig }) => void;
}) {
  const t = useTranslations('home.widgets');
  const tc = useTranslations('common');
  const format = useFormatter();
  const ids = useId();
  const [size, setSize] = useState<HomeWidgetSize>('small');
  const [title, setTitle] = useState('');
  const [text, setText] = useState('');
  const [links, setLinks] = useState<HomeWidgetLink[]>([]);

  useEffect(() => {
    if (!widget) return;
    setSize(widget.size);
    setTitle(widget.config.title ?? '');
    setText(widget.config.text ?? '');
    setLinks(widget.config.links?.length ? widget.config.links : [{ label: '', url: '' }]);
  }, [widget]);

  if (!widget) return null;
  const kindLabel = t(`kinds.${widget.type}.label`);
  const isLinks = widget.type === 'links';
  const isNote = widget.type === 'note';
  const filled = links.filter((link) => link.url.trim() || link.label.trim());
  const badLink = isLinks ? filled.find((link) => !isHttpUrl(link.url)) : undefined;

  const save = () => {
    if (badLink) return;
    const config: HomeWidgetConfig = { ...widget.config, title: title.trim() || undefined };
    if (isNote) config.text = text;
    if (isLinks) config.links = filled.map((l) => ({ label: l.label.trim(), url: l.url.trim() }));
    onSave({ size, config });
  };

  const setLink = (index: number, change: Partial<HomeWidgetLink>) =>
    setLinks((current) => current.map((link, i) => (i === index ? { ...link, ...change } : link)));

  return (
    <Dialog
      open
      title={t('editTitle', { kind: kindLabel.toLowerCase() })}
      onClose={onClose}
      onSubmit={save}
      data-testid="home-widget-config-dialog"
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            {tc('cancel')}
          </Button>
          <Button onClick={save} disabled={!!badLink} data-testid="home-widget-config-save">
            {tc('save')}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label={tc('size')}>
          <div role="radiogroup" aria-label={tc('size')} className="inline-flex border border-border">
            {HOME_WIDGET_SIZES.map((option) => (
              <button
                key={option}
                type="button"
                role="radio"
                aria-checked={size === option}
                onClick={() => setSize(option)}
                data-testid={`home-widget-size-${option}`}
                className={
                  size === option
                    ? 'h-8 bg-primary px-4 text-sm font-medium text-primary-foreground'
                    : 'h-8 px-4 text-sm text-foreground hover:bg-muted'
                }
              >
                {t(`sizes.${option}`)}
              </button>
            ))}
          </div>
        </Field>
        <Field label={t('title')} htmlFor={`${ids}-title`} hint={tc('optional')}>
          <Input
            id={`${ids}-title`}
            value={title}
            maxLength={80}
            placeholder={kindLabel}
            onChange={(e) => setTitle(e.target.value)}
          />
        </Field>
        {isNote && (
          <Field
            label={t('text')}
            htmlFor={`${ids}-text`}
            hint={`${format.number(text.length)} / ${format.number(MAX_NOTE_LENGTH)}`}
          >
            <Textarea
              id={`${ids}-text`}
              rows={6}
              value={text}
              maxLength={MAX_NOTE_LENGTH}
              data-autofocus
              onChange={(e) => setText(e.target.value)}
            />
          </Field>
        )}
        {isLinks && (
          <div className="space-y-2">
            <div className="text-sm font-medium text-foreground">{t('kinds.links.label')}</div>
            {links.map((link, index) => (
              <div key={index} className="flex items-center gap-2">
                <Input
                  aria-label={t('linkLabel', { index: index + 1 })}
                  placeholder={t('linkLabelPlaceholder')}
                  value={link.label}
                  maxLength={80}
                  className="w-40"
                  onChange={(e) => setLink(index, { label: e.target.value })}
                />
                <Input
                  aria-label={`URL ${index + 1}`}
                  placeholder="https://"
                  value={link.url}
                  onChange={(e) => setLink(index, { url: e.target.value })}
                />
                <Button
                  variant="ghost"
                  size="icon"
                  aria-label={t('removeLink')}
                  onClick={() => setLinks((current) => current.filter((_, i) => i !== index))}
                >
                  <Trash2 size={14} />
                </Button>
              </div>
            ))}
            {badLink && <p className="text-xs text-destructive">{t('badLink')}</p>}
            <Button
              variant="ghost"
              size="sm"
              disabled={links.length >= MAX_LINKS}
              onClick={() => setLinks((current) => [...current, { label: '', url: '' }])}
            >
              <Plus size={14} /> {t('addLink')}
            </Button>
          </div>
        )}
      </div>
    </Dialog>
  );
}
