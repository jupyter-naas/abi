import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const authFetch = vi.fn();
vi.mock('@/stores/auth', () => ({ authFetch: (...args: unknown[]) => authFetch(...args) }));

import { loadAuthedImageUrl } from '@/hooks/use-authed-image-url';
import {
  imageUrlFor,
  isActiveContentType,
  loadImagePreviewUrl,
  pdfObjectUrl,
  releaseImageUrl,
} from './image-object-url';

const SVG = '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(document.cookie)</script></svg>';

/** The types of every blob made into an object URL during a test. */
const objectUrlTypes: string[] = [];

beforeEach(() => {
  objectUrlTypes.length = 0;
  authFetch.mockReset();
  vi.spyOn(URL, 'createObjectURL').mockImplementation((blob: Blob | MediaSource) => {
    objectUrlTypes.push((blob as Blob).type);
    return `blob:http://web.test/${objectUrlTypes.length}`;
  });
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined);
});

afterEach(() => {
  vi.restoreAllMocks();
});

function answer(body: string, type: string): Response {
  return new Response(new Blob([body], { type }), { status: 200, headers: { 'Content-Type': type } });
}

describe('isActiveContentType', () => {
  it('names the types a browser runs script in', () => {
    for (const type of [
      'image/svg+xml',
      'IMAGE/SVG+XML; charset=utf-8',
      'text/html',
      'application/xhtml+xml',
      'text/xml',
      'application/xml',
      'application/rss+xml',
    ]) {
      expect(isActiveContentType(type), type).toBe(true);
    }
    for (const type of ['image/png', 'image/jpeg', 'application/pdf', 'text/plain']) {
      expect(isActiveContentType(type), type).toBe(false);
    }
  });
});

describe('imageUrlFor (#904, G3)', () => {
  it('shows a raster image from an object URL', async () => {
    const url = await imageUrlFor(new Blob(['png'], { type: 'image/png' }));
    expect(url.startsWith('blob:')).toBe(true);
    expect(objectUrlTypes).toEqual(['image/png']);
  });

  it('never makes an object URL of the web origin for an SVG: a data URI has no origin', async () => {
    const url = await imageUrlFor(new Blob([SVG], { type: 'image/svg+xml' }));
    expect(url.startsWith('data:image/svg+xml;base64,')).toBe(true);
    expect(objectUrlTypes).toEqual([]);
  });

  it('never makes an object URL for HTML, XML or an untyped answer', async () => {
    for (const type of ['text/html', 'application/xhtml+xml', 'text/xml', '']) {
      const url = await imageUrlFor(new Blob(['<html><script>1</script></html>'], { type }));
      expect(url.startsWith('data:'), type).toBe(true);
    }
    expect(objectUrlTypes).toEqual([]);
  });

  it('revokes only object URLs', () => {
    releaseImageUrl('data:image/svg+xml;base64,AAAA');
    releaseImageUrl(null);
    expect(URL.revokeObjectURL).not.toHaveBeenCalled();
    releaseImageUrl('blob:http://web.test/1');
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:http://web.test/1');
  });
});

describe('the file image viewer (#904, G3)', () => {
  it('loads an uploaded SVG without an object URL', async () => {
    authFetch.mockResolvedValue(answer(SVG, 'image/svg+xml'));
    const url = await loadImagePreviewUrl('/api/files/raw/chart.svg?workspace_id=w');
    expect(url.startsWith('data:image/svg+xml;base64,')).toBe(true);
    expect(objectUrlTypes).toEqual([]);
  });

  it('fails when the API refuses the file', async () => {
    authFetch.mockResolvedValue(new Response('no', { status: 403 }));
    await expect(loadImagePreviewUrl('/api/files/raw/x.png')).rejects.toThrow();
  });
});

describe('loadAuthedImageUrl (#904, G3)', () => {
  it('shows an SVG basemap preview without an object URL', async () => {
    authFetch.mockResolvedValue(answer(SVG, 'image/svg+xml'));
    const url = await loadAuthedImageUrl('/api/maps/basemaps/b1/preview?v=svg-test');
    expect(url?.startsWith('data:image/svg+xml;base64,')).toBe(true);
    expect(objectUrlTypes).toEqual([]);
  });

  it('keeps object URLs for raster previews', async () => {
    authFetch.mockResolvedValue(answer('png', 'image/png'));
    const url = await loadAuthedImageUrl('/api/maps/basemaps/b1/preview?v=png-test');
    expect(url?.startsWith('blob:')).toBe(true);
    expect(objectUrlTypes).toEqual(['image/png']);
  });
});

describe('pdfObjectUrl', () => {
  it('types the preview as a PDF, whatever the answer said', () => {
    pdfObjectUrl(new Blob(['<html><script>1</script></html>'], { type: 'text/html' }));
    expect(objectUrlTypes).toEqual(['application/pdf']);
  });
});
