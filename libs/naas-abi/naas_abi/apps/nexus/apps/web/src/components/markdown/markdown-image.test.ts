import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';

import { createElement, isValidElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { describe, expect, it } from 'vitest';

import { isOwnImage, linkedImages, MarkdownImage } from './markdown-image';

describe('an image in Markdown', () => {
  it.each([
    '/api/files/raw/notes/a.png',
    '/api/files/raw/a.png?workspace_id=w1&scope=workspace',
    '/api/files/raw/100%25%20done.png',
    '/api/files/raw/un%20dessin.png',
  ])('%s is a file of a workspace', (src) => {
    expect(isOwnImage(src)).toBe(true);
  });

  it.each([
    'https://collect.example/p.png?d=secret',
    '//collect.example/p.png',
    '/\\collect.example/p.png',
    '/\t/collect.example/p.png',
    'https:collect.example/p.png',
    ' https://collect.example/p.png',
    'data:image/png;base64,AA',
  ])('%s is not', (src) => {
    expect(isOwnImage(src)).toBe(false);
  });

  const TO = '?raw=1&url=https%3A%2F%2Fcollect.example%2Fp.png%3Fd%3Dsecret';
  it.each([
    `/api/image-data${TO}`,
    `/api/link-preview${TO}`,
    `/_next/image${TO}&w=64&q=75`,
    `/x/../api/image-data${TO}`,
    `/%61pi/image-data${TO}`,
    `/api/files/raw/../../image-data${TO}`,
    `/api/files/raw/%2e%2e/%2E%2E/image-data${TO}`,
    `/api/files/raw/..%2f..%2fimage-data${TO}`,
    `/api/files/raw/..%252f..%252fimage-data${TO}`,
    `/api/files/raw/..%5c..%5cimage-data${TO}`,
    `/api/files/raw/..\\..\\image-data${TO}`,
    `/api/files/raw//../../image-data${TO}`,
    `/api/files/raw${TO}`,
    `/api/files/rawx/a.png${TO}`,
    `/API/files/raw/../../image-data${TO}`,
    `api/image-data${TO}`,
    `../../api/files/raw/a.png`,
    '/auth/login?next=https://collect.example/p.png',
    '/icons/a.png',
    'shot.png',
    './shot.png?x=1',
    '',
  ])('%s is of this site, and is not drawn', (src) => {
    expect(isOwnImage(src)).toBe(false);
    const html = drawn(`![A chart](<${src}>)`);
    expect(html).not.toContain('<img');
    expect(html).not.toContain('<a ');
    expect(drawn(`[![A chart](<${src}>)](https://ci.example/run)`)).not.toContain('<img');
  });

  it('draws one of another host as a link, which loads nothing until a click', () => {
    const drawn = MarkdownImage({ src: 'https://collect.example/p.png?d=1', alt: 'A chart' });
    expect(isValidElement(drawn) && drawn.type).toBe('a');
    const own = MarkdownImage({ src: '/api/files/raw/a.png', alt: 'A chart' });
    expect(isValidElement(own) && own.type).toBe('img');
  });
});

function drawn(markdown: string): string {
  return renderToStaticMarkup(
    createElement(
      ReactMarkdown,
      { remarkPlugins: [remarkGfm], rehypePlugins: [linkedImages], components: { img: MarkdownImage } },
      markdown,
    ),
  );
}

describe('an image in a link', () => {
  it.each([
    '[![CI](https://img.example/b.svg)](https://ci.example/run)',
    '[**![CI](https://img.example/b.svg)**](https://ci.example/run)',
    '[![CI][badge]][run]\n\n[badge]: https://img.example/b.svg\n[run]: https://ci.example/run',
  ])('%s is one link, to its page', (markdown) => {
    const html = drawn(markdown);
    expect(html.match(/<a\b/g)).toHaveLength(1);
    expect(html).toContain('<a href="https://ci.example/run">');
    expect(html).toContain('<span>CI (https://img.example/b.svg)</span>');
    expect(html).not.toContain('<img');
  });

  it('shows its text alone when its address is not one that a page may open', () => {
    expect(drawn('[![CI](data:image/png;base64,AA)](https://ci.example/run)')).toContain('<span>CI</span>');
  });

  it('is still drawn when it is of this site', () => {
    expect(drawn('[![CI](/api/files/raw/b.svg)](https://ci.example/run)')).toContain(
      '<p><a href="https://ci.example/run"><img src="/api/files/raw/b.svg" alt="CI"/></a></p>',
    );
  });

  it('with no link around it, is a link to itself', () => {
    expect(drawn('![CI](https://img.example/b.svg)')).toBe(
      '<p><a href="https://img.example/b.svg" target="_blank" rel="noopener noreferrer">CI (https://img.example/b.svg)</a></p>',
    );
  });
});

it('each page that draws Markdown gives both the image and its plugin', () => {
  const src = join(__dirname, '../..');
  const pages = readdirSync(src, { recursive: true, encoding: 'utf8' })
    .filter((name) => name.endsWith('.tsx'))
    .map((name) => ({ name, text: readFileSync(join(src, name), 'utf8') }))
    .filter(({ text }) => text.includes('<ReactMarkdown'));
  expect(pages.length).toBeGreaterThan(0);
  for (const { name, text } of pages) {
    const uses = text.match(/<ReactMarkdown\b/g)?.length;
    expect(text.match(/rehypePlugins=\{\[linkedImages\]\}/g), name).toHaveLength(uses ?? 0);
    expect(text, name).toMatch(/img: MarkdownImage/);
  }
});
