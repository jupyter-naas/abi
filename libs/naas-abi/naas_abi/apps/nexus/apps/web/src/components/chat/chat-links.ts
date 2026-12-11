/**
 * The URLs of an answer: its text, its tool outputs and its sources. The model
 * or whatever it read chose every one of them, so rendering an answer reaches
 * none of them (no probe, no frame, no image): a URL is reached only when the
 * user clicks it.
 *
 * - A cited page opens in a new tab (`noopener`, `noreferrer`), never framed
 *   in the app; a cited PDF opens in the PDF panel. Both on a click.
 * - An image of the answer is a placeholder naming its host. A click loads it:
 *   from the API directly, any other `https` image through the web app's image
 *   proxy (`/api/image-data`: public internet only, raster images only).
 */

import { defaultUrlTransform, type UrlTransform } from 'react-markdown';

import { apiBaseUrl, isApiUrl } from '@/lib/api-origin';
import type { ToolCall } from '@/stores/workspace';

const MD_LINK_RE = /\[([^\]]*)\]\((https?:\/\/[^)\s]+)\)/g;
const BARE_URL_RE = /https?:\/\/[^\s<>\]\)]+?(?=[\s<>\]\)]|$)/g;

/** Unique http(s) URLs of message content (markdown links and bare URLs). */
export function extractUrlsFromContent(content: string): string[] {
  if (!content) return [];
  const urls = new Set<string>();
  for (const m of content.matchAll(MD_LINK_RE)) urls.add(m[2]);
  const stripped = content.replace(MD_LINK_RE, '');
  for (const m of stripped.matchAll(BARE_URL_RE)) urls.add(m[0]);
  return Array.from(urls);
}

/** The cited URLs of an answer: its text, its tool outputs and its sources. */
export function collectCitationUrls(
  content: string | undefined,
  toolCalls: ToolCall[] | undefined,
  sources: string[] | undefined,
): string[] {
  const merged = new Set<string>();
  if (content) extractUrlsFromContent(content).forEach((url) => merged.add(url));
  for (const call of toolCalls ?? []) {
    if (call.output) extractUrlsFromContent(call.output).forEach((url) => merged.add(url));
  }
  for (const src of sources ?? []) {
    if (/^https?:\/\//i.test(src)) merged.add(src);
  }
  return Array.from(merged);
}

export function isPdfUrl(url: string): boolean {
  try {
    return /\.pdf$/i.test(new URL(url).pathname);
  } catch {
    return /\.pdf$/i.test(url.split(/[?#]/)[0]);
  }
}

/** A cited URL as the list shows it: its host first, so the reader sees where it goes. */
export function citedUrlParts(url: string): { host: string; rest: string } {
  try {
    const parsed = new URL(url);
    const rest = parsed.pathname === '/' ? '' : parsed.pathname;
    return { host: parsed.host, rest };
  } catch {
    return { host: url, rest: '' };
  }
}

/** Images carried in the answer itself: shown at once, since they need no request. */
const INLINE_IMAGE_RE = /^data:image\/(?:png|jpeg|gif|webp|avif);base64,[a-z0-9+/=\s]+$/i;

export type ChatImagePlan =
  /** In the answer itself: no request. */
  | { load: 'inline'; src: string }
  /** Loaded on a click, from `src`; `host` is where the image comes from. */
  | { load: 'click'; src: string; host: string }
  /** Never loaded: only its link is offered. */
  | { load: 'never'; host: string };

/** A path from the root (`/x`), not a host (`//x`, `/\\x`). */
const ABSOLUTE_PATH_RE = /^\/(?![/\\])/;

/** How the chat shows the image `src` of an answer. */
export function chatImagePlan(src: string | undefined, apiBase: string, here?: string): ChatImagePlan {
  const value = (src ?? '').trim();
  if (!value) return { load: 'never', host: '' };
  if (INLINE_IMAGE_RE.test(value)) return { load: 'inline', src: value };
  // A relative src is under the API base, as the app's other API paths are.
  const base = apiBaseUrl(apiBase, here);
  let url: URL;
  try {
    url = ABSOLUTE_PATH_RE.test(value) && base
      ? new URL(`${base.replace(/\/$/, '')}${value}`)
      : new URL(value, base ?? undefined);
  } catch {
    return { load: 'never', host: '' };
  }
  if (isApiUrl(url.href, apiBase, here)) {
    return { load: 'click', src: url.href, host: url.host };
  }
  if (url.protocol === 'https:') {
    return {
      load: 'click',
      src: `/api/image-data?raw=1&url=${encodeURIComponent(url.href)}`,
      host: url.host,
    };
  }
  return { load: 'never', host: url.protocol === 'http:' ? url.host : '' };
}

/**
 * react-markdown's URL filter for an answer: its default one, which drops
 * `data:` URLs, except for the raster `data:image` src of an image, which
 * carries its bytes and needs no request.
 */
export const chatUrlTransform: UrlTransform = (url, key, node) =>
  key === 'src' && node.tagName === 'img' && INLINE_IMAGE_RE.test(url.trim())
    ? url
    : defaultUrlTransform(url);

/** A node of the markdown tree, as react-markdown hands it to a component. */
export interface MarkdownNode {
  type?: string;
  tagName?: string;
  children?: readonly MarkdownNode[];
}

/** Whether a markdown node holds an image, at any depth. */
export function containsImage(node: MarkdownNode | undefined): boolean {
  if (!node) return false;
  if (node.type === 'element' && node.tagName === 'img') return true;
  return (node.children ?? []).some(containsImage);
}
