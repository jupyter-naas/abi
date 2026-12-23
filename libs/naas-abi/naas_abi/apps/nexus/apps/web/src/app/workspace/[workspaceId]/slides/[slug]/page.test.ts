import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

const src = readFileSync(join(dirname(fileURLToPath(import.meta.url)), 'page.tsx'), 'utf8');

describe('slides editor page', () => {
  it('publishes the filmstrip to the sidebar, flags failing slides, keeps slide actions on the menus', () => {
    expect(src).not.toContain('SlidesFilmstrip');
    expect(src).toContain('setFilmstrip');
    expect(src).toContain('failing: failingSlides(report)');
    expect(src).toContain('setReorderOpenDeck');
    expect(src).toContain('onInsertSlide');
    expect(src).toContain('onDuplicateSlide');
    expect(src).toContain('onDeleteSlide');
    expect(src).toContain('onChangeLayout');
    expect(src).toContain('onPublish');
    expect(src).toContain('onExportHtml');
    expect(src).toContain("from '@/components/monaco/monaco-editor'");
    expect(src).not.toContain('@monaco-editor/react');
  });

  it('saves deck.json through the shared save queue on its base, never HTML (#2207)', () => {
    expect(src).toContain("from '@/lib/office-save-queue'");
    expect(src).toContain('createOfficeSaveQueue(');
    expect(src).toContain('queue.dispose()');
    expect(src).toContain("outcome.status === 'stale' || queue !== saveQueueRef.current");
    expect(src).toContain('setDirty(queue.isDirty())');
    expect(src).toContain('saveDeckDocument(workspaceId, slug, JSON.parse(content) as DeckDocument, baseRef.current)');
    expect(src).not.toContain("method: 'PUT'");
    expect(src).not.toContain('applySlidesTextEdits');
  });

  it('shows a refused save on the slides and reloads calmly on a conflict', () => {
    expect(src).toContain('failure instanceof DeckRejectedError');
    expect(src).toContain('setReport(failure.report)');
    expect(src).toContain('report={marks}');
    expect(src).toContain('failure instanceof DeckConflictError');
    expect(src).toContain("setStatus(msg('slides.editor.conflict'))");
  });

  it('reads the deck on a phone: its title and the deck, no editor or agent pane (#2114)', () => {
    const phone = src.slice(src.indexOf('if (isPhone) {'), src.indexOf('\n  if (loading) {', src.indexOf('if (isPhone) {')));
    expect(phone).toContain('<OfficeReadPage title={title} loading={loading}');
    expect(phone).toContain('<SlidesPreviewFrame\n          read\n');
    expect(phone).toContain('<OfficeReadFooter noun="deck" />');
    expect(phone).not.toContain('menuBar');
    expect(phone).not.toContain('slotEdit');
    expect(src).toContain('if (!slug || isPhone) return;\n    openSlidesAgentPane(');
  });

  it("starts no Coder runtime and guesses no repository: the API names the deck's (#2209)", () => {
    expect(src).not.toContain('/runtime');
    expect(src).not.toContain('ensureSlidesRuntime');
    expect(src).not.toContain('setRuntimeStatus');
    expect(src).not.toContain('coderWorkspace');
    expect(src).not.toContain("deck.source === 'sidecar'");
    expect(src).not.toContain('`slides/${slug}`');
    expect(src).toContain('setDeckRepo({ repoId: proj.repo_id ?? null, branch: proj.branch })');
  });

  it('keeps a deck made before layouts read-only, with a quiet notice', () => {
    expect(src).toContain('data-testid="slides-read-only"');
    expect(src).toContain("te('legacy')");
    expect(src).toContain('readOnly: !onLayouts');
    expect(src).toContain('slideActionsDisabled = mutating || loading || !onLayouts');
  });
});
