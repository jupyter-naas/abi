import { authFetch } from '@/stores/auth';

/**
 * URLs to show user files as images, without giving them the web origin.
 *
 * An object URL (`blob:`) belongs to the origin that made it: opened in a tab of its
 * own ("Open image in new tab"), an SVG or HTML blob runs its script as Nexus, with
 * the signed-in person's session. Only a raster image becomes an object URL; anything
 * else is shown from a `data:` URI, which a browser renders with no origin of ours
 * (an `<img>` runs no script, a tab opened on it has an opaque origin) (#904, G3).
 */

/** Image types a browser only decodes: safe as an object URL of the web origin. */
const RASTER_IMAGE_TYPES = new Set([
  'image/png',
  'image/jpeg',
  'image/gif',
  'image/webp',
  'image/avif',
  'image/bmp',
  'image/x-icon',
  'image/vnd.microsoft.icon',
]);

function mediaType(type: string): string {
  return type.split(';')[0].trim().toLowerCase();
}

/** A type a browser runs script in when it opens it as a page: SVG, HTML, XHTML, any XML. */
export function isActiveContentType(type: string): boolean {
  const media = mediaType(type);
  return (
    media === 'text/html' ||
    media === 'text/xml' ||
    media === 'application/xml' ||
    media.endsWith('+xml')
  );
}

async function dataUri(blob: Blob): Promise<string> {
  const bytes = new Uint8Array(await blob.arrayBuffer());
  let binary = '';
  for (let i = 0; i < bytes.length; i += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  }
  return `data:${mediaType(blob.type) || 'application/octet-stream'};base64,${btoa(binary)}`;
}

/** An `<img src>` for `blob`: an object URL for a raster image, a `data:` URI for anything else. */
export async function imageUrlFor(blob: Blob): Promise<string> {
  if (RASTER_IMAGE_TYPES.has(mediaType(blob.type))) return URL.createObjectURL(blob);
  return dataUri(blob);
}

/** Free a URL from `imageUrlFor` (a `data:` URI holds nothing to free). */
export function releaseImageUrl(url: string | null | undefined): void {
  if (url?.startsWith('blob:')) URL.revokeObjectURL(url);
}

/** An object URL for a PDF preview, typed as a PDF whatever the answer said. */
export function pdfObjectUrl(blob: Blob): string {
  return URL.createObjectURL(new Blob([blob], { type: 'application/pdf' }));
}

/** Fetch an image the API serves behind the session and give its `<img src>`. */
export async function loadImagePreviewUrl(url: string): Promise<string> {
  const response = await authFetch(url);
  if (!response.ok) throw new Error('Failed to load image preview');
  return imageUrlFor(await response.blob());
}
