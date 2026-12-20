const { contextBridge, ipcRenderer } = require('electron');

const originArgument = '--abi-nexus-origin=';
const nexusOrigin = process.argv.find((argument) => argument.startsWith(originArgument));

if (process.isMainFrame && nexusOrigin?.slice(originArgument.length) === location.origin) {
  contextBridge.exposeInMainWorld('abiDesktop', {
    browserCommand: (command, value) => ipcRenderer.invoke('browser:command', command, value),
    onBrowserState: (callback) => {
      const listener = (_event, state) => callback(state);
      ipcRenderer.on('browser:state', listener);
      return () => ipcRenderer.removeListener('browser:state', listener);
    },
    readActiveTab: () => ipcRenderer.invoke('nexus:read-active-tab'),
  });
}
