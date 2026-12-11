/**
 * The frame previews run in: documents members upload and agents write (slides,
 * documents, sheets, an HTML file in Files).
 *
 * A `srcdoc` frame inherits the page's Content-Security-Policy, so its scripts would
 * need the page's nonce (an untrusted document could then read it and send it out),
 * and its CDN styles, fonts and loader-inserted scripts would be refused. A preview
 * instead loads `PREVIEW_FRAME_PATH`, a page with a policy of its own: a `sandbox`
 * without `allow-same-origin` (an opaque origin, whatever frames or opens it),
 * anything for scripts, styles, fonts and images, and `frame-ancestors 'self'`. Its
 * loader receives the document from the Nexus page that framed it, by postMessage,
 * and writes it (#904, G4/G3, review round 1 of #912).
 */

export const PREVIEW_FRAME_PATH = '/preview-frame';

/** frame → parent: the loader runs and waits for its document. */
export const PREVIEW_FRAME_READY = 'nexus-preview-frame-ready';
/** parent → frame: `{ type, html }`, the document to show. */
export const PREVIEW_DOCUMENT = 'nexus-preview-document';

/**
 * The loader, as plain ES5 (it is inlined in the frame's page). It answers its parent
 * only, writes one document, and then is gone: the document replaces it.
 */
export const PREVIEW_FRAME_LOADER = `(function(){
if (window.parent === window) return;
var done = false;
function onMessage(event) {
  var data = event.data;
  if (done || event.source !== window.parent || !data || data.type !== ${JSON.stringify(PREVIEW_DOCUMENT)} || typeof data.html !== 'string') return;
  done = true;
  window.removeEventListener('message', onMessage);
  document.open();
  document.write(data.html);
  document.close();
}
window.addEventListener('message', onMessage);
window.parent.postMessage({ type: ${JSON.stringify(PREVIEW_FRAME_READY)} }, '*');
})();`;

/** The sandbox flags a preview may ask for; each frame's own `sandbox` narrows them. */
const SANDBOX = 'sandbox allow-scripts allow-popups allow-forms allow-modals allow-downloads';

/** The frame page's policy: everything but this origin's authority. */
export const PREVIEW_FRAME_POLICY = [
  SANDBOX,
  "default-src * data: blob: 'unsafe-inline' 'unsafe-eval'",
  "frame-ancestors 'self'",
].join('; ');

export const PREVIEW_FRAME_HTML = `<!doctype html><html><head><meta charset="utf-8"><script>${PREVIEW_FRAME_LOADER}</script></head><body></body></html>`;
