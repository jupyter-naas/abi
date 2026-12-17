'use client';

import { useEffect, useState } from 'react';
import { isApiBackgroundUrl } from '@/lib/home-background';
import { imageUrlFor, releaseImageUrl } from '@/lib/image-object-url';
import { authFetch } from '@/stores/auth';

/**
 * The URL to paint the Home desk with. External URLs pass straight through;
 * a wallpaper kept in Workspace Files is served by the API behind auth,
 * which CSS `url()` cannot send, so it is fetched once and shown from a blob URL
 * (raster) or a `data:` URI (SVG and anything else: `lib/image-object-url.ts`).
 * The previous blob is revoked whenever the wallpaper changes.
 */
export function useDeskImageUrl(url: string | undefined): string | undefined {
  const needsFetch = isApiBackgroundUrl(url);
  const [blobUrl, setBlobUrl] = useState<string | undefined>(undefined);

  useEffect(() => {
    if (!needsFetch || !url) {
      setBlobUrl(undefined);
      return;
    }
    let cancelled = false;
    let created: string | undefined;
    void (async () => {
      try {
        const response = await authFetch(url);
        if (!response.ok || cancelled) return;
        const blob = await response.blob();
        if (cancelled) return;
        const shown = await imageUrlFor(blob);
        if (cancelled) {
          releaseImageUrl(shown);
          return;
        }
        created = shown;
        setBlobUrl(created);
      } catch {
        // Wallpaper is decoration: fall back to the desk colour.
      }
    })();
    return () => {
      cancelled = true;
      releaseImageUrl(created);
    };
  }, [needsFetch, url]);

  return needsFetch ? blobUrl : url;
}
