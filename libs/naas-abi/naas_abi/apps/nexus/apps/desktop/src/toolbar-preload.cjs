const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('browserToolbar', {
  connect: (value) => ipcRenderer.invoke('browser:connect', value),
  onState: (callback) => {
    ipcRenderer.on('browser:state', (_event, state) => callback(state));
  },
});
