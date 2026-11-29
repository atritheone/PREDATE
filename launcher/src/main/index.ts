import { app, BrowserWindow, dialog, ipcMain, nativeImage, screen, type Rectangle } from 'electron'
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { basename, join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { Backend, findProject } from './backend'
import { loadGamePresets, saveGamePreset } from './gamePresets'
import { loadPresets, savePreset, setDefaultPreset } from './loadoutPresets'
import {
  DEFAULT_OPPONENT_COUNT,
  OPPONENT_COUNTS,
  isOpponentCount,
  isHuntMap,
  type SessionAction,
} from '../shared/types'

let window: BrowserWindow | null = null
let backend: Backend
let polling = false
let timer: NodeJS.Timeout | undefined
let rendererURL = ''
let serverDiagnostics = process.argv.includes('--server-diagnostics')
const windowSize = { width: 596, height: 493, minWidth: 480, minHeight: 447 }
const setupSize = { width: 1420, height: 827, minWidth: 960, minHeight: 687 }

function validateAction(value: unknown): SessionAction {
  if (!value || typeof value !== 'object') throw new Error('Invalid session action')
  const action = value as Record<string, unknown>
  if ('diagnostics' in action) throw new Error('Server diagnostics require a launcher flag')
  if (!['continue', 'quit', 'new', 'edit', 'restore', 'backup', 'delete'].includes(String(action.action)))
    throw new Error('Unknown session action')
  const changesSetup = action.action === 'new' || action.action === 'edit'
  if (
    action.action === 'edit' &&
    ['profile', 'name', 'loadout', 'opponents', 'spawn', 'setup'].some(
      (field) => action[field] === undefined,
    )
  )
    throw new Error('Select a save and complete its hunt settings.')
  if (action.action === 'delete' && typeof action.profile !== 'string')
    throw new Error('Select a save to delete.')
  if (
    action.profile !== undefined &&
    (typeof action.profile !== 'string' || !/^[a-z][a-z0-9-]{0,31}$/.test(action.profile))
  )
    throw new Error('Invalid hunt')
  if (
    action.name !== undefined &&
    (typeof action.name !== 'string' || !action.name.trim() || action.name.length > 80)
  )
    throw new Error('Use a hunt name of 1–80 characters')
  if (
    action.backup !== undefined &&
    (typeof action.backup !== 'string' || basename(action.backup) !== action.backup)
  )
    throw new Error('Invalid snapshot')
  if (
    action.loadout !== undefined &&
    (!changesSetup ||
      typeof action.loadout !== 'string' ||
      !/^[a-z0-9-]{1,32}$/.test(action.loadout))
  )
    throw new Error('Select a starting kit')
  if (
    action.opponents !== undefined &&
    (!changesSetup || !isOpponentCount(action.opponents))
  )
    throw new Error('Enter a whole number from 1 to 100 opponents for a new hunt')
  if (action.map !== undefined && (action.action !== 'new' || !isHuntMap(action.map)))
    throw new Error('Choose a supported hunt map.')
  if (action.spawn !== undefined) {
    if (!changesSetup || !action.spawn || typeof action.spawn !== 'object')
      throw new Error('Set a valid spawn')
    const spawn = action.spawn as Record<string, unknown>
    const preset = Object.keys(spawn).length === 1 && typeof spawn.preset === 'string'
    const coordinates =
      Object.keys(spawn).length === 2 &&
      [spawn.x, spawn.z].every((point) => typeof point === 'number' && Number.isFinite(point))
    if (!preset && !coordinates) throw new Error('Enter a preset or valid map coordinates')
  }
  if (
    action.setup !== undefined &&
    (!changesSetup ||
      !action.setup ||
      typeof action.setup !== 'object' ||
      Array.isArray(action.setup))
  )
    throw new Error('Invalid hunt settings')
  return action as SessionAction
}

function trusted(event: Electron.IpcMainInvokeEvent): void {
  if (
    !window ||
    event.sender !== window.webContents ||
    event.senderFrame !== window.webContents.mainFrame ||
    event.senderFrame.url !== rendererURL
  )
    throw new Error('Untrusted launcher frame')
}

async function continueFromShortcut(): Promise<void> {
  try {
    const overview = await backend.overview()
    const operation =
      overview.operations.find(({ id }) => id === overview.preferences.selected_world) ??
      overview.operations[0]
    if (operation)
      await backend.perform({ action: 'continue', profile: operation.id }, serverDiagnostics)
  } catch (error) {
    window?.webContents.send(
      'predate:continue-error',
      error instanceof Error ? error.message : String(error),
    )
  }
}

async function createWindow(): Promise<void> {
  const diagnose = process.argv.includes('--diagnose')
  backend = new Backend(findProject())
  // Importing creates a verified copy; the original saved world remains untouched.
  await backend.initialize()
  const iconPath = join(app.getAppPath(), 'resources/icon.png')
  window = new BrowserWindow({
    title: 'PREDATE Launcher',
    ...windowSize,
    backgroundColor: '#080d1a',
    titleBarStyle: 'hidden',
    titleBarOverlay: { color: '#080d1a', symbolColor: '#a2bad5', height: 32 },
    show: false,
    autoHideMenuBar: true,
    icon: existsSync(iconPath) ? nativeImage.createFromBuffer(readFileSync(iconPath)) : undefined,
    webPreferences: {
      preload: join(__dirname, '../preload/index.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      backgroundThrottling: !diagnose,
    },
  })
  window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  window.webContents.on('will-navigate', (event) => event.preventDefault())
  window.once('ready-to-show', () => {
    if (!diagnose) window?.show()
  })
  window.on('closed', () => {
    window = null
  })
  ipcMain.handle('predate:overview', (event) => {
    trusted(event)
    return backend.overview()
  })
  ipcMain.handle('predate:scores', (event, profile: unknown) => {
    trusted(event)
    if (typeof profile !== 'string' || !/^[a-z][a-z0-9-]{0,31}$/.test(profile))
      throw new Error('Select a save to view scores.')
    return backend.request('scores', { profile })
  })
  ipcMain.handle('predate:edit-hunt', (event, profile: unknown) => {
    trusted(event)
    if (typeof profile !== 'string' || !/^[a-z][a-z0-9-]{0,31}$/.test(profile))
      throw new Error('Select a save to edit.')
    return backend.request('edit-hunt', { profile })
  })
  ipcMain.handle('predate:profile-stats', (event) => {
    trusted(event)
    return backend.request('profile-stats')
  })
  ipcMain.handle('predate:save-callsign', (event, callsign: unknown) => {
    trusted(event)
    return backend.request('save-callsign', { callsign })
  })
  ipcMain.handle('predate:perform', (event, value: unknown) => {
    trusted(event)
    return backend.perform(validateAction(value), serverDiagnostics)
  })
  ipcMain.handle('predate:preferences', (event, values: unknown) => {
    trusted(event)
    return backend.preferences(values)
  })
  ipcMain.handle('predate:loadout-presets', (event) => {
    trusted(event)
    return loadPresets(backend.root)
  })
  ipcMain.handle('predate:save-loadout-preset', (event, preset: unknown) => {
    trusted(event)
    return savePreset(backend.root, preset)
  })
  ipcMain.handle('predate:game-presets', (event) => {
    trusted(event)
    return loadGamePresets(backend.root)
  })
  ipcMain.handle('predate:save-game-preset', (event, preset: unknown) => {
    trusted(event)
    return saveGamePreset(backend.root, preset)
  })
  ipcMain.handle('predate:set-default-loadout-preset', (event, kind: unknown, id: unknown) => {
    trusted(event)
    return setDefaultPreset(backend.root, kind, id)
  })
  ipcMain.handle('predate:choose-mod', async (event) => {
    trusted(event)
    const result = await dialog.showOpenDialog(window!, {
      title: 'Choose a mod folder',
      properties: ['openDirectory'],
    })
    return result.canceled ? null : result.filePaths[0]
  })
  let setupBounds: { original: Rectangle; expanded: Rectangle } | null = null
  ipcMain.handle('predate:setup-size', (event, open: unknown) => {
    trusted(event)
    if (diagnose || typeof open !== 'boolean' || !window) return
    if (!open) {
      window.setMinimumSize(windowSize.minWidth, windowSize.minHeight)
      if (setupBounds && !window.isMaximized() && !window.isFullScreen()) {
        const current = window.getBounds()
        const { original, expanded } = setupBounds
        if (current.width === expanded.width && current.height === expanded.height)
          window.setBounds({
            ...original,
            x: original.x + current.x - expanded.x,
            y: original.y + current.y - expanded.y,
          })
      }
      setupBounds = null
      return
    }
    if (setupBounds) return
    const original = window.getBounds()
    const area = screen.getDisplayMatching(original).workArea
    window.setMinimumSize(
      Math.min(area.width, setupSize.minWidth),
      Math.min(area.height, setupSize.minHeight),
    )
    if (window.isMaximized() || window.isFullScreen()) return
    const width = Math.min(area.width, Math.max(original.width, setupSize.width))
    const height = Math.min(area.height, Math.max(original.height, setupSize.height))
    if (width === original.width && height === original.height) return
    const x = Math.max(
      area.x,
      Math.min(original.x - Math.floor((width - original.width) / 2), area.x + area.width - width),
    )
    const y = Math.max(
      area.y,
      Math.min(
        original.y - Math.floor((height - original.height) / 2),
        area.y + area.height - height,
      ),
    )
    window.setBounds({ x, y, width, height })
    setupBounds = { original, expanded: window.getBounds() }
  })
  rendererURL = pathToFileURL(join(__dirname, '../renderer/index.html')).href
  if (!app.isPackaged && process.env.ELECTRON_RENDERER_URL) {
    const developmentURL = new URL(process.env.ELECTRON_RENDERER_URL)
    if (
      !['localhost', '127.0.0.1'].includes(developmentURL.hostname) ||
      developmentURL.protocol !== 'http:'
    )
      throw new Error('Development renderer must use localhost')
    rendererURL = developmentURL.href
    await window.loadURL(rendererURL)
  } else await window.loadFile(join(__dirname, '../renderer/index.html'))
  if (diagnose) {
    await window.webContents.executeJavaScript(`(async () => {
      const deadline = Date.now() + 5000;
      while (!document.querySelector('nav button, [role="alert"]') && Date.now() < deadline)
        await new Promise(resolve => setTimeout(resolve, 50));
    })()`)
    const pageChecks: Array<{
      width: number
      height: number
      page: string
      heading: string
      horizontalOverflow: boolean
      error: string | null
      kitOptions?: string[]
      defaultKit?: string
      weaponPresetLabel?: string
      clothingOptions?: string[]
      defaultPlayerOutfit?: string
      playerEquipmentLabel?: string
      aiEquipmentLabel?: string
      defaultOperatorOutfit?: string
      defaultOperatorOutfitLabel?: string
      operatorOutfitByCount?: boolean
      opponentOptions?: string[]
      defaultOpponents?: string
      exactOpponents?: boolean
      footprintControlAbsent?: boolean
      createVisible?: boolean
      spawnOptions?: string[]
      defaultSpawn?: string
      defaultSpawnLabel?: string
      classicSpawnGroup?: string
      customSpawnFields?: boolean
      mapSelectorVisible?: boolean
      livoniaSpawnMap?: boolean
      dlcOptions?: Array<{ id: string; disabled: boolean }>
      luxDisabled?: boolean
      luxSpawnMap?: boolean
      luxWeather?: string[]
      startTime?: boolean
      dayNightCycle?: boolean
      spawnMap?: boolean
      equipmentSlots?: number
      attachments?: number
      itemPicker?: boolean
      setupSections?: string[]
      setupFits?: boolean
      displayControls?: boolean
    }> = []
    const launcherPages = ['Continue', 'Profile', 'Settings', 'Backups']
    const maps = (await backend.overview()).maps
    const mapAccess = maps
      .filter(({ id }) => id === 'sakhal' || id === 'nasdara')
      .map(({ id, available }) => ({ id, disabled: !available }))
    const lux = maps.find(({ id }) => id === 'lux')
    for (const [width, height, pages] of [
      [windowSize.width, windowSize.height, launcherPages],
      [windowSize.minWidth, windowSize.minHeight, launcherPages],
      [setupSize.width, setupSize.height, ['New Hunt']],
      [setupSize.minWidth, setupSize.minHeight, ['New Hunt']],
    ] as const) {
      window.setSize(width, height)
      for (const page of pages) {
        const check = (await window.webContents.executeJavaScript(`(async () => {
          const page = ${JSON.stringify(page)};
          if (page !== 'Continue')
            Array.from(document.querySelectorAll('nav button')).find(button => button.textContent === page)?.click();
          await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
          const main = document.querySelector('main');
          const opponentSelect = document.getElementById('opponent-count');
          const createButton = document.querySelector('.new-operation button.primary');
          const startTime = !!document.getElementById('start-time');
          const features = {};
          if (page === 'New Hunt') {
            const startTimeInput = document.getElementById('start-time');
            const cycle = document.getElementById('day-night-cycle');
            features.dayNightCycle = cycle?.type === 'checkbox' && cycle.checked &&
              cycle.getBoundingClientRect().left >= startTimeInput?.getBoundingClientRect().right;
            const paint = () => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
            const sections = Array.from(document.querySelectorAll('.setup-sections > section[aria-labelledby]'))
              .map(section => document.getElementById(section.getAttribute('aria-labelledby')));
            const setupBody = document.querySelector('.setup-body');
            features.setupSections = sections.map(heading => heading.textContent);
            features.setupFits = !!setupBody &&
              setupBody.scrollHeight <= setupBody.clientHeight + 1 &&
              getComputedStyle(setupBody).overflowY === 'hidden' &&
              sections.every(heading => {
                const rect = heading.getBoundingClientRect();
                const bounds = setupBody.getBoundingClientRect();
                return rect.top >= bounds.top && rect.bottom <= bounds.bottom;
              });
            const spawnSelect = document.getElementById('spawn-location');
            features.spawnOptions = Array.from(spawnSelect?.options ?? []).map(option => option.value);
            features.defaultSpawn = spawnSelect?.value;
            features.defaultSpawnLabel = spawnSelect?.selectedOptions[0]?.textContent.trim();
            features.classicSpawnGroup = spawnSelect?.querySelector('optgroup')?.label;
            features.spawnMap = !!document.querySelector('.map-viewport img');
            features.customSpawnFields = !!document.getElementById('spawn-x') && !!document.getElementById('spawn-z');
            const terrainSelect = document.getElementById('hunt-map');
            features.dlcOptions = Array.from(terrainSelect?.options ?? [])
              .filter(({ value }) => value === 'sakhal' || value === 'nasdara')
              .map(({ value, disabled }) => ({ id: value, disabled }));
            const lux = terrainSelect?.querySelector('option[value="lux"]');
            features.luxDisabled = lux?.disabled;
            const mapBounds = terrainSelect?.getBoundingClientRect();
            const huntNameBounds = document.getElementById('operation-name')?.getBoundingClientRect();
            features.mapSelectorVisible = !!mapBounds &&
              document.elementFromPoint(mapBounds.x + mapBounds.width / 2, mapBounds.y + mapBounds.height / 2) === terrainSelect &&
              Array.from(terrainSelect.options).map(option => option.textContent.trim()).join(',') === 'Chernarus,Livonia,Sakhal,Nasdara,Lux' &&
              !!huntNameBounds && huntNameBounds.bottom < mapBounds.top;
            const chernarusImage = document.querySelector('.map-viewport img')?.src;
            if (terrainSelect?.value === 'chernarusplus') {
              terrainSelect.value = 'enoch';
              terrainSelect.dispatchEvent(new Event('change', { bubbles: true }));
              await paint();
              const livonia = document.getElementById('spawn-location');
              const livoniaImage = document.querySelector('.map-viewport img');
              await livoniaImage?.decode().catch(() => {});
              features.livoniaSpawnMap = livonia?.value === 'original' &&
                Array.from(livonia?.options ?? []).some(option => option.textContent.includes('Topolin')) &&
                !Array.from(livonia?.options ?? []).some(option => option.value === 'cherno') &&
                document.getElementById('spawn-x')?.max === '12790' &&
                livoniaImage?.src !== chernarusImage && !!livoniaImage?.naturalWidth;
              if (lux && !lux.disabled) {
                terrainSelect.value = 'lux';
                terrainSelect.dispatchEvent(new Event('change', { bubbles: true }));
                await paint();
                features.luxSpawnMap = document.querySelector('.map-viewport')?.getAttribute('aria-label')?.startsWith('Lux ') &&
                  document.getElementById('spawn-location')?.value === 'original' &&
                  document.getElementById('spawn-x')?.max === '15350';
                features.luxWeather = Array.from(document.querySelectorAll('#operation-weather button')).map(button => button.value);
              }
              terrainSelect.value = 'chernarusplus';
              terrainSelect.dispatchEvent(new Event('change', { bubbles: true }));
              await paint();
            }
            const kitSelect = document.getElementById('starting-kit');
            features.kitOptions = Array.from(kitSelect?.options ?? []).map(option => option.value);
            features.defaultKit = kitSelect?.value;
            features.weaponPresetLabel = kitSelect?.labels?.[0]?.textContent.trim();
            const playerOutfit = document.getElementById('player-outfit');
            const operatorOutfit = document.getElementById('operator-outfit');
            features.clothingOptions = Array.from(playerOutfit?.options ?? []).map(option => option.value)
              .filter(value => !value.startsWith('saved:') && value !== 'custom');
            features.defaultPlayerOutfit = playerOutfit?.value;
            features.playerEquipmentLabel = playerOutfit?.labels?.[0]?.firstChild?.textContent?.trim();
            features.aiEquipmentLabel = operatorOutfit?.labels?.[0]?.firstChild?.textContent?.trim();
            features.defaultOperatorOutfit = operatorOutfit?.value;
            features.defaultOperatorOutfitLabel = operatorOutfit?.selectedOptions[0]?.textContent.trim();
            features.operatorOutfitByCount = !!operatorOutfit?.closest('.game-fields')?.querySelector('#opponent-count');
            if (opponentSelect) {
              const preset = opponentSelect.value;
              opponentSelect.value = 'custom';
              opponentSelect.dispatchEvent(new Event('change', { bubbles: true }));
              await paint();
              const exactCount = document.getElementById('exact-opponent-count');
              if (exactCount) {
                exactCount.value = '47';
                const allowsExact = exactCount.checkValidity();
                exactCount.value = '101';
                features.exactOpponents = allowsExact && !exactCount.checkValidity();
              }
              opponentSelect.value = preset;
              opponentSelect.dispatchEvent(new Event('change', { bubbles: true }));
              await paint();
            }
            features.equipmentSlots = document.querySelectorAll('.equipment-slot').length;
            features.attachments = document.querySelectorAll('.attachment-list summary, .attachment-empty').length;
            document.querySelector('.inventory-subhead button')?.click();
            await paint();
            features.itemPicker = !!document.querySelector('.gear-picker[open] .picker-item');
            document.querySelector('[aria-label="Close Item Picker"]')?.click();
            await paint();
          }
          const create = createButton?.getBoundingClientRect();
          const heading = document.querySelector('h1');
          const result = {heading: heading?.querySelector('img')?.alt ?? heading?.textContent,
            horizontalOverflow: document.documentElement.scrollWidth > innerWidth || main?.scrollWidth > main?.clientWidth ||
              (document.querySelector('.setup-body')?.scrollWidth ?? 0) > (document.querySelector('.setup-body')?.clientWidth ?? 0),
            error: document.querySelector('[role="alert"]')?.textContent ?? null,
            displayControls: page === 'Settings' ?
              !!document.querySelector('input[aria-label="Compass Size in Percent"]') &&
              !!document.querySelector('input[aria-label="Compass High Contrast"]') : undefined,
            opponentOptions: opponentSelect ? Array.from(opponentSelect.options).map(option => option.value) : undefined,
            defaultOpponents: opponentSelect?.value,
            footprintControlAbsent: !document.getElementById('enable-footprints'),
            startTime,
            ...features,
            createVisible: create ? create.top >= main.getBoundingClientRect().top - 1 &&
              create.bottom <= main.getBoundingClientRect().bottom + 1 : undefined};
          document.querySelector('.page-header button')?.click();
          await new Promise(resolve => requestAnimationFrame(resolve));
          return result;
        })()`)) as { heading: string; horizontalOverflow: boolean; error: string | null }
        pageChecks.push({ width, height, page, ...check })
      }
    }
    window.setSize(windowSize.width, windowSize.height)
    const result = (await window.webContents.executeJavaScript(`(async () => {
      const wordmark = document.querySelector('.wordmark img');
      await wordmark?.decode().catch(() => {});
      return {
      title: document.title,
      bridge: typeof window.predate?.overview === 'function',
      navigation: Array.from(document.querySelectorAll('nav button')).map(button => button.textContent),
      operationCount: document.querySelectorAll('#hunt-options li').length,
      huntLabel: document.getElementById('hunt-label')?.textContent?.trim(),
      huntValue: document.getElementById('hunt-value')?.textContent?.trim(),
      continueVisible: !!document.querySelector('button.play'),
      imageCount: document.images.length,
      wordmarkLoaded: !!wordmark?.naturalWidth,
      error: document.querySelector('[role="alert"]')?.textContent ?? null,
      horizontalOverflow: document.documentElement.scrollWidth > innerWidth
      };
    })()`)) as {
      title: string
      bridge: boolean
      navigation: string[]
      operationCount: number
      huntLabel?: string
      huntValue?: string
      continueVisible: boolean
      imageCount: number
      wordmarkLoaded: boolean
      error: string | null
      horizontalOverflow: boolean
    }
    const passed =
      result.title === 'PREDATE Launcher' &&
      window.getTitle() === result.title &&
      result.bridge &&
      result.navigation.join(',') === 'New Hunt,Profile,Settings,Backups' &&
      result.operationCount > 0 &&
      result.huntLabel === 'Hunt' &&
      / - (Chernarus|Livonia|Sakhal|Nasdara|Lux)$/.test(result.huntValue ?? '') &&
      result.continueVisible &&
      result.imageCount === 1 &&
      result.wordmarkLoaded &&
      !result.error &&
      !result.horizontalOverflow &&
      pageChecks.every(
        (check) =>
          check.heading === (check.page === 'Continue' ? 'PREDATE' : check.page) &&
          !check.horizontalOverflow &&
          !check.error &&
          (check.page !== 'Settings' || check.displayControls === true) &&
          (check.page !== 'New Hunt' ||
            (check.createVisible === true &&
              check.startTime === true &&
              check.dayNightCycle === true &&
              (check.kitOptions?.includes('hk417')
                ? check.defaultKit === 'hk417'
                : check.kitOptions?.includes('m4a1') && check.kitOptions.includes('ak74')) &&
              check.clothingOptions?.join(',') === 'spectral,ghost,operator,original-uniform' &&
              check.defaultPlayerOutfit === 'spectral' &&
              check.weaponPresetLabel === 'Weapon Presets' &&
              check.playerEquipmentLabel === 'Equipment Presets' &&
              check.aiEquipmentLabel === 'AI Equipment' &&
              check.defaultOperatorOutfit === 'varied' &&
              check.defaultOperatorOutfitLabel === 'Default' &&
              check.operatorOutfitByCount === true &&
              check.equipmentSlots === 15 &&
              (check.attachments ?? 0) > 0 &&
              check.itemPicker === true &&
              check.setupSections?.join(',') === 'Game,Spawn,Loadout' &&
              check.setupFits === true &&
              check.opponentOptions?.join(',') === [...OPPONENT_COUNTS, 'custom'].join(',') &&
              check.spawnMap === true &&
              check.mapSelectorVisible === true &&
              check.livoniaSpawnMap === true &&
              JSON.stringify(check.dlcOptions) === JSON.stringify(mapAccess) &&
              lux && check.luxDisabled === !lux.available &&
              (!lux.available ||
                (check.luxSpawnMap === true &&
                  check.luxWeather?.join(',') === lux.weatherOptions.map(({ id }) => id).join(','))) &&
              check.defaultSpawn === 'original' &&
              check.defaultSpawnLabel === 'PREDATE Starting Area' &&
              check.classicSpawnGroup === 'Classic Spawns' &&
              check.spawnOptions?.includes('cherno') &&
              (!check.spawnOptions.includes('regional') ||
                check.spawnOptions.includes('northwest')) &&
              check.spawnOptions.includes('custom') &&
              check.customSpawnFields === true &&
              check.defaultOpponents === String(DEFAULT_OPPONENT_COUNT) &&
              check.exactOpponents &&
              check.footprintControlAbsent === true)),
      )
    mkdirSync(join(backend.root, 'build'), { recursive: true })
    writeFileSync(
      join(backend.root, 'build/launcher-ui-result.json'),
      JSON.stringify({ passed, ...result, pageChecks }, null, 2),
    )
    backend.close()
    app.exit(passed ? 0 : 1)
    return
  }
  timer = setInterval(async () => {
    if (polling || !window) return
    polling = true
    try {
      window.webContents.send('predate:status', await backend.status())
    } catch (error) {
      window?.webContents.send('predate:status', { phase: 'error', message: String(error) })
    } finally {
      polling = false
    }
  }, 500)
  if (process.argv.includes('--continue')) void continueFromShortcut()
}

if (!app.requestSingleInstanceLock()) app.quit()
else {
  app.on('second-instance', (_event, argv) => {
    if (argv.includes('--server-diagnostics')) serverDiagnostics = true
    if (window?.isMinimized()) window.restore()
    window?.show()
    window?.focus()
    if (argv.includes('--continue') && backend) void continueFromShortcut()
    if (argv.includes('--save-quit') && backend)
      void backend
        .perform({ action: 'quit' })
        .catch((error) =>
          window?.webContents.send('predate:status', { phase: 'error', message: String(error) }),
        )
  })
  app
    .whenReady()
    .then(async () => {
      if (process.argv.includes('--save-quit')) {
        backend = new Backend(findProject())
        await backend.perform({ action: 'quit' })
        app.quit()
      } else await createWindow()
    })
    .catch((error) => {
      const folder = app.getPath('userData')
      mkdirSync(folder, { recursive: true })
      writeFileSync(join(folder, 'startup-error.log'), String(error))
      backend?.close()
      app.exit(1)
    })
  app.on('window-all-closed', () => app.quit())
  app.on('before-quit', () => {
    if (timer) clearInterval(timer)
    backend?.close()
  })
}
