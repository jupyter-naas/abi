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

  it('reads the workbook on a phone: its title, the workbook, and no editor, agent pane or runtime (#2114)', () => {
    const phone = src.slice(src.indexOf('if (isPhone) {'), src.indexOf('\n  if (loading) {', src.indexOf('if (isPhone) {')));
    expect(phone).toContain('<Header title={title} />');
    expect(phone).toContain('readOnly');
    expect(phone).not.toContain('menuBar');
    expect(phone).not.toContain('StatusBar');
    expect(phone).not.toContain('runtimeStatus');
    expect(src).toContain('if (!slug || isPhone) return;\n    openSheetsAgentPane(');
    // Opening, the phone shows the title and a loader: no menus, no file path.
    expect(phone).toContain('{loading ? (');
    expect(phone).not.toContain('subtitle');
    // A window widened past a phone's width starts the runtime the phone skipped.
    expect(src).toContain('if (isPhone || !runtimeSkippedRef.current) return;');
    expect(src).toContain("void loadWorkbook({ quiet: true, ensureRuntime: true });\n  }, [isPhone, loadWorkbook]);");
    expect(src).toContain("const ensureRuntime = opts?.ensureRuntime !== false && !isMobileViewport();");
  });
});
