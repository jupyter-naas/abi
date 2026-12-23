import { beforeEach, describe, expect, it } from 'vitest';
import { isSlidesWriteTool, useSlidesStore } from './slides';

describe('slides sidebar filmstrip', () => {
  beforeEach(() => {
    useSlidesStore.setState({
      sidebarView: 'decks',
      selectedIndex: 0,
      filmstrip: null,
      reorderOpenDeck: null,
    });
  });

  it('switches the sidebar between Decks and Filmstrip', () => {
    expect(useSlidesStore.getState().sidebarView).toBe('decks');
    useSlidesStore.getState().setSidebarView('filmstrip');
    expect(useSlidesStore.getState().sidebarView).toBe('filmstrip');
  });

  it('keeps the open-deck selection for the filmstrip and preview', () => {
    useSlidesStore.getState().setSelectedIndex(3);
    expect(useSlidesStore.getState().selectedIndex).toBe(3);
  });

  it('publishes the open deck for the sidebar strip', () => {
    useSlidesStore.getState().setFilmstrip({
      workspaceId: 'ws-1',
      slug: 'pitch',
      html: '<section></section>',
      disabled: false,
    });
    expect(useSlidesStore.getState().filmstrip?.slug).toBe('pitch');
    useSlidesStore.getState().setFilmstrip(null);
    expect(useSlidesStore.getState().filmstrip).toBeNull();
  });
});

describe('isSlidesWriteTool', () => {
  it('recognizes every deck-mutating tool in slides_tools.py', () => {
    for (const name of [
      'create_deck',
      'rename_deck',
      'add_slide',
      'set_slots',
      'change_layout',
      'move_slide',
      'duplicate_slide',
      'delete_slide',
    ]) {
      expect(isSlidesWriteTool(name)).toBe(true);
    }
    // Reads change nothing, and the HTML write tools are gone.
    expect(isSlidesWriteTool('read_deck')).toBe(false);
    expect(isSlidesWriteTool('list_layouts')).toBe(false);
    expect(isSlidesWriteTool('write_slides_sections')).toBe(false);
  });

  it('recognizes shipped publish results by shape, not product tool name', () => {
    const shipped = JSON.stringify({
      ok: true,
      nexus_shipped: true,
      slug: 'palantir',
      title: 'Palantir',
    });
    expect(isSlidesWriteTool('publish_deck', shipped)).toBe(true);
    expect(isSlidesWriteTool('any_custom_publish', shipped)).toBe(true);
    expect(
      isSlidesWriteTool(
        'publish_deck',
        JSON.stringify({ ok: true, nexus_shipped: false, slug: 'x' }),
      ),
    ).toBe(false);
    expect(isSlidesWriteTool('publish_deck')).toBe(false);
  });

  it('ignores read-only and unrelated tools', () => {
    expect(isSlidesWriteTool('read_slides_deck')).toBe(false);
    expect(isSlidesWriteTool('list_slides_projects')).toBe(false);
    expect(isSlidesWriteTool('web_search')).toBe(false);
    expect(isSlidesWriteTool(null)).toBe(false);
    expect(isSlidesWriteTool(undefined)).toBe(false);
  });
});

describe('the open deck, without a Coder runtime (#2207)', () => {
  it('keeps the repository and branch the API names, and no runtime state', () => {
    useSlidesStore.getState().setDeckRepo({ repoId: 'abi/team', branch: 'slides/pitch' });
    const state = useSlidesStore.getState() as unknown as Record<string, unknown>;
    expect(state.deckRepo).toEqual({ repoId: 'abi/team', branch: 'slides/pitch' });
    for (const gone of ['runtimeStatus', 'runtimeDetail', 'coderWorkspace', 'coderPhase', 'coderUiUrl', 'deckSource', 'forgejoBranch']) {
      expect(state).not.toHaveProperty(gone);
    }
  });
});
