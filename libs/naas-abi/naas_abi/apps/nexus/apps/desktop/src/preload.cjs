const { contextBridge, ipcRenderer } = require('electron');

const originArgument = '--abi-nexus-origin=';
const nexusOrigin = process.argv.find((argument) => argument.startsWith(originArgument));

if (process.isMainFrame && nexusOrigin?.slice(originArgument.length) === location.origin) {
  const browserBridge = (surface) => ({
    browserCommand: (command, value) => ipcRenderer.invoke('browser:command', command, value, surface),
    onBrowserState: (callback) => {
      const listener = (_event, state, source) => {
        if (source === surface) callback(state);
      };
      ipcRenderer.on('browser:state', listener);
      return () => ipcRenderer.removeListener('browser:state', listener);
    },
    readActiveTab: () => ipcRenderer.invoke('nexus:read-active-tab', surface),
  });
  contextBridge.exposeInMainWorld('abiDesktop', {
    ...browserBridge('side'),
    mainBrowser: browserBridge('main'),
    compactTitleBar: process.argv.includes('--abi-compact-titlebar'),
  });
}
