import { testTranslator } from '@/i18n/testing';
import { describe, expect, it } from 'vitest';
import {
  clampSectionIndex,
  DOCUMENT_PARAGRAPH_STYLES,
  insertHeadingHtml,
  insertPageBreakHtml,
  paragraphStyleFromHeadingTag,
  parseDocumentsHeadingOutline,
  parseDocumentsOutline,
  parseDocumentsSectionOutline,
  sectionLayoutFromAttrs,
} from './documents-outline';

const SAMPLE = `<!DOCTYPE html><html><body>
<main class="document">
<section id="section-cover" class="section cover">
  <h1>Presentation Title &amp; Overview</h1>
</section>
<section class="section section-divider">
  <div class="divider-title">Context</div>
</section>
<section id="section-agenda" class="section" data-layout="content">
  <h1>Agenda</h1>
</section>
</main></body></html>`;

describe('parseDocumentsOutline', () => {
  it('lists headings in the prose flow', () => {
    const headings = parseDocumentsOutline(SAMPLE);
    expect(headings.map((row) => row.title)).toEqual([
      'Presentation Title & Overview',
      'Agenda',
    ]);
    expect(parseDocumentsSectionOutline(SAMPLE)).toHaveLength(3);
    expect(parseDocumentsHeadingOutline(SAMPLE)).toHaveLength(2);
    expect(parseDocumentsHeadingOutline(SAMPLE)[0].tag).toBe('h1');
  });

  it('inserts a heading inside doc-body, not after the footer', () => {
    const seeded = `<main class="document"><section class="page">
<div class="doc-body"><h2>Findings</h2><h3>Shaded</h3></div>
<footer class="doc-footer"><span class="doc-footer-title">Document title, industry or service line</span></footer>
</section></main>`;
    const next = insertHeadingHtml(seeded, 1, 'Synthese');
    const footerAt = next.toLowerCase().indexOf('<footer');
    expect(next.indexOf('Synthese')).toBeGreaterThan(-1);
    expect(next.indexOf('Synthese')).toBeLessThan(footerAt);
  });

  it('inserts a page-break after a heading block', () => {
    const next = insertPageBreakHtml(SAMPLE, 0);
    expect(next).toContain('data-nexus-page-break');
    expect(next.indexOf('Presentation Title')).toBeLessThan(next.indexOf('data-nexus-page-break'));
  });

  it('returns an empty list for empty html', () => {
    expect(parseDocumentsOutline('')).toEqual([]);
  });

  it('uses h2 when a page block has no h1', () => {
    const html =
      '<main class="document"><section class="page cover"><h1>Document Title</h1></section><section class="page"><h2>Introduction</h2><p>Body</p></section></main>';
    const sections = parseDocumentsOutline(html);
    expect(sections).toHaveLength(2);
    expect(sections[0].title).toBe('Document Title');
    expect(sections[1].title).toBe('Introduction');
  });
});

describe('sectionLayoutFromAttrs', () => {
  it('prefers data-layout, then seed classes', () => {
    expect(sectionLayoutFromAttrs('class="section cover"')).toBe('cover');
    expect(sectionLayoutFromAttrs('data-layout="blank" class="section"')).toBe('content');
  });
});

describe('paragraph styles', () => {
  it('lists the picker names and maps heading tags', () => {
    const t = testTranslator();
    expect(DOCUMENT_PARAGRAPH_STYLES.map((item) => t(`documents.paragraphStyles.${item.id}`))).toEqual([
      'Normal text',
      'Title',
      'Subtitle',
      'Heading 1',
      'Heading 2',
      'Heading 3',
    ]);
    expect(paragraphStyleFromHeadingTag('h1')).toBe('title');
    expect(paragraphStyleFromHeadingTag('h2')).toBe('heading1');
    expect(paragraphStyleFromHeadingTag('h3')).toBe('heading2');
    expect(paragraphStyleFromHeadingTag('h4')).toBe('heading3');
  });
});

describe('clampSectionIndex', () => {
  it('keeps the selection inside the outline', () => {
    expect(clampSectionIndex(4, 3)).toBe(2);
    expect(clampSectionIndex(-1, 3)).toBe(0);
    expect(clampSectionIndex(1, 0)).toBe(0);
  });
});
