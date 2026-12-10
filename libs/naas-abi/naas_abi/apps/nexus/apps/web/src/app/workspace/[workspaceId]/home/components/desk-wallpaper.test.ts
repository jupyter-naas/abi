import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { DeskWallpaper } from './desk-wallpaper';

const render = (imageUrl?: string) =>
  renderToStaticMarkup(createElement(DeskWallpaper, { imageUrl, className: 'absolute inset-0' }));

describe('DeskWallpaper', () => {
  it('shows a wallpaper as it is, with no accent colour over or under it', () => {
    const html = render('https://example.test/wallpaper.jpg');

    expect(html).toContain('wallpaper.jpg');
    expect(html).not.toContain('bg-workspace-accent');
  });

  it('falls back to the light accent tint when there is no wallpaper', () => {
    const html = render();

    expect(html).toContain('bg-workspace-accent-30');
    expect(html).not.toContain('background-image');
  });
});
