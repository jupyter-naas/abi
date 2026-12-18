'use client';

import { useEffect, useId, useState } from 'react';
import { Plus, Trash2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Input, Textarea } from '@/components/ui/input';
import {
  HOME_WIDGET_SIZES,
  MAX_LINKS,
  MAX_NOTE_LENGTH,
  isHttpUrl,
  widgetKind,
  type HomeWidget,
  type HomeWidgetConfig,
  type HomeWidgetLink,
  type HomeWidgetSize,
} from '@/lib/home-widgets';

const SIZE_NAME: Record<HomeWidgetSize, string> = { small: 'Small', medium: 'Medium', large: 'Large' };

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
  const kind = widgetKind(widget.type);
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
      title={`Edit ${kind?.label.toLowerCase() ?? 'widget'}`}
      onClose={onClose}
      onSubmit={save}
      data-testid="home-widget-config-dialog"
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={save} disabled={!!badLink} data-testid="home-widget-config-save">
            Save
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label="Size">
          <div role="radiogroup" aria-label="Size" className="inline-flex border border-border">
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
                {SIZE_NAME[option]}
              </button>
            ))}
          </div>
        </Field>
        <Field label="Title" htmlFor={`${ids}-title`} hint="Optional">
          <Input
            id={`${ids}-title`}
            value={title}
            maxLength={80}
            placeholder={kind?.label}
            onChange={(e) => setTitle(e.target.value)}
          />
        </Field>
        {isNote && (
          <Field label="Text" htmlFor={`${ids}-text`} hint={`${text.length} / ${MAX_NOTE_LENGTH}`}>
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
            <div className="text-sm font-medium text-foreground">Links</div>
            {links.map((link, index) => (
              <div key={index} className="flex items-center gap-2">
                <Input
                  aria-label={`Label ${index + 1}`}
                  placeholder="Label"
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
                  aria-label="Remove link"
                  onClick={() => setLinks((current) => current.filter((_, i) => i !== index))}
                >
                  <Trash2 size={14} />
                </Button>
              </div>
            ))}
            {badLink && <p className="text-xs text-destructive">Each link needs an http(s) address.</p>}
            <Button
              variant="ghost"
              size="sm"
              disabled={links.length >= MAX_LINKS}
              onClick={() => setLinks((current) => [...current, { label: '', url: '' }])}
            >
              <Plus size={14} /> Add a link
            </Button>
          </div>
        )}
      </div>
    </Dialog>
  );
}
