'use client';

import type { CSSProperties } from 'react';
import { cn } from '@/lib/utils';
import { DEFAULT_FRAMING, type BackgroundFraming } from '@/lib/home-background';

/**
 * The Home desk wallpaper, drawn the same way on the desk and in the Edit
 * background image preview so what is framed there is what the desk shows:
 * the image covers the frame, its focal point (x%, y%) is kept in view, and
 * it is scaled by `zoom` around that point. The image is shown as it is, with
 * no colour layer over it: desk icons stay legible on their own dark tiles and
 * text shadow. Without an image, the desk falls back to a light accent tint.
 */
export function DeskWallpaper({
  imageUrl,
  framing = DEFAULT_FRAMING,
  className,
}: {
  imageUrl?: string;
  framing?: BackgroundFraming;
  className?: string;
}) {
  const focal = `${framing.x}% ${framing.y}%`;
  const imageStyle: CSSProperties = {
    backgroundImage: imageUrl ? `url(${JSON.stringify(imageUrl)})` : undefined,
    backgroundSize: 'cover',
    backgroundPosition: focal,
    backgroundRepeat: 'no-repeat',
    transform: framing.zoom !== 1 ? `scale(${framing.zoom})` : undefined,
    transformOrigin: focal,
  };

  return (
    <div className={cn('overflow-hidden', !imageUrl && 'bg-workspace-accent-30', className)} aria-hidden>
      {imageUrl && <div className="absolute inset-0" style={imageStyle} />}
    </div>
  );
}
