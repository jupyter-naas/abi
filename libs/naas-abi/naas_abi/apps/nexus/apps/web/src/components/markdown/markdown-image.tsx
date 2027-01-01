/**
 * An image in Markdown that an agent, a task or a repository wrote. The browser loads an image as soon
 * as it is drawn, so an address with data in it would send that data to its host with no click: only an
 * image of this site is drawn, and any other shows as a link that says where it goes. A page that draws
 * Markdown gives both `MarkdownImage` (`components.img`) and `linkedImages` (`rehypePlugins`).
 */
import type { ReactNode } from 'react';
import { defaultUrlTransform } from 'react-markdown';

const HERE = 'https://this-site.invalid';

/** Whether the address is a path of this site: `//host`, `/\host` and `https:host` are not. */
export function isOwnImage(src: string): boolean {
  try {
    const url = new URL(src, HERE);
    return url.origin === HERE && !/^\s*https?:/i.test(src);
  } catch {
    return false;
  }
}

/** What an image of another host shows: its text, and where it is. */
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
 * that is not valid HTML, and a click would open the image and not the page. So an image of another host
 * in a link is a `<span>` with its text, and the link around it stays the only one.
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
  return (
    <a href={address} target="_blank" rel="noopener noreferrer">
      {words(address, alt ?? '')}
    </a>
  );
}
