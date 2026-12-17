'use client';

import { forwardRef, useCallback, useEffect, useMemo, useRef, type IframeHTMLAttributes } from 'react';
import { PREVIEW_DOCUMENT, PREVIEW_FRAME_PATH, PREVIEW_FRAME_READY } from '@/lib/preview-frame';

type Props = Omit<IframeHTMLAttributes<HTMLIFrameElement>, 'src' | 'srcDoc'> & {
  /** The document to show. A new document loads a new frame, as a new `srcdoc` did. */
  html: string;
};

/** A short, stable tag of a document: a new one remounts the frame. */
function documentTag(html: string): string {
  let hash = 5381;
  for (let i = 0; i < html.length; i += 1) hash = ((hash << 5) + hash + html.charCodeAt(i)) | 0;
  return `${html.length}:${hash}`;
}

/**
 * A frame showing an untrusted document (a deck, a page, an uploaded HTML file) in
 * place of `<iframe srcDoc>`: it loads the preview frame (`lib/preview-frame.ts`), an
 * opaque origin under a policy of its own, and hands it `html` once it says it is
 * ready. Everything else (`sandbox`, `title`, the ref, postMessage to and from
 * `contentWindow`) is an ordinary iframe's.
 */
export const DocumentFrame = forwardRef<HTMLIFrameElement, Props>(function DocumentFrame(
  { html, ...frameProps },
  forwardedRef,
) {
  const frameRef = useRef<HTMLIFrameElement | null>(null);
  const htmlRef = useRef(html);
  htmlRef.current = html;
  const tag = useMemo(() => documentTag(html), [html]);

  const setRef = useCallback(
    (frame: HTMLIFrameElement | null) => {
      frameRef.current = frame;
      if (typeof forwardedRef === 'function') forwardedRef(frame);
      else if (forwardedRef) forwardedRef.current = frame;
    },
    [forwardedRef],
  );

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      const win = frameRef.current?.contentWindow;
      if (!win || event.source !== win) return;
      if ((event.data as { type?: unknown } | null)?.type !== PREVIEW_FRAME_READY) return;
      // The frame is an opaque origin: '*' is the only target that reaches it.
      win.postMessage({ type: PREVIEW_DOCUMENT, html: htmlRef.current }, '*');
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, []);

  return <iframe key={tag} ref={setRef} {...frameProps} src={PREVIEW_FRAME_PATH} />;
});
