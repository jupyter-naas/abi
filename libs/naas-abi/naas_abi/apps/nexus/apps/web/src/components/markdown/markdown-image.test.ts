import { isValidElement } from 'react';
import { describe, expect, it } from 'vitest';

import { isOwnImage, MarkdownImage } from './markdown-image';

describe('an image in Markdown', () => {
  it.each(['/api/files/a.png', 'shot.png', './shot.png?x=1'])('%s is of this site', (src) => {
    expect(isOwnImage(src)).toBe(true);
  });

  it.each([
    'https://collect.example/p.png?d=secret',
    '//collect.example/p.png',
    '/\\collect.example/p.png',
    'https:collect.example/p.png',
    ' https://collect.example/p.png',
    'data:image/png;base64,AA',
  ])('%s is not', (src) => {
    expect(isOwnImage(src)).toBe(false);
  });

  it('draws one of another host as a link, which loads nothing until a click', () => {
    const drawn = MarkdownImage({ src: 'https://collect.example/p.png?d=1', alt: 'A chart' });
    expect(isValidElement(drawn) && drawn.type).toBe('a');
    const own = MarkdownImage({ src: '/api/files/a.png', alt: 'A chart' });
    expect(isValidElement(own) && own.type).toBe('img');
  });
});
