// Offline UI test bridge only. No real audio, no connection to the recorder.
const { contextBridge } = require('electron');
if (new URLSearchParams(location.search).get('mini') === '1') {
  let state = {status:'idle',anchorId:''};
  const subscribers = new Set();
  const commands = [];
  contextBridge.exposeInMainWorld('liveRecorderDesktop', {
    platform: 'darwin',
    setMiniExpanded: async () => {}, closeMiniControls: async () => {}, openMainWindow: async () => {}, openExternal: async () => {},
    getLiveAudioState: async () => state,
    getQuickStatus: async()=>({shortcut:false,audioGuard:true,audioProtected:false}),
    onAudioRouteChanged:()=>()=>{},setPrivacyDisplay:async enabled=>({enabled}),
    onLiveAudioState: callback => { subscribers.add(callback); return () => subscribers.delete(callback); },
    controlLiveAudio: async command => {
      commands.push(command);
      state = command.action === 'start' ? {status:'playing',anchorId:command.anchorId} : {status:'idle',anchorId:''};
      for (const callback of subscribers) callback(state);
    },
    testAudioCommands: () => commands,
  });
}
