import { contextBridge, ipcRenderer } from 'electron'
import type { PredateAPI, SessionStatus } from '../shared/types'

const api: PredateAPI = {
  scores: (profile) => ipcRenderer.invoke('predate:scores', profile),
  editHunt: (profile) => ipcRenderer.invoke('predate:edit-hunt', profile),
  profileStats: () => ipcRenderer.invoke('predate:profile-stats'),
  saveCallsign: (callsign) => ipcRenderer.invoke('predate:save-callsign', callsign),
  overview: () => ipcRenderer.invoke('predate:overview'),
  perform: (action) => ipcRenderer.invoke('predate:perform', action),
  savePreferences: (values) => ipcRenderer.invoke('predate:preferences', values),
  chooseMod: () => ipcRenderer.invoke('predate:choose-mod'),
  loadoutPresets: () => ipcRenderer.invoke('predate:loadout-presets'),
  gamePresets: () => ipcRenderer.invoke('predate:game-presets'),
  saveGamePreset: (preset) => ipcRenderer.invoke('predate:save-game-preset', preset),
  saveLoadoutPreset: (preset) => ipcRenderer.invoke('predate:save-loadout-preset', preset),
  setDefaultLoadoutPreset: (kind, id) =>
    ipcRenderer.invoke('predate:set-default-loadout-preset', kind, id),
  setSetupOpen: (open) => ipcRenderer.invoke('predate:setup-size', open),
  onStatus: (callback) => {
    const listener = (_event: Electron.IpcRendererEvent, status: SessionStatus): void =>
      callback(status)
    ipcRenderer.on('predate:status', listener)
    return () => ipcRenderer.removeListener('predate:status', listener)
  },
  onContinueError: (callback) => {
    const listener = (_event: Electron.IpcRendererEvent, message: string): void => callback(message)
    ipcRenderer.on('predate:continue-error', listener)
    return () => ipcRenderer.removeListener('predate:continue-error', listener)
  },
}

contextBridge.exposeInMainWorld('predate', api)
