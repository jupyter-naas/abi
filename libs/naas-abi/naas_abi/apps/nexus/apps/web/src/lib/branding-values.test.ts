import { describe, expect, it } from 'vitest';
import {
  safeBranding,
  safeCssColor,
  safeCssLength,
  safeFontFamily,
  safeFontStylesheetUrl,
  safeImageUrl,
} from './branding-values';

describe('branding values the web app puts in CSS (#904, G8)', () => {
  it('loads a font stylesheet from Google Fonts or Typekit only', () => {
    expect(safeFontStylesheetUrl('https://fonts.googleapis.com/css2?family=Inter&display=swap')).toBe(
      'https://fonts.googleapis.com/css2?family=Inter&display=swap',
    );
    expect(safeFontStylesheetUrl('https://use.typekit.net/abc.css')).toBe('https://use.typekit.net/abc.css');
    for (const url of [
      'https://attacker.test/x.css',
      'http://fonts.googleapis.com/css',
      'https://fonts.googleapis.com.attacker.test/css',
      'https://u@fonts.googleapis.com/css',
      'https://fonts.googleapis.com:8443/css',
      '//fonts.googleapis.com/css',
      'data:text/css,body{}',
      'javascript:alert(1)',
    ]) {
      expect(safeFontStylesheetUrl(url), url).toBeUndefined();
    }
  });

  it('keeps colours, lengths and font names, nothing else', () => {
    expect(safeCssColor('#22c55e')).toBe('#22c55e');
    expect(safeCssColor('rgba(0,0,0,0.5)')).toBe('rgba(0,0,0,0.5)');
    expect(safeCssColor('red; background: url(https://attacker.test)')).toBeUndefined();
    expect(safeCssColor('url(https://attacker.test)')).toBeUndefined();
    expect(safeCssLength('2.5rem 3rem 3rem')).toBe('2.5rem 3rem 3rem');
    expect(safeCssLength('12')).toBe('12');
    expect(safeCssLength('1px;}body{')).toBeUndefined();
    expect(safeFontFamily("'Open Sans', sans-serif")).toBe("'Open Sans', sans-serif");
    expect(safeFontFamily('x;}')).toBeUndefined();
  });

  it('keeps http(s) and site image URLs that cannot leave a CSS url()', () => {
    expect(safeImageUrl('https://cdn.example.com/a.png')).toBe('https://cdn.example.com/a.png');
    expect(safeImageUrl('/uploads/org-logos/a.png')).toBe('/uploads/org-logos/a.png');
    for (const url of [
      'javascript:alert(1)',
      'data:image/svg+xml;base64,AAAA',
      '//attacker.test/a.png',
      'https://x.test/a.png) , url(https://attacker.test/t',
      'https://x.test/"a.png',
    ]) {
      expect(safeImageUrl(url), url).toBeUndefined();
    }
  });

  it('drops the unsafe fields of an organization or tenant answer', () => {
    const answer = safeBranding({
      name: 'Org',
      primary_color: '#fff',
      login_card_color: 'red;}',
      font_url: 'https://attacker.test/x.css',
      font_family: 'Inter',
      login_bg_image_url: 'javascript:alert(1)',
      logo_url: '/uploads/org-logos/a.png',
      login_card_padding: '1px; color: red',
    });
    expect(answer).toEqual({
      name: 'Org',
      primary_color: '#fff',
      font_family: 'Inter',
      logo_url: '/uploads/org-logos/a.png',
    });
  });
});
