'use client';

import { useEffect, useRef, useState } from 'react';
import { useTranslations } from 'next-intl';
import { ImagePlus, Loader2 } from 'lucide-react';
import { Dialog } from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { officeErrorText } from '@/components/office/office-page';
import { useText, type Text } from '@/i18n/message';
import {
  deckPictureUrl,
  listDeckPictures,
  uploadDeckPicture,
  type DeckAsset,
  type DeckPicture,
} from '@/lib/slides-deck';
import { authFetch } from '@/stores/auth';
import { cn } from '@/lib/utils';

/** A picture's file name as a first alt text: "team-offsite.jpg" -> "team offsite". */
export function altFromName(name: string): string {
  return name.replace(/\.[a-z0-9]+$/i, '').replace(/[-_]+/g, ' ').trim();
}

/**
 * A picture for an image slot, from the deck's folder in the workspace drive
 * (`operations/slides/<deck>/assets/`), or uploaded there. Its alt text is required: the structure
 * check refuses a picture without one.
 */
export function SlidesPictureDialog({
  open,
  workspaceId,
  slug,
  value,
  onClose,
  onChoose,
}: {
  open: boolean;
  workspaceId: string;
  slug: string;
  value?: DeckPicture | null;
  onClose: () => void;
  onChoose: (picture: DeckPicture) => void;
}) {
  const t = useTranslations('slides.picture');
  const text = useText();
  const [assets, setAssets] = useState<DeckAsset[] | null>(null);
  const [urls, setUrls] = useState<Record<string, string>>({});
  const [chosen, setChosen] = useState<string>(value?.src || '');
  const [alt, setAlt] = useState(value?.alt || '');
  const [error, setError] = useState<Text | null>(null);
  const [uploading, setUploading] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!open) return;
    setChosen(value?.src || '');
    setAlt(value?.alt || '');
    setError(null);
    setAssets(null);
    let cancelled = false;
    listDeckPictures(workspaceId, slug)
      .then((found) => {
        if (!cancelled) setAssets(found);
      })
      .catch((e) => {
        if (!cancelled) {
          setAssets([]);
          setError(officeErrorText(e));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [open, workspaceId, slug, value]);

  // The pictures are read with the session, then shown from memory.
  useEffect(() => {
    if (!assets?.length) return;
    let cancelled = false;
    const made: string[] = [];
    void Promise.all(
      assets.map(async (asset) => {
        const res = await authFetch(deckPictureUrl(workspaceId, slug, asset.name)).catch(() => null);
        if (!res?.ok) return [asset.path, ''] as const;
        const url = URL.createObjectURL(await res.blob());
        made.push(url);
        return [asset.path, url] as const;
      }),
    ).then((rows) => {
      if (!cancelled) setUrls(Object.fromEntries(rows));
    });
    return () => {
      cancelled = true;
      made.forEach((url) => URL.revokeObjectURL(url));
    };
  }, [assets, workspaceId, slug]);

  const upload = async (file: File | undefined) => {
    if (!file) return;
    setUploading(true);
    setError(null);
    try {
      const saved = await uploadDeckPicture(workspaceId, slug, file);
      setAssets((list) => [...(list || []).filter((a) => a.path !== saved.path), saved]);
      setChosen(saved.path);
      if (!alt.trim()) setAlt(altFromName(saved.name));
    } catch (e) {
      setError(officeErrorText(e));
    } finally {
      setUploading(false);
      if (input.current) input.current.value = '';
    }
  };

  const pick = (asset: DeckAsset) => {
    setChosen(asset.path);
    if (!alt.trim() || assets?.some((a) => altFromName(a.name) === alt)) setAlt(altFromName(asset.name));
  };

  const ready = Boolean(chosen && alt.trim());

  return (
    <Dialog
      open={open}
      title={t('title')}
      size="lg"
      onClose={onClose}
      onSubmit={() => ready && onChoose({ src: chosen, alt: alt.trim() })}
      data-testid="slides-picture-dialog"
      footer={
        <>
          <Button variant="ghost" size="sm" onClick={onClose}>
            {t('cancel')}
          </Button>
          <Button size="sm" disabled={!ready} onClick={() => onChoose({ src: chosen, alt: alt.trim() })}>
            {t('use')}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <ul className="grid grid-cols-3 gap-3 sm:grid-cols-4">
          <li>
            <button
              type="button"
              onClick={() => input.current?.click()}
              disabled={uploading}
              className="flex aspect-square w-full flex-col items-center justify-center gap-1 border border-dashed border-border text-xs text-muted-foreground hover:bg-muted"
            >
              {uploading ? <Loader2 size={16} className="animate-spin" /> : <ImagePlus size={16} />}
              {t('upload')}
            </button>
            <input
              ref={input}
              type="file"
              accept="image/png,image/jpeg,image/gif,image/webp,image/svg+xml,image/avif"
              className="hidden"
              onChange={(event) => void upload(event.target.files?.[0])}
            />
          </li>
          {(assets || []).map((asset) => (
            <li key={asset.path}>
              <button
                type="button"
                onClick={() => pick(asset)}
                title={asset.name}
                aria-pressed={chosen === asset.path}
                className={cn(
                  'block aspect-square w-full overflow-hidden bg-muted/40 ring-1 ring-border',
                  chosen === asset.path ? 'ring-2 ring-workspace-accent' : 'hover:ring-muted-foreground/50',
                )}
              >
                {urls[asset.path] ? (
                  // eslint-disable-next-line @next/next/no-img-element -- a blob of the drive
                  <img src={urls[asset.path]} alt={asset.name} className="h-full w-full object-cover" />
                ) : null}
              </button>
            </li>
          ))}
        </ul>
        {assets === null ? (
          <p className="inline-flex items-center gap-2 text-xs text-muted-foreground">
            <Loader2 size={12} className="animate-spin" />
            {t('loading')}
          </p>
        ) : !assets.length ? (
          <p className="text-xs text-muted-foreground">{t('empty')}</p>
        ) : null}
        <label className="flex flex-col gap-1.5 text-xs text-muted-foreground">
          {t('alt')}
          <Input value={alt} onChange={(event) => setAlt(event.target.value)} placeholder={t('altPlaceholder')} />
        </label>
        {error ? <p className="text-xs text-destructive">{text(error)}</p> : null}
      </div>
    </Dialog>
  );
}
