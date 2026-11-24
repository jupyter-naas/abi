/**
 * The page's CSP nonce, for documents a page writes itself.
 *
 * A `srcdoc` frame inherits the page's Content-Security-Policy (`lib/security-headers.ts`),
 * so the scripts of a slide, document or sheet preview, and of an HTML file shown in the
 * file browser, run only with the page's nonce. Those frames are sandboxed without
 * `allow-same-origin`: their scripts run in an origin of their own, never as this app.
 */

/** The nonce of this page's scripts ('' before the page has one, or outside a browser). */
export function pageNonce(): string {
  if (typeof document === 'undefined') return '';
  // Browsers hide the attribute once the script runs; the `nonce` property keeps it.
  const script = document.querySelector<HTMLScriptElement>('script[nonce]');
  return script?.nonce || script?.getAttribute('nonce') || '';
}

/** `html` with the nonce on each of its `<script>` elements. */
export function withScriptNonce(html: string, nonce: string = pageNonce()): string {
  if (!nonce || !/^[A-Za-z0-9+/=_-]+$/.test(nonce)) return html;
  return html.replace(/<script\b/gi, (tag) => `${tag} nonce="${nonce}"`);
}
