import { beforeEach, describe, expect, it } from 'vitest';

import { useWorkspaceStore } from './workspace';

const store = () => useWorkspaceStore.getState();

describe('the chat pane frees the screen', () => {
  beforeEach(() => {
    useWorkspaceStore.setState({
      contextPanelOpen: false,
      activePanelSection: 'graph',
      panelSectionBeforePane: null,
    });
  });

  it('closes the left column when it opens, and gives it back when it closes', () => {
    store().toggleContextPanel();
    expect(store().contextPanelOpen).toBe(true);
    expect(store().activePanelSection).toBeNull();

    store().setContextPanelOpen(false);
    expect(store().contextPanelOpen).toBe(false);
    expect(store().activePanelSection).toBe('graph');
  });

  it('leaves a column the user opened while the pane was open', () => {
    store().setContextPanelOpen(true);
    store().setActivePanelSection('files');

    store().toggleContextPanel();
    expect(store().activePanelSection).toBe('files');
  });

  it("gives back the column of the page reached while the pane was open", () => {
    store().setContextPanelOpen(true);

    expect(store().deferPanelToPane('ontology')).toBe(true);
    expect(store().activePanelSection).toBeNull();

    store().setContextPanelOpen(false);
    expect(store().activePanelSection).toBe('ontology');
  });

  it('forgets the column it held once the user picks or closes one', () => {
    store().setContextPanelOpen(true);
    store().setActivePanelSection('ontology');
    store().setActivePanelSection(null);

    store().setContextPanelOpen(false);
    expect(store().activePanelSection).toBeNull();
  });

  it('still gives it back after a look at the Workspaces picker', () => {
    store().setContextPanelOpen(true);
    store().setActivePanelSection('workspaces');
    store().closeWorkspacesPanel();

    store().setContextPanelOpen(false);
    expect(store().activePanelSection).toBe('graph');
  });

  it('lets a route open its column when the pane holds none', () => {
    useWorkspaceStore.setState({ activePanelSection: null });
    store().setContextPanelOpen(true);

    expect(store().deferPanelToPane('ontology')).toBe(false);
  });

  it('leaves the Workspaces picker as it is, and an open pane opened again', () => {
    useWorkspaceStore.setState({ activePanelSection: 'workspaces' });
    store().setContextPanelOpen(true);
    expect(store().activePanelSection).toBe('workspaces');

    useWorkspaceStore.setState({ activePanelSection: null, panelSectionBeforePane: 'graph' });
    store().setContextPanelOpen(true);
    expect(store().panelSectionBeforePane).toBe('graph');
  });

  it('saves the column the pane closed as the one to show after a reload', () => {
    const partialize = useWorkspaceStore.persist.getOptions().partialize!;
    store().setContextPanelOpen(true);

    expect((partialize(store()) as { activePanelSection: string | null }).activePanelSection).toBe('graph');
  });
});
