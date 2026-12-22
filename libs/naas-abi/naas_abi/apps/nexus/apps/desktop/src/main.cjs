const { app, BaseWindow, BrowserWindow, Menu, WebContentsView, ipcMain, session } = require('electron');
const { readFileSync, writeFileSync, renameSync } = require('node:fs');
const { join } = require('node:path');
const { createHash } = require('node:crypto');

app.setName('ABI Desktop');
const nativeTitleBar = process.platform === 'darwin';
const bundledUrl = require('../package.json').defaultNexusUrl;
const defaultUrl = process.env.ABI_DESKTOP_NEXUS_URL || bundledUrl || 'http://localhost:3000';
const settingsFile = join(app.getPath('userData'), 'connection.json');
let nexusUrl;
let connectionError = '';
const maxPageCharacters = 12_000;
const toolbarFile = join(__dirname, 'toolbar.html');
const browsers = new Map([
  ['side', { tabs: new Map() }],
  ['main', { tabs: new Map() }],
]);
let nextTab = 1;
let window;
let nexus;
let toolbar;

function browserUrl(address) {
  const url = new URL(address.trim());
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) {
    throw new Error('Enter an HTTP or HTTPS address without credentials.');
  }
  return url.href;
}

function connectionUrl(address) {
  const url = new URL(browserUrl(address));
  const local = ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname);
  if (url.protocol !== 'https:' && !local) {
    throw new Error('Use HTTPS for an ABI instance outside this Mac.');
  }
  return url;
}

function savedConnection() {
  try {
    return connectionUrl(JSON.parse(readFileSync(settingsFile, 'utf8')).url);
  } catch {
    return connectionUrl(defaultUrl);
  }
}

function openNexus(url) {
  if (nexus) {
    window.contentView.removeChildView(nexus);
    nexus.webContents.close();
  }
  for (const browser of browsers.values()) browser.bounds = undefined;
  nexusUrl = url;
  connectionError = '';
  const partition = createHash('sha256').update(url.origin).digest('hex');
  nexus = new WebContentsView({
    webPreferences: {
      preload: join(__dirname, 'preload.cjs'),
      additionalArguments: [
        `--abi-nexus-origin=${url.origin}`,
        ...(nativeTitleBar ? ['--abi-compact-titlebar'] : []),
      ],
      partition: `persist:abi-desktop-nexus-${partition}`,
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  const contents = nexus.webContents;
  contents.setWindowOpenHandler(() => ({ action: 'deny' }));
  window.contentView.addChildView(nexus, 0);
  contents.on('did-start-navigation', (event) => {
    if (event.isMainFrame && !event.isSameDocument) {
      for (const browser of browsers.values()) browser.bounds = undefined;
      layout();
    }
  });
  layout();
  updateToolbar();
  void contents.loadURL(url.href).catch((error) => {
    if (nexus?.webContents !== contents || contents.isDestroyed() || error.code === 'ERR_ABORTED') return;
    connectionError = 'Instance ABI inaccessible. Vérifie son adresse et réessaie.';
    openConnectionSettings();
    updateToolbar();
  });
}

function layout() {
  const { width, height } = window.getContentBounds();
  nexus?.setBounds({ x: 0, y: 0, width, height });
  for (const browser of browsers.values()) {
    const active = browser.tabs.get(browser.activeTab);
    if (!active) continue;
    if (!browser.bounds) {
      active.setVisible(false);
      continue;
    }
    const { x, y, width: paneWidth, height: paneHeight } = browser.bounds;
    const w = Math.min(paneWidth, width - x);
    const h = Math.min(paneHeight, height - y);
    active.setVisible(w > 0 && h > 0);
    if (w > 0 && h > 0) active.setBounds({ x, y, width: w, height: h });
  }
}

function browserState({ activeTab, tabs }) {
  return {
    activeTab,
    tabs: [...tabs].map(([id, view]) => ({
      id,
      title: view.webContents.getTitle() || 'Nouvel onglet',
      url: view.webContents.getURL(),
    })),
  };
}

function updateToolbar() {
  if (nexus && !nexus.webContents.isDestroyed()) {
    for (const [surface, browser] of browsers) {
      nexus.webContents.send('browser:state', browserState(browser), surface);
    }
  }
  if (toolbar && !toolbar.isDestroyed()) {
    toolbar.webContents.send('browser:state', { nexusUrl: nexusUrl?.href, connectionError });
  }
}

function openConnectionSettings() {
  if (toolbar && !toolbar.isDestroyed()) {
    toolbar.focus();
    return;
  }
  toolbar = new BrowserWindow({
    parent: window,
    width: 520,
    height: 165,
    resizable: false,
    title: 'Instance ABI',
    webPreferences: { preload: join(__dirname, 'toolbar-preload.cjs'), sandbox: true },
  });
  toolbar.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  toolbar.webContents.on('will-navigate', (event) => event.preventDefault());
  toolbar.webContents.on('did-finish-load', updateToolbar);
  toolbar.on('closed', () => { toolbar = undefined; });
  void toolbar.loadFile(toolbarFile);
}

function selectTab(browser, id) {
  const { tabs } = browser;
  const view = tabs.get(id);
  if (!view) return;
  const previous = tabs.get(browser.activeTab);
  if (previous) window.contentView.removeChildView(previous);
  browser.activeTab = id;
  window.contentView.addChildView(view);
  layout();
  updateToolbar();
}

function newTab(browser) {
  const view = new WebContentsView({
    webPreferences: {
      partition: 'persist:abi-desktop-browser',
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  const page = view.webContents;
  const id = nextTab++;
  browser.tabs.set(id, view);
  page.setWindowOpenHandler(() => ({ action: 'deny' }));
  for (const event of ['will-navigate', 'will-redirect', 'will-frame-navigate']) {
    page.on(event, (details) => {
      try {
        browserUrl(details.url);
      } catch {
        details.preventDefault();
      }
    });
  }
  for (const event of ['did-navigate', 'did-navigate-in-page', 'page-title-updated']) {
    page.on(event, updateToolbar);
  }
  selectTab(browser, id);
}

function closeTab(browser, id) {
  const { tabs } = browser;
  const view = tabs.get(id);
  if (!view) return;
  if (id === browser.activeTab) {
    window.contentView.removeChildView(view);
    browser.activeTab = undefined;
  }
  tabs.delete(id);
  view.webContents.close();
  if (tabs.size === 0) newTab(browser);
  else if (browser.activeTab === undefined) selectTab(browser, tabs.keys().next().value);
  else updateToolbar();
}

async function readActiveTab(browser) {
  const { tabs, activeTab: tabId } = browser;
  const view = tabs.get(tabId);
  const page = view?.webContents;
  if (!page || page.isLoadingMainFrame() || !page.getURL()) {
    throw new Error('Open a web page and wait for it to finish loading.');
  }
  const url = browserUrl(page.getURL());
  // Run in an isolated world so page scripts cannot replace DOM prototypes.
  const snapshot = await page.executeJavaScriptInIsolatedWorld(1001, [{
    code: `(() => {
      const content = document.querySelector('main, [role="main"], article') || document.body;
      const links = new Map();
      const anchors = [...(content?.querySelectorAll('a[href]') || []), ...document.querySelectorAll('nav a[href]')];
      for (const anchor of anchors) {
        const label = anchor.innerText.trim().slice(0, 180);
        const href = new URL(anchor.href, location.href);
        if (!label || href.origin !== location.origin || href.username || href.password) continue;
        href.hash = '';
        if (!links.has(href.href) && href.pathname !== location.pathname && href.href.length <= 2048) {
          links.set(href.href, { label, url: href.href });
        }
        if (links.size === 80) break;
      }
      return {
        url: location.href,
        title: document.title.slice(0, 300),
        text: (content?.innerText || '').trim().slice(0, ${maxPageCharacters + 1}),
        links: [...links.values()],
      };
    })()`,
  }]);
  if (
    page.isDestroyed() || tabs.get(browser.activeTab) !== view ||
    page.isLoadingMainFrame() || page.getURL() !== url || snapshot.url !== url
  ) {
    throw new Error('The active page changed. Attach it again.');
  }
  if (!snapshot.text) throw new Error('The active page has no readable text.');
  return {
    tabId,
    url,
    links: snapshot.links,
    title: snapshot.title,
    text: snapshot.text.slice(0, maxPageCharacters),
    truncated: snapshot.text.length > maxPageCharacters,
  };
}

async function followActiveLink({ tabs, activeTab }, target) {
  const page = tabs.get(activeTab)?.webContents;
  if (!target || target.tabId !== activeTab || !page || page.getURL() !== target.fromUrl) {
    throw new Error('The active page changed during research.');
  }
  const url = new URL(browserUrl(target.url));
  const origin = new URL(target.fromUrl).origin;
  if (url.origin !== origin || url.protocol !== 'https:') {
    throw new Error('Research links must stay on the current HTTPS site.');
  }
  const blockExternalRedirect = (event) => {
    if (new URL(event.url).origin !== origin) event.preventDefault();
  };
  page.on('will-redirect', blockExternalRedirect);
  try {
    await page.loadURL(url.href);
  } finally {
    if (!page.isDestroyed()) page.removeListener('will-redirect', blockExternalRedirect);
  }
}

function isNexusFrame(event) {
  return event.sender === nexus?.webContents &&
    event.senderFrame === nexus.webContents.mainFrame &&
    new URL(event.senderFrame.url).origin === nexusUrl.origin;
}

ipcMain.handle('nexus:read-active-tab', async (event, surface = 'side') => {
  if (!isNexusFrame(event)) throw new Error('Unexpected Nexus sender.');
  const browser = browsers.get(surface);
  if (!browser) throw new Error('Unknown browser surface.');
  return readActiveTab(browser);
});

ipcMain.handle('browser:connect', (event, address) => {
  if (!toolbar || event.sender !== toolbar.webContents || event.senderFrame !== toolbar.webContents.mainFrame) {
    throw new Error('Unexpected connection settings sender.');
  }
  const url = connectionUrl(address);
  const temporaryFile = settingsFile + '.tmp';
  writeFileSync(temporaryFile, JSON.stringify({ url: url.href }), { mode: 0o600 });
  renameSync(temporaryFile, settingsFile);
  openNexus(url);
  toolbar.close();
});

ipcMain.handle('browser:command', async (event, command, value, surface = 'side') => {
  if (!isNexusFrame(event)) throw new Error('Unexpected Nexus sender.');
  const browser = browsers.get(surface);
  if (!browser) throw new Error('Unknown browser surface.');
  const page = browser.tabs.get(browser.activeTab)?.webContents;
  switch (command) {
    case 'state': return browserState(browser);
    case 'bounds': {
      const keys = ['x', 'y', 'width', 'height'];
      browser.bounds = value && keys.every((key) => Number.isSafeInteger(value[key]) && value[key] >= 0)
        ? value : undefined;
      if (browser.bounds && browser.tabs.size === 0) newTab(browser);
      layout();
      break;
    }
    case 'new': newTab(browser); break;
    case 'select': selectTab(browser, value); break;
    case 'close': closeTab(browser, value); break;
    case 'navigate': await page.loadURL(browserUrl(value)); break;
    case 'follow-link': await followActiveLink(browser, value); break;
    case 'back': if (page?.navigationHistory.canGoBack()) page.navigationHistory.goBack(); break;
    case 'reload': page?.reload(); break;
    default: throw new Error('Unknown browser command.');
  }
});

function createWindow() {
  const browserSession = session.fromPartition('persist:abi-desktop-browser');
  browserSession.setPermissionRequestHandler((_contents, _permission, callback) => callback(false));
  browserSession.setPermissionCheckHandler(() => false);

  window = new BaseWindow({
    title: 'ABI Desktop',
    width: 1440,
    height: 900,
    minWidth: 850,
    minHeight: 450,
    ...(nativeTitleBar ? { titleBarStyle: 'hidden', trafficLightPosition: { x: 14, y: 12 } } : {}),
  });
  window.on('resize', layout);
  window.on('closed', () => {
    nexus?.webContents.close();
    nexus = undefined;
    for (const browser of browsers.values()) {
      browser.bounds = undefined;
      browser.activeTab = undefined;
      for (const view of browser.tabs.values()) view.webContents.close();
      browser.tabs.clear();
    }
    window = undefined;
  });
  openNexus(process.env.ABI_DESKTOP_NEXUS_URL ? connectionUrl(defaultUrl) : savedConnection());
}

app.whenReady().then(() => {
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    { label: 'ABI Desktop', submenu: [
      { label: 'Instance ABI…', accelerator: 'CmdOrCtrl+,', click: openConnectionSettings },
      { type: 'separator' }, { role: 'quit' },
    ] },
    { role: 'editMenu' },
  ]));
  createWindow();
  app.on('activate', () => { if (!window) createWindow(); });
}).catch(console.error);

app.on('window-all-closed', () => { if (process.platform !== 'darwin') app.quit(); });
