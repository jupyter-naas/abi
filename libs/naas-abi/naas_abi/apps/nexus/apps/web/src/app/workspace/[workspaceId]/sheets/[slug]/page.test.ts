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
});
