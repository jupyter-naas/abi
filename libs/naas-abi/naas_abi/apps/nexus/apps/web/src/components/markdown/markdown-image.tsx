/**
 * An image in Markdown that an agent, a task or a repository wrote. The browser loads an image as soon
 * as it is drawn, so an address with data in it would send that data to its host with no click: only a
 * file of a workspace is drawn. Another address of this site is not: some of its routes fetch the address
 * that their query names (`/api/image-data?url=`). An image of another host shows as a link that says where
 * it goes, and one of this site that is not drawn as its text. A page that draws Markdown gives both
 * `MarkdownImage` (`components.img`) and `linkedImages` (`rehypePlugins`).
 */
import type { ReactNode } from 'react';
import { defaultUrlTransform } from 'react-markdown';

const HERE = 'https://this-site.invalid';

/** What gives the files of a workspace, and nothing else: no route here fetches an address or redirects to one. */
const FILES = ['/api/files/raw/'];

/** The address in full, when it is one of this site: `//host`, `/\host` and `https:host` are not. */
function onThisSite(src: string): URL | null {
  try {
    const url = new URL(src, HERE);
    return url.origin === HERE && !/^\s*https?:/i.test(src) ? url : null;
  } catch {
    return null;
  }
}

/** The path as the last server that decodes it could read it. */
function decoded(path: string): string {
  let read = path;
  for (;;) {
    let next: string;
    try {
      next = decodeURIComponent(read);
    } catch {
      return read; // a `%` of a file's name
    }
    if (next === read) return read;
    read = next;
  }
}

/**
 * Whether the image is a file of a workspace, by its full path (`FILES`). A path that a server could read as
 * another one, once it decodes it, is not: `/api/files/raw/..%2f..%2fimage-data`.
 */
export function isOwnImage(src: string): boolean {
  const url = onThisSite(src);
  if (!url || !/^\s*\//.test(src)) return false; // a path that depends on the page it is drawn on
  const path = decoded(url.pathname);
  if (/\\|\/\/|[\u0000-\u001f]/.test(path) || path.split('/').some((part) => part === '.' || part === '..')) return false;
  return FILES.some((root) => url.pathname.startsWith(root) && path.startsWith(root));
}

/** What an image that is not drawn shows: its text, and where it is. */
function words(address: string, alt: string): string {
  if (!address) return alt;
  return alt ? `${alt} (${address})` : address;
}

interface HtmlNode {
  type: string;
  tagName?: string;
  value?: string;
  properties?: Record<string, unknown>;
  children?: HtmlNode[];
}

/**
 * A badge is an image in a link (`[![CI](image)](page)`). `MarkdownImage` would put a link in that link:
 * that is not valid HTML, and a click would open the image and not the page. So an image that is not
 * drawn, in a link, is a `<span>` with its text, and the link around it stays the only one.
 */
export function linkedImages() {
  const walk = (node: HtmlNode, linked: boolean): void => {
    for (const child of node.children ?? []) {
      const src = child.properties?.src;
      if (linked && child.tagName === 'img' && typeof src === 'string' && !isOwnImage(src)) {
        const alt = typeof child.properties?.alt === 'string' ? child.properties.alt : '';
        child.tagName = 'span';
        child.properties = {};
        child.children = [{ type: 'text', value: words(defaultUrlTransform(src), alt) }];
      } else {
        walk(child, linked || child.tagName === 'a');
      }
    }
  };
  return (tree: HtmlNode): void => walk(tree, false);
}

export function MarkdownImage({ src, alt }: { src?: unknown; alt?: string }): ReactNode {
  const address = typeof src === 'string' ? src : '';
  if (!address) return alt ?? null;
  if (isOwnImage(address)) {
    // eslint-disable-next-line @next/next/no-img-element -- a file of the workspace, of no known size
    return <img src={address} alt={alt ?? ''} />;
  }
  // No link to a route of this site: a click would be enough for it to fetch the address in its query.
  if (onThisSite(address)) return <span>{words(address, alt ?? '')}</span>;
  return (
    <a href={address} target="_blank" rel="noopener noreferrer">
      {words(address, alt ?? '')}
    </a>
  );
}
