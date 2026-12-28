import { describe, expect, it } from 'vitest';

import {
  isWorkspaceHome,
  pageSection,
  panelFromPathChange,
  panelSectionOnPage,
  panelSectionToOpen,
} from './home-route';

describe('isWorkspaceHome', () => {
  it('is the Home route of the current workspace', () => {
    expect(isWorkspaceHome('/workspace/ws-1/home', 'ws-1')).toBe(true);
    expect(isWorkspaceHome('/workspace/ws-1/home/anything', 'ws-1')).toBe(true);
  });

  it('is not another route, another workspace, or a lookalike', () => {
    expect(isWorkspaceHome('/workspace/ws-1/chat', 'ws-1')).toBe(false);
    expect(isWorkspaceHome('/workspace/ws-2/home', 'ws-1')).toBe(false);
    expect(isWorkspaceHome('/workspace/ws-1/homepage', 'ws-1')).toBe(false);
    expect(isWorkspaceHome(null, 'ws-1')).toBe(false);
    expect(isWorkspaceHome('/workspace/ws-1/home', null)).toBe(false);
  });
});

describe('panelSectionOnPage', () => {
  it('shows no section column on Home, whatever the store holds', () => {
    for (const section of ['chat', 'files', 'apps', 'slides'] as const) {
      expect(panelSectionOnPage(section, '/workspace/ws-1/home', 'ws-1')).toBeNull();
    }
  });

  it('keeps the Workspaces panel the workspace mark opens over Home', () => {
    expect(panelSectionOnPage('workspaces', '/workspace/ws-1/home', 'ws-1')).toBe('workspaces');
  });

  it('leaves every other page alone', () => {
    expect(panelSectionOnPage('chat', '/workspace/ws-1/chat', 'ws-1')).toBe('chat');
    expect(panelSectionOnPage(null, '/workspace/ws-1/chat', 'ws-1')).toBeNull();
  });
});

describe('panelFromPathChange', () => {
  const chat = '/workspace/ws-1/chat';
  const files = '/workspace/ws-1/files';

  it('opens the page\'s column on a first load when none was chosen yet (#2115)', () => {
    // /code/new straight from a link, in a browser that never had a column open.
    expect(
      panelFromPathChange({
        previousPath: null,
        pathname: '/workspace/ws-1/code/new',
        urlSection: 'code',
        keepPanelClosed: false,
        currentPanel: null,
        lastPanel: null,
      }),
    ).toBe('code');
  });

  it('keeps a closed column on refresh of the same page', () => {
    expect(
      panelFromPathChange({
        previousPath: null,
        pathname: chat,
        urlSection: 'chat',
        keepPanelClosed: false,
        currentPanel: null,
        lastPanel: 'chat',
      }),
    ).toBe('keep');
  });

  it('turns an open column to the page on first load, not to the section stored before', () => {
    expect(
      panelFromPathChange({
        previousPath: null,
        pathname: files,
        urlSection: 'files',
        keepPanelClosed: false,
        currentPanel: 'chat',
        lastPanel: 'chat',
      }),
    ).toBe('files');
  });

  it('opens the new section when navigating after the first paint', () => {
    expect(
      panelFromPathChange({
        previousPath: chat,
        pathname: files,
        urlSection: 'files',
        keepPanelClosed: false,
        currentPanel: null,
        lastPanel: 'chat',
      }),
    ).toBe('files');
  });

  it('closes the column on Home, unless Workspaces is sitting over it', () => {
    expect(
      panelFromPathChange({
        previousPath: chat,
        pathname: '/workspace/ws-1/home',
        urlSection: 'home',
        keepPanelClosed: false,
        currentPanel: 'chat',
        lastPanel: 'chat',
      }),
    ).toBeNull();
    expect(
      panelFromPathChange({
        previousPath: null,
        pathname: '/workspace/ws-1/home',
        urlSection: 'home',
        keepPanelClosed: false,
        currentPanel: 'workspaces',
        lastPanel: 'chat',
      }),
    ).toBe('keep');
  });

  it('closes the column on /admin/ and when a launch asked to keep it closed', () => {
    expect(
      panelFromPathChange({
        previousPath: chat,
        pathname: '/workspace/ws-1/admin/users',
        urlSection: null,
        keepPanelClosed: false,
        currentPanel: 'chat',
        lastPanel: 'chat',
      }),
    ).toBeNull();
    expect(
      panelFromPathChange({
        previousPath: chat,
        pathname: files,
        urlSection: 'files',
        keepPanelClosed: true,
        currentPanel: 'chat',
        lastPanel: 'chat',
      }),
    ).toBeNull();
  });
});

describe('pageSection', () => {
  it('is the section the page belongs to', () => {
    expect(pageSection('/workspace/ws-1/apps', 'ws-1')).toBe('apps');
    expect(pageSection('/workspace/ws-1/files/docs/a.md', 'ws-1')).toBe('files');
    expect(pageSection('/workspace/ws-1/chat/conv-1', 'ws-1')).toBe('chat');
  });

  it('is none on Home, Settings, an unknown page, another workspace or a lookalike', () => {
    expect(pageSection('/workspace/ws-1/home', 'ws-1')).toBeNull();
    expect(pageSection('/workspace/ws-1/settings/profile', 'ws-1')).toBeNull();
    expect(pageSection('/workspace/ws-1/admin/users', 'ws-1')).toBeNull();
    expect(pageSection('/workspace/ws-2/apps', 'ws-1')).toBeNull();
    expect(pageSection('/workspace/ws-1/appsfoo', 'ws-1')).toBeNull();
    expect(pageSection(null, 'ws-1')).toBeNull();
    expect(pageSection('/workspace/ws-1/apps', null)).toBeNull();
  });
});

describe('panelSectionToOpen (#1665)', () => {
  it("opens the page's column, not the last one used: an app opened from a link shows Apps", () => {
    expect(panelSectionToOpen('/workspace/ws-1/apps', 'ws-1', 'chat')).toBe('apps');
    expect(panelSectionToOpen('/workspace/ws-1/apps', 'ws-1', null)).toBe('apps');
    expect(panelSectionToOpen('/workspace/ws-1/files', 'ws-1', 'apps')).toBe('files');
  });

  it('falls back to the last column used, then Chat, on a page without one', () => {
    expect(panelSectionToOpen('/workspace/ws-1/admin/users', 'ws-1', 'files')).toBe('files');
    expect(panelSectionToOpen('/workspace/ws-1/admin/users', 'ws-1', null)).toBe('chat');
    expect(panelSectionToOpen('/workspace/ws-1/admin/users', 'ws-1', 'workspaces')).toBe('chat');
    expect(panelSectionToOpen('/workspace/ws-1/admin/users', 'ws-1', 'settings')).toBe('chat');
  });
});
