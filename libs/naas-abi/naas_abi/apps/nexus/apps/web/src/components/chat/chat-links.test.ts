import { describe, expect, it } from 'vitest';

import {
  chatImagePlan,
  chatUrlTransform,
  citedUrlParts,
  collectCitationUrls,
  containsImage,
  extractUrlsFromContent,
  isPdfUrl,
} from './chat-links';

const API = 'https://api.nexus.example';
const WEB = 'https://nexus.example/workspace/w/chat';

describe('cited URLs', () => {
  it('are the links and bare URLs of the text, the tool outputs and the sources', () => {
    expect(extractUrlsFromContent('See [a](https://a.example/x) and https://b.example/y.')).toEqual([
      'https://a.example/x',
      'https://b.example/y.',
    ]);
    expect(
      collectCitationUrls(
        'Read https://a.example/x',
        [{ id: '1', toolName: 't', prefix: 'Tool', rawName: 't', status: 'done', output: 'http://c.example/z' }],
        ['https://d.example/s', 'notes.pdf'],
      ),
    ).toEqual(['https://a.example/x', 'http://c.example/z', 'https://d.example/s']);
  });

  it('show their host first', () => {
    expect(citedUrlParts('https://docs.example:8443/a/b?q=secret#f')).toEqual({ host: 'docs.example:8443', rest: '/a/b' });
    expect(citedUrlParts('https://docs.example/')).toEqual({ host: 'docs.example', rest: '' });
  });

  it('are PDFs by their path', () => {
    expect(isPdfUrl('https://a.example/r.PDF?x=1')).toBe(true);
    expect(isPdfUrl('https://a.example/r.pdf.html')).toBe(false);
  });
});

describe('an image of an answer', () => {
  it('is shown at once only when the answer carries its bytes', () => {
    expect(chatImagePlan('data:image/png;base64,iVBORw0KGgo=', API, WEB)).toEqual({
      load: 'inline',
      src: 'data:image/png;base64,iVBORw0KGgo=',
    });
    // An SVG can hold a reference to another URL: it is not carried inline.
    expect(chatImagePlan('data:image/svg+xml;base64,PHN2Zz4=', API, WEB).load).not.toBe('inline');
  });

  it('comes through the image proxy on a click when it is on another site', () => {
    expect(chatImagePlan('https://attacker.example/p.png?d=1', API, WEB)).toEqual({
      load: 'click',
      src: `/api/image-data?raw=1&url=${encodeURIComponent('https://attacker.example/p.png?d=1')}`,
      host: 'attacker.example',
    });
    expect(chatImagePlan('//attacker.example/p.png', API, WEB)).toMatchObject({ load: 'click', host: 'attacker.example' });
    expect(chatImagePlan('https://api.nexus.example.attacker.example/p.png', API, WEB)).toMatchObject({
      src: expect.stringMatching(/^\/api\/image-data\?raw=1&url=/),
    });
  });

  it('comes from the API on a click when it is one of the API', () => {
    expect(chatImagePlan('https://api.nexus.example/api/files/a.png', API, WEB)).toEqual({
      load: 'click',
      src: 'https://api.nexus.example/api/files/a.png',
      host: 'api.nexus.example',
    });
    expect(chatImagePlan('/api/files/a.png', `${API}/base/`, WEB)).toMatchObject({
      load: 'click',
      src: 'https://api.nexus.example/base/api/files/a.png',
    });
    // A relative src is under the API base, its path prefix kept.
    expect(chatImagePlan('files/a.png', `${API}/base`, WEB)).toMatchObject({
      load: 'click',
      src: 'https://api.nexus.example/base/files/a.png',
    });
    expect(chatImagePlan('/\\attacker.example/a.png', `${API}/base`, WEB)).toMatchObject({ host: 'attacker.example' });
  });

  it('is never loaded from a plain http or non-web URL', () => {
    expect(chatImagePlan('http://intranet.internal/a.png', API, WEB)).toEqual({ load: 'never', host: 'intranet.internal' });
    expect(chatImagePlan('javascript:alert(1)', API, WEB).load).toBe('never');
    expect(chatImagePlan('', API, WEB).load).toBe('never');
    expect(chatImagePlan(undefined, API, WEB).load).toBe('never');
  });
});

describe('the URL filter of an answer', () => {
  const img = { type: 'element', tagName: 'img', properties: {}, children: [] } as const;
  const a = { type: 'element', tagName: 'a', properties: {}, children: [img] } as const;

  it('keeps a raster data image as an image src, and drops every other data URL', () => {
    const dot = 'data:image/png;base64,iVBORw0KGgo=';
    expect(chatUrlTransform(dot, 'src', img)).toBe(dot);
    expect(chatUrlTransform(dot, 'href', a)).toBe('');
    expect(chatUrlTransform('data:image/svg+xml;base64,PHN2Zz4=', 'src', img)).toBe('');
    expect(chatUrlTransform('data:text/html,<script>1</script>', 'src', img)).toBe('');
    expect(chatUrlTransform('javascript:alert(1)', 'href', a)).toBe('');
    expect(chatUrlTransform('https://a.example/x', 'href', a)).toBe('https://a.example/x');
  });

  it('finds an image inside a link at any depth', () => {
    expect(containsImage(a)).toBe(true);
    expect(containsImage({ type: 'element', tagName: 'a', children: [{ type: 'element', tagName: 'strong', children: [img] }] })).toBe(true);
    expect(containsImage({ type: 'element', tagName: 'a', children: [{ type: 'text' }] })).toBe(false);
    expect(containsImage(undefined)).toBe(false);
  });
});
