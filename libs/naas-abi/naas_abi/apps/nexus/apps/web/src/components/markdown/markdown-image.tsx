/**
 * An image in Markdown that an agent, a task or a repository wrote. The browser loads an image as soon
 * as it is drawn, so an address with data in it would send that data to its host with no click: only an
 * image of this site is drawn, and any other shows as a link that says where it goes.
 */
import type { ReactNode } from 'react';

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

export function MarkdownImage({ src, alt }: { src?: unknown; alt?: string }): ReactNode {
  const address = typeof src === 'string' ? src : '';
  if (!address) return alt ?? null;
  if (isOwnImage(address)) {
    // eslint-disable-next-line @next/next/no-img-element -- a file of the workspace, of no known size
    return <img src={address} alt={alt ?? ''} />;
  }
  return (
    <a href={address} target="_blank" rel="noopener noreferrer">
      {alt ? `${alt} (${address})` : address}
    </a>
  );
}
