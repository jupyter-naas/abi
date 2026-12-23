import { describe, expect, it } from 'vitest';
import {
  clampSlideIndex,
  parseSlidesOutline,
  slideLayoutFromAttrs,
} from './slides-outline';

const SAMPLE = `<!DOCTYPE html><html><body>
<main class="deck">
<section id="slide-cover" class="slide cover">
  <h1>Presentation Title &amp; Overview</h1>
</section>
<section class="slide section-divider">
  <div class="divider-title">Context</div>
</section>
<section id="slide-agenda" class="slide" data-layout="content">
  <h1>Agenda</h1>
</section>
</main></body></html>`;

describe('parseSlidesOutline', () => {
  it('lists sections with id, title, and layout', () => {
    const slides = parseSlidesOutline(SAMPLE);
    expect(slides).toHaveLength(3);
    expect(slides[0]).toEqual({
      index: 0,
      id: 'slide-cover',
      title: 'Presentation Title & Overview',
      layout: 'cover',
    });
    expect(slides[1].title).toBe('Context');
    expect(slides[1].layout).toBe('section-divider');
    expect(slides[2].id).toBe('slide-agenda');
    expect(slides[2].layout).toBe('content');
  });

  it('names a slide on layouts by its deck.json id and its title slot', () => {
    const [slide] = parseSlidesOutline(
      '<section class="slide slide--one-column" id="slide-s4" data-slide-id="s4" data-layout="one-column">' +
        '<div class="slot slot--title" data-slot="title" data-kind="title" data-fit><h2 class="el-title" data-fill>Revenue <strong>grew</strong></h2></div></section>',
    );
    expect(slide.id).toBe('s4');
    expect(slide.title).toBe('Revenue grew');
  });

  it('returns an empty list for empty html', () => {
    expect(parseSlidesOutline('')).toEqual([]);
  });
});

describe('slideLayoutFromAttrs', () => {
  it('prefers data-layout, then seed classes', () => {
    expect(slideLayoutFromAttrs('class="slide cover"')).toBe('cover');
    expect(slideLayoutFromAttrs('data-layout="blank" class="slide"')).toBe('content');
  });
});

describe('clampSlideIndex', () => {
  it('keeps the selection inside the filmstrip', () => {
    expect(clampSlideIndex(4, 3)).toBe(2);
    expect(clampSlideIndex(-1, 3)).toBe(0);
    expect(clampSlideIndex(1, 0)).toBe(0);
  });
});
