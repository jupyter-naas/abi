import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

const src = readFileSync(join(dirname(fileURLToPath(import.meta.url)), 'page.tsx'), 'utf8');

describe('slides editor page', () => {
  it('publishes the filmstrip to the sidebar and keeps slide actions on the menus', () => {
    expect(src).not.toContain('SlidesFilmstrip');
    expect(src).toContain('setFilmstrip');
    expect(src).toContain('setReorderOpenDeck');
    expect(src).toContain('onInsertSlide');
    expect(src).toContain('onDuplicateSlide');
    expect(src).toContain('onDeleteSlide');
    expect(src).toContain('onExportHtml');
    expect(src).toContain("from '@/components/monaco/monaco-editor'");
    expect(src).not.toContain('@monaco-editor/react');
  });

  it('acknowledges only the saved revision through the shared save queue', () => {
    expect(src).toContain("from '@/lib/office-save-queue'");
    expect(src).toContain('createOfficeSaveQueue(');
    expect(src).toContain('queue.dispose()');
    expect(src).toContain("outcome.status === 'stale' || queue !== saveQueueRef.current");
    expect(src).toContain('setDirty(queue.isDirty())');
    expect(src.match(/saveQueueRef\.current\?\.edit\(/g)?.length).toBe(2);
  });

  it('reads the deck on a phone: its title and the deck, no editor, agent pane or runtime (#2114)', () => {
    const phone = src.slice(src.indexOf('if (isPhone) {'), src.indexOf('\n  if (loading) {', src.indexOf('if (isPhone) {')));
    expect(phone).toContain('<OfficeReadPage title={title} loading={loading}');
    expect(phone).toContain('<SlidesPreviewFrame\n          read\n');
    expect(phone).toContain('<OfficeReadFooter noun="deck" />');
    expect(phone).not.toContain('menuBar');
    expect(src).toContain('if (!slug || isPhone) return;\n    openSlidesAgentPane(');
    expect(src).toContain('const ensureRuntime = wantsRuntime && !isMobileViewport();');
    // A window widened past a phone's width starts the runtime the phone skipped.
    expect(src).toContain('if (isPhone || !runtimeSkippedRef.current) return;');
    expect(src).toContain("void loadDeck({ quiet: true, ensureRuntime: true });\n  }, [isPhone, loadDeck]);");
  });
});
