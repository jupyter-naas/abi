import { beforeEach, describe, expect, it } from 'vitest';

import { useDocumentsStore } from './documents';
import { useSlidesStore } from './slides';
import { useWorkspaceStore } from './workspace';

describe('pane send workspace scoping', () => {
  beforeEach(() => {
    useWorkspaceStore.setState({
      currentWorkspaceId: 'ws-a',
      conversations: [],
      activeConversationId: null,
      paneConversationId: null,
      paneOpenTabIds: [],
      slidesPaneConversationByKey: {},
      documentsPaneConversationByKey: {},
      selectedAgent: 'agent-main',
      paneAgent: 'agent-pane',
    });
  });

  it('drops leftover office slugs when switching workspace', () => {
    useSlidesStore.setState({
      selectedSlug: 'deck-from-a',
      selectedTitle: 'Deck from A',
      filmstrip: {
        workspaceId: 'ws-a',
        slug: 'deck-from-a',
        html: '<html></html>',
        disabled: false,
      },
    });
    useDocumentsStore.setState({
      selectedSlug: 'doc-from-a',
      selectedTitle: 'Doc from A',
      outline: {
        workspaceId: 'ws-a',
        slug: 'doc-from-a',
        html: '<html></html>',
        disabled: false,
      },
    });

    useWorkspaceStore.getState().setCurrentWorkspace('ws-b');

    expect(useSlidesStore.getState().selectedSlug).toBeNull();
    expect(useSlidesStore.getState().filmstrip).toBeNull();
    expect(useDocumentsStore.getState().selectedSlug).toBeNull();
    expect(useDocumentsStore.getState().outline).toBeNull();
  });

  it('clears pane conversation when switching workspace', () => {
    const paneId = useWorkspaceStore.getState().createConversation(undefined, { surface: 'pane' });
    expect(useWorkspaceStore.getState().paneConversationId).toBe(paneId);
    expect(useWorkspaceStore.getState().paneOpenTabIds).toContain(paneId);

    useWorkspaceStore.getState().setCurrentWorkspace('ws-b');

    expect(useWorkspaceStore.getState().currentWorkspaceId).toBe('ws-b');
    expect(useWorkspaceStore.getState().paneConversationId).toBeNull();
    expect(useWorkspaceStore.getState().paneOpenTabIds).toEqual([]);
    expect(useWorkspaceStore.getState().activeConversationId).toBeNull();
  });

  // #1967: the open pane kept the previous workspace's agent and sent with it.
  it('closes the pane and forgets its agent when switching workspace', () => {
    useWorkspaceStore.setState({ contextPanelOpen: true });
    useWorkspaceStore.getState().setPaneAgent('agent-of-a', true);
    useWorkspaceStore.getState().createConversation(undefined, { surface: 'pane' });

    useWorkspaceStore.getState().setCurrentWorkspace('ws-b');

    const ws = useWorkspaceStore.getState();
    expect(ws.contextPanelOpen).toBe(false);
    expect(ws.paneAgent).toBe('');
    expect(ws.paneAgentExplicitlySelected).toBe(false);
    expect(ws.paneConversationId).toBeNull();
    expect(ws.paneOpenTabIds).toEqual([]);
  });

  it('keeps the pane open on its agent when the workspace does not change', () => {
    useWorkspaceStore.setState({ contextPanelOpen: true });
    useWorkspaceStore.getState().setPaneAgent('agent-of-a', true);

    useWorkspaceStore.getState().setCurrentWorkspace('ws-a');

    const ws = useWorkspaceStore.getState();
    expect(ws.contextPanelOpen).toBe(true);
    expect(ws.paneAgent).toBe('agent-of-a');
    expect(ws.paneAgentExplicitlySelected).toBe(true);
  });

  it('resets the pane on every other way the current workspace changes', () => {
    const open = () => {
      useWorkspaceStore.setState({
        contextPanelOpen: true,
        paneAgent: 'agent-of-a',
        paneAgentExplicitlySelected: true,
        paneConversationId: 'conv-a',
        paneOpenTabIds: ['conv-a'],
      });
    };
    const expectReset = () => {
      const ws = useWorkspaceStore.getState();
      expect(ws.contextPanelOpen).toBe(false);
      expect(ws.paneAgent).toBe('');
      expect(ws.paneConversationId).toBeNull();
      expect(ws.paneOpenTabIds).toEqual([]);
    };

    open();
    useWorkspaceStore.getState().selectWorkspace('ws-b');
    expect(useWorkspaceStore.getState().currentWorkspaceId).toBe('ws-b');
    expectReset();

    open();
    useWorkspaceStore.getState().createWorkspace('Fresh');
    expectReset();

    open();
    const created = useWorkspaceStore.getState().currentWorkspaceId as string;
    useWorkspaceStore.getState().deleteWorkspace(created);
    expectReset();
  });

  it('keeps pane conversation when setCurrentWorkspace is a no-op same id', () => {
    const paneId = useWorkspaceStore.getState().createConversation(undefined, { surface: 'pane' });
    useWorkspaceStore.getState().setCurrentWorkspace('ws-a');
    expect(useWorkspaceStore.getState().paneConversationId).toBe(paneId);
  });

  it('stamps a pane draft with the open slides slug', () => {
    useWorkspaceStore.setState({
      slidesPaneConversationByKey: {},
    });
    const id = useWorkspaceStore.getState().createConversation(undefined, {
      surface: 'pane',
      slidesSlug: 'deck-a',
    });
    const conv = useWorkspaceStore.getState().conversations.find((c) => c.id === id);
    expect(conv?.slidesSlug).toBe('deck-a');
    expect(useWorkspaceStore.getState().slidesPaneConversationByKey['ws-a::deck-a']).toBe(id);
  });

  it('binds a Sheets draft to its workbook', () => {
    useWorkspaceStore.setState({ sheetsPaneConversationByKey: {} });
    const id = useWorkspaceStore.getState().createConversation(undefined, {
      surface: 'pane', sheetsSlug: 'budget',
    });
    expect(useWorkspaceStore.getState().conversations.find(c => c.id === id)?.sheetsSlug).toBe('budget');
    expect(useWorkspaceStore.getState().sheetsPaneConversationByKey['ws-a::budget']).toBe(id);
  });

  it('stamps a pane draft with the open documents slug', () => {
    useWorkspaceStore.setState({
      documentsPaneConversationByKey: {},
    });
    const id = useWorkspaceStore.getState().createConversation(undefined, {
      surface: 'pane',
      documentsSlug: 'doc-a',
    });
    const conv = useWorkspaceStore.getState().conversations.find((c) => c.id === id);
    expect(conv?.documentsSlug).toBe('doc-a');
    expect(useWorkspaceStore.getState().documentsPaneConversationByKey['ws-a::doc-a']).toBe(id);
  });

  it('creates pane drafts in the current workspace so send can find them', () => {
    const id = useWorkspaceStore.getState().createConversation(undefined, { surface: 'pane' });
    const conv = useWorkspaceStore.getState().conversations.find((c) => c.id === id);
    expect(conv?.workspaceId).toBe('ws-a');
    expect(conv?.isDraft).toBe(true);
    expect(useWorkspaceStore.getState().getWorkspaceConversations().some((c) => c.id === id)).toBe(
      true
    );
  });
});
