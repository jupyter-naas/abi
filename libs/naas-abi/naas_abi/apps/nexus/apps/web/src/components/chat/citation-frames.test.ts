import { describe, expect, it } from 'vitest';

import { isPdfUrl } from './citation-frames';

describe('isPdfUrl', () => {
  it('recognises a PDF by its path, not its query', () => {
    expect(isPdfUrl('https://example.org/a/b.PDF')).toBe(true);
    expect(isPdfUrl('https://api.nexus.example.com/api/files/report.pdf?scope=workspace')).toBe(true);
    expect(isPdfUrl('https://example.org/a?file=b.pdf')).toBe(false);
    expect(isPdfUrl('https://example.org/article')).toBe(false);
  });
});
