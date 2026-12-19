import { beforeEach, describe, expect, it } from 'vitest';
import { useWorkspaceStore } from '@/stores/workspace';
import { closeShellPane, nextPaneOrder, panesToClose, type ShellPane } from './shell-panes';

const none: Record<ShellPane, boolean> = { column: false, activity: false, ai: false };
const widths: Record<ShellPane, number> = { column: 256, activity: 320, ai: 440 };

describe('nextPaneOrder', () => {
  it('puts a pane that just opened first', () => {
    expect(nextPaneOrder(['column'], { ...none, column: true, activity: true })).toEqual(['activity', 'column']);
  });

  it('drops closed panes and keeps the others in place', () => {
    expect(nextPaneOrder(['ai', 'activity', 'column'], { ...none, ai: true, column: true })).toEqual(['ai', 'column']);
  });

  it('orders panes that open together: the Abi pane, then Activity, then the column', () => {
    expect(nextPaneOrder([], { column: true, activity: true, ai: true })).toEqual(['ai', 'activity', 'column']);
  });
});

describe('panesToClose', () => {
  it('keeps one drawer on a tablet: the newest', () => {
    expect(panesToClose(['ai', 'column'], widths, 712, true)).toEqual(['column']);
    expect(panesToClose(['column'], widths, 712, true)).toEqual([]);
  });

  it('at 1024 px, keeps two panes only while the content keeps 480 px', () => {
    // 1024 - 56 (dock) = 968 right of the dock: 488 px for panes.
    expect(panesToClose(['activity', 'column'], widths, 968, false)).toEqual(['column']);
    expect(panesToClose(['ai', 'activity'], widths, 968, false)).toEqual(['activity']);
    expect(panesToClose(['column'], widths, 968, false)).toEqual([]);
  });

  it('changes nothing on a wide screen where the panes fit', () => {
    // 1440 - 56 = 1384: 904 px for panes.
    expect(panesToClose(['activity', 'column'], widths, 1384, false)).toEqual([]);
    expect(panesToClose(['ai', 'activity'], widths, 1384, false)).toEqual([]);
  });

  it('closes the oldest of three panes that do not fit together', () => {
    expect(panesToClose(['column', 'activity', 'ai'], widths, 1384, false)).toEqual(['ai']);
  });

  it('always keeps the newest pane, however narrow the screen', () => {
    expect(panesToClose(['ai'], { ...widths, ai: 720 }, 968, false)).toEqual([]);
  });
});

describe('closeShellPane', () => {
  beforeEach(() => {
    useWorkspaceStore.setState({
      activePanelSection: null,
      panelSectionBeforePane: null,
      contextPanelOpen: false,
      activityPanelOpen: false,
    });
  });

  it('closes the Abi pane without giving back the column it closed', () => {
    useWorkspaceStore.setState({ activePanelSection: 'files' });
    useWorkspaceStore.getState().setContextPanelOpen(true);
    expect(useWorkspaceStore.getState().panelSectionBeforePane).toBe('files');

    closeShellPane('ai');

    const state = useWorkspaceStore.getState();
    expect(state.contextPanelOpen).toBe(false);
    expect(state.activePanelSection).toBeNull();
  });

  it('leaves a column opened over the Abi pane open', () => {
    useWorkspaceStore.setState({ contextPanelOpen: true, activePanelSection: 'chat' });
    closeShellPane('ai');
    expect(useWorkspaceStore.getState().activePanelSection).toBe('chat');
  });

  it('closes the column and the Activity pane', () => {
    useWorkspaceStore.setState({ activePanelSection: 'files', activityPanelOpen: true });
    closeShellPane('column');
    closeShellPane('activity');
    expect(useWorkspaceStore.getState()).toMatchObject({ activePanelSection: null, activityPanelOpen: false });
  });
});
