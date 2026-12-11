'use client';

import { useState, type MouseEvent } from 'react';
import { ExternalLink, ImageIcon } from 'lucide-react';

import { chatImagePlan } from './chat-links';

/**
 * An image of an answer (`![alt](src)`). Its URL was chosen by the model or by
 * what it read, so the image is a placeholder naming its host until the user
 * clicks Load (`chat-links.ts`, `chatImagePlan`).
 *
 * - What was loaded is the src the user clicked: another src at this place
 *   (a re-parse while streaming, a replaced answer) is a placeholder again.
 * - A click here is for this image alone: it never reaches a link around it
 *   (`[![alt](img)](url)`), which would reach that link's URL too.
 */
export function ChatMarkdownImage({ src, alt, apiBase }: { src?: string; alt?: string; apiBase: string }) {
  const [loadedSrc, setLoadedSrc] = useState<string | null>(null);
  const plan = chatImagePlan(src, apiBase);
  const ownClick = (event: MouseEvent) => {
    event.preventDefault();
    event.stopPropagation();
  };
  const label = alt?.trim() || 'Image';

  if (plan.load === 'inline' || (plan.load === 'click' && loadedSrc === plan.src)) {
    return (
      // eslint-disable-next-line @next/next/no-img-element
      <img
        src={plan.src}
        alt={alt ?? ''}
        referrerPolicy="no-referrer"
        className="my-2 max-h-96 max-w-full rounded-lg border border-border/60"
      />
    );
  }

  const openable = plan.host !== '' && /^https?:\/\//i.test(src ?? '');
  return (
    <span
      data-chat-image=""
      className="my-1 inline-flex max-w-full items-center gap-2 rounded-lg border border-dashed border-border bg-background/60 px-2.5 py-1.5 align-middle text-xs text-muted-foreground"
    >
      <ImageIcon size={14} className="shrink-0" aria-hidden />
      <span className="min-w-0 truncate">
        <span className="text-foreground">{label}</span>
        {plan.host && <span> · {plan.host}</span>}
      </span>
      {plan.load === 'click' && (
        <button
          type="button"
          onClick={(event) => {
            ownClick(event);
            setLoadedSrc(plan.src);
          }}
          className="shrink-0 rounded border border-border/70 px-2 py-0.5 text-[11px] text-foreground transition-colors hover:bg-muted"
          title={`Load this image from ${plan.host}`}
        >
          Load image
        </button>
      )}
      {plan.load === 'never' && openable && (
        <a
          href={src}
          target="_blank"
          rel="noopener noreferrer"
          onClick={(event) => {
            ownClick(event);
            window.open(src, '_blank', 'noopener,noreferrer');
          }}
          className="inline-flex shrink-0 items-center gap-1 text-workspace-accent hover:underline"
          title={src}
        >
          <ExternalLink size={12} aria-hidden /> Open
        </a>
      )}
    </span>
  );
}
