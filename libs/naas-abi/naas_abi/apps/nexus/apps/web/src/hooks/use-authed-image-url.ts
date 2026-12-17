'use client';

import { useEffect, useState } from 'react';
import { loadImagePreviewUrl } from '@/lib/image-object-url';

/**
 * `<img src>` for an image served by the API behind auth (`<img src>` cannot
 * send the session): an object URL for a raster image, a `data:` URI for an SVG
 * or anything else (`lib/image-object-url.ts`, #904 G3). Shared between components per URL, so a
 * picker and a settings table showing the same preview fetch it once; include
 * a version in the URL to refresh after an upload.
 */
const cache = new Map<string, Promise<string | undefined>>();

/** The shared object URL for `url` (fetched once with the member token). */
export function loadAuthedImageUrl(url: string): Promise<string | undefined> {
  let pending = cache.get(url);
  if (!pending) {
    pending = loadImagePreviewUrl(url).catch(() => undefined);
    pending.then((value) => {
      if (value === undefined) cache.delete(url);
    });
    cache.set(url, pending);
  }
  return pending;
}

export function useAuthedImageUrl(url: string | null | undefined): string | undefined {
  const [objectUrl, setObjectUrl] = useState<string | undefined>(undefined);

  useEffect(() => {
    if (!url) {
      setObjectUrl(undefined);
      return;
    }
    let cancelled = false;
    void loadAuthedImageUrl(url).then((value) => {
      if (!cancelled) setObjectUrl(value);
    });
    return () => {
      cancelled = true;
    };
  }, [url]);

  return objectUrl;
}
