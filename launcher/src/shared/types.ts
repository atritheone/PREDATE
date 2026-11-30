export interface Preferences {
  schema: number
  selected_world: string
  reconnect_grace: number
  extra_mods: string[]
  backup_limit: number
  receiver_scale: number
  receiver_high_contrast: boolean
}

const huntMaps = {
  chernarusplus: 'Chernarus',
  enoch: 'Livonia',
  sakhal: 'Sakhal',
  nasdara: 'Nasdara',
  lux: 'Lux',
} as const
export type HuntMap = keyof typeof huntMaps
export function isHuntMap(map: unknown): map is HuntMap {
  return typeof map === 'string' && Object.hasOwn(huntMaps, map)
}
export type SpawnPoint = { id: string; name: string; x: number; z: number }
export type WeatherOption = { id: string; label: string }
export type HuntTerrain = {
  id: HuntMap
  name: string
  size: number
  available: boolean
  unavailableReason?: string
  spawnPoints: SpawnPoint[]
  weatherOptions: WeatherOption[]
}

export function huntMapName(map?: HuntMap): string {
  return huntMaps[map ?? 'chernarusplus']
}

export interface Operation {
  map?: HuntMap
  id: string
  name: string
  created: string | null
  extra_mods: string[]
  kind: string
}

export interface Backup {
  map?: HuntMap
  file: string
  name: string
  created: string
  bytes: number
}

export interface SessionStatus {
  phase: string
  message: string
  profile?: string | null
  session_id?: string | null
  error?: string
  grace_remaining?: number | null
}

export interface WeaponModulePreview {
  className: string
  name: string
}

export interface Overview {
  loadouts: { id: string; name: string; description: string; workshop?: boolean }[]
  spawnPoints: SpawnPoint[]
  maps: HuntTerrain[]
  operationOptions?: {
    opponents: OpponentCount[]
    randomRegion: boolean
    weaponModule?: WeaponModulePreview
  }
  operations: Operation[]
  preferences: Preferences
  callsign: string
  backups: Backup[]
  status: SessionStatus
}

export type ProfileStat = {
  label: string
} & (
  | {
      value: number | null
      format: 'count' | 'decimal' | 'duration' | 'distance' | 'percent' | 'accuracy'
    }
  | { value: string | null; format: 'text' }
)

export type ProfileStats = { title: string; rows: ProfileStat[] }[]

export type SpawnSelection = { preset: string } | { x: number; z: number }
export interface InventoryItem {
  id: string
  amount?: number
  attachments: Record<string, InventoryItem>
  cargo: Placement[]
}

export interface Placement {
  row: number
  column: number
  rotated: boolean
  item: InventoryItem
}

export type Inventory = Record<string, InventoryItem>
export type PresetKind = 'weapon' | 'equipment'
export interface LoadoutPresetInput {
  kind: PresetKind
  name: string
  inventory: Inventory
}
export interface LoadoutPreset extends LoadoutPresetInput {
  id: string
  isDefault?: boolean
}

export interface GamePresetSetup {
  name: string
  map: HuntMap
  time: string
  dayNightCycle: boolean
  weather: string
  opponents: OpponentCount
  customOpponents: boolean
  enemyRespawns: boolean
  respawnDelay: string
  spawn: string
  x: string
  z: string
  kit: string
  playerOutfit: string
  inventory: Inventory
}

export interface GamePresetInput {
  name: string
  setup: GamePresetSetup
}

export interface GamePreset extends GamePresetInput {
  id: string
}

export function isHuntStartTime(time: unknown): time is string {
  return typeof time === 'string' && /^(?:[01]\d|2[0-3]):[0-5]\d$/.test(time)
}

export const weaponSlots: readonly string[] = ['Hands', 'Sidearm', 'Shoulder', 'Melee']
export const equipment = [
  ['Hands', 'Hands'],
  ['Sidearm', 'Sidearm'],
  ['Shoulder', 'Shoulder'],
  ['Melee', 'Second Shoulder'],
  ['Headgear', 'Head'],
  ['Mask', 'Face'],
  ['Eyewear', 'Eyes'],
  ['Body', 'Jacket'],
  ['Vest', 'Vest'],
  ['Back', 'Backpack'],
  ['Legs', 'Pants'],
  ['Feet', 'Boots'],
  ['Gloves', 'Gloves'],
  ['Hips', 'Belt'],
  ['Armband', 'Armband'],
] as const

export interface InventoryEntry {
  ClassName: string
  Parent: number
  Placement: 'hands' | 'attachment' | 'magazine' | 'cargo'
  Slot: string
  Row: number
  Column: number
  Flipped: boolean
  Amount: number
}

export interface NewOperationSettings {
  startHour: number
  startMinute: number
  dayNightCycle: boolean
  weather: string
  enemyRespawns: boolean
  respawnDelay: number
  playerOutfit?: string
  operatorOutfit?: string
  inventory?: InventoryEntry[]
}

export const OPPONENT_COUNTS = [1, 3, 6, 15, 30, 50, 100] as const
export const MAX_OPPONENT_COUNT = 100
export const DEFAULT_OPPONENT_COUNT = MAX_OPPONENT_COUNT
export type OpponentCount = number

export function isOpponentCount(value: unknown): value is OpponentCount {
  return (
    typeof value === 'number' &&
    Number.isInteger(value) &&
    value >= 1 &&
    value <= MAX_OPPONENT_COUNT
  )
}

interface HuntSettings {
  name: string
  loadout?: string
  opponents?: OpponentCount
  spawn?: SpawnSelection
  setup?: NewOperationSettings
}

export interface EditableHunt extends Required<HuntSettings> {
  map: HuntMap
  availableLoadouts: Overview['loadouts']
}

export type SessionAction =
  | { action: 'continue'; profile: string }
  | { action: 'quit' }
  | { action: 'delete'; profile: string }
  | ({ action: 'new'; map?: HuntMap } & HuntSettings)
  | ({ action: 'edit'; profile: string } & Required<HuntSettings>)
  | { action: 'backup'; profile: string }
  | { action: 'restore'; backup: string; name: string }

export interface ScoreEncounter {
  Callsign: string
  OperatorId: string
  Deployment: number
  Tracked: boolean
  Committed: boolean
  WoundKill: boolean
  Outcome: string
  LockSeconds: number
  TimeToContact: number
  ReachedContact: boolean
  RoundsToFirstHit: number
  PursuitShots?: number
  PursuitHits?: number
  PursuitExtraHits?: number
  PursuitPending?: number
  PursuitUnverified?: number
  FinalApproachSeconds: number
  GroundCovered: number
  UsefulClosure: number
  ReturnDamage: number
  Pulses: number
  PursuitPoints: number
  EngagementPoints: number
  CounterPoints: number
  PrecisionPoints: number
  RangePoints: number
  CreditedRange: number
  KillPoints: number
}

export interface ScoreLife {
  Life: number
  Version: number
  SurvivedSeconds: number
  EndReason: string
  Killer: string
  Partial: boolean
  Shots: number
  Hits: number
  ExtraOperatorHits?: number
  Misses?: number
  PendingRounds?: number
  UnverifiedRounds?: number
  LegacyShots?: number
  LegacyHits?: number
  Kills: number
  NonLethalHitPoints?: number
  MultiHitBonusPoints?: number
  MultiKillBonusPoints?: number
  SurvivalScore: number
  Score: number
  Encounters: ScoreEncounter[]
}

export interface ScoreHistory {
  name: string
  sessions: { id: string | null; startedAt: string | null; playedSeconds: number | null; lives: ScoreLife[] }[]
}

export interface PredateAPI {
  scores(profile: string): Promise<ScoreHistory>
  profileStats(): Promise<ProfileStats>
  saveCallsign(callsign: string): Promise<string>
  overview(): Promise<Overview>
  editHunt(profile: string): Promise<EditableHunt>
  perform(action: SessionAction): Promise<void>
  savePreferences(values: Omit<Preferences, 'schema' | 'selected_world'>): Promise<Preferences>
  chooseMod(): Promise<string | null>
  loadoutPresets(): Promise<LoadoutPreset[]>
  saveLoadoutPreset(preset: LoadoutPresetInput): Promise<LoadoutPreset>
  setDefaultLoadoutPreset(kind: PresetKind, id: string | null): Promise<LoadoutPreset[]>
  gamePresets(): Promise<GamePreset[]>
  saveGamePreset(preset: GamePresetInput): Promise<GamePreset>
  setSetupOpen(open: boolean): Promise<void>
  onStatus(callback: (status: SessionStatus) => void): () => void
  onContinueError(callback: (message: string) => void): () => void
}
