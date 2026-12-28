import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

const src = readFileSync(join(dirname(fileURLToPath(import.meta.url)), 'page.tsx'), 'utf8');

describe('sections editor page', () => {
  it('publishes the outline to the sidebar and keeps section actions on the menus', () => {
    expect(src).not.toContain("from '@/components/documents/documents-filmstrip'");
    expect(src).toContain('setOutline');
    expect(src).toContain('setReorderOpenDocument');
    expect(src).toContain('onInsert={insertBlock}');
    expect(src).toContain('applyDocumentCommands');
    expect(src).toContain('onDuplicateSection');
    expect(src).toContain('onDeleteSection');
    expect(src).toContain('onExportHtml');
    expect(src).toContain("from '@/components/monaco/monaco-editor'");
    expect(src).not.toContain('@monaco-editor/react');
    expect(src).toContain("pushOfficeCreate(router, 'document'");
    expect(src).not.toContain('setCreating(true)');
  });

  it('acknowledges only the saved revision through the shared save queue', () => {
    expect(src).toContain("from '@/lib/office-save-queue'");
    expect(src).toContain('createOfficeSaveQueue(');
    expect(src).toContain('queue.dispose()');
    expect(src).toContain("outcome.status === 'stale' || queue !== saveQueueRef.current");
    expect(src).toContain('setDirty(queue.isDirty())');
    expect(src.match(/saveQueueRef\.current\?\.edit\(/g)?.length).toBe(2);
  });

  it('reads the document on a phone: its title and the document, no editor, agent pane or runtime (#2114)', () => {
    const phone = src.slice(src.indexOf('if (isPhone) {'), src.indexOf('\n  if (loading) {', src.indexOf('if (isPhone) {')));
    expect(phone).toContain('<OfficeReadPage title={title} loading={loading}');
    expect(phone).toContain('<DocumentsPreviewFrame\n          read\n');
    expect(phone).toContain('<OfficeReadFooter noun="document" />');
    expect(phone).not.toContain('menuBar');
    expect(src).toContain('if (!slug || isPhone) return;\n    openDocumentsAgentPane(');
    expect(src).toContain('const ensureRuntime = wantsRuntime && !isMobileViewport();');
    // A window widened past a phone's width starts the runtime the phone skipped.
    expect(src).toContain('if (isPhone || !runtimeSkippedRef.current) return;');
    expect(src).toContain("void loadDocument({ quiet: true, ensureRuntime: true });\n  }, [isPhone, loadDocument]);");
  });

  it('saves on the revision it read and keeps the draft when the document changed elsewhere (#1301)', () => {
    expect(src).toContain('base: revision.base(),');
    expect(src).toContain('await run(revision.base())');
    // Every load and every change made by the server moves the revision.
    expect(src).toContain("revision.load(document.commit_sha ?? '')");
    expect(src).toContain('if (result.commit_sha) revision.load(result.commit_sha);');
    // No save, automatic or not, until the person picks a version.
    expect(src).toMatch(/revision\.inConflict\(\)\) return;/);
    expect(src).toContain('<OfficeConflictNotice\n          noun="document"');
    expect(src).toContain('revision.keepMine();\n            void save();');
    // A reload nobody asked for never replaces edits made while it ran.
    expect(src).toContain('void loadDocument({ quiet: true, ensureRuntime: false, keepEdits: true });');
  });
});
