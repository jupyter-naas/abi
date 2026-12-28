import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

const src = readFileSync(join(dirname(fileURLToPath(import.meta.url)), 'page.tsx'), 'utf8');

describe('sheets editor page', () => {
  it('publishes tab strip state to the sidebar and wires tab + XLSX actions on the menus', () => {
    expect(src).not.toContain('SheetsFilmstrip');
    expect(src).toContain('setFilmstrip');
    expect(src).toContain('setReorderOpenWorkbook');
    expect(src).toContain('onInsertTab');
    expect(src).toContain('onDuplicateTab');
    expect(src).toContain('onDeleteTab');
    expect(src).toContain('onExportXlsx');
    expect(src).toContain('onExportHtml');
    expect(src).not.toContain('onExportPptx');
    expect(src).not.toContain('exportPptx');
    expect(src).toContain("from '@/components/monaco/monaco-editor'");
    expect(src).not.toContain('@monaco-editor/react');
  });

  it('reads the workbook on a phone: its title and the workbook, no editor, agent pane or runtime (#2114)', () => {
    const phone = src.slice(src.indexOf('if (isPhone) {'), src.indexOf('\n  if (loading) {', src.indexOf('if (isPhone) {')));
    expect(phone).toContain('<OfficeReadPage title={title} loading={loading}');
    expect(phone).toContain('<WorkbookGrid\n          key={slug}\n          readOnly\n');
    expect(phone).not.toContain('menuBar');
    expect(src).toContain('if (!slug || isPhone) return;\n    openSheetsAgentPane(');
    expect(src).toContain('const ensureRuntime = wantsRuntime && !isMobileViewport();');
    // A window widened past a phone's width starts the runtime the phone skipped.
    expect(src).toContain('if (isPhone || !runtimeSkippedRef.current) return;');
    expect(src).toContain("void loadWorkbook({ quiet: true, ensureRuntime: true });\n  }, [isPhone, loadWorkbook]);");
  });

  it('saves on the revision it read and keeps the draft when the workbook changed elsewhere (#1301)', () => {
    expect(src).toContain('base: revision.base(),');
    expect(src).toContain('await run(revision.base())');
    // Every load and every change made by the server moves the revision.
    expect(src).toContain("revision.load(workbook.commit_sha ?? '')");
    expect(src).toContain('if (result.commit_sha) revision.load(result.commit_sha);');
    // No save, automatic or not, until the person picks a version.
    expect(src).toMatch(/revision\.inConflict\(\)\) return;/);
    expect(src).toContain('<OfficeConflictNotice\n          noun="workbook"');
    expect(src).toContain('revision.keepMine();\n            void save();');
    // A reload nobody asked for never replaces edits made while it ran.
    expect(src).toContain('void loadWorkbook({ quiet: true, ensureRuntime: false, keepEdits: true });');
  });
});
