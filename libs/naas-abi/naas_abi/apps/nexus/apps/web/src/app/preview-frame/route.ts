import { PREVIEW_FRAME_HTML, PREVIEW_FRAME_POLICY } from '@/lib/preview-frame';

/**
 * The page previews run in (`lib/preview-frame.ts`): sandboxed to an opaque origin by
 * its own policy, framed by Nexus only. It holds no data: the document comes from the
 * page that frames it.
 */
export function GET(): Response {
  return new Response(PREVIEW_FRAME_HTML, {
    headers: {
      'Content-Type': 'text/html; charset=utf-8',
      'Content-Security-Policy': PREVIEW_FRAME_POLICY,
      'X-Content-Type-Options': 'nosniff',
      'Cache-Control': 'public, max-age=3600',
    },
  });
}
