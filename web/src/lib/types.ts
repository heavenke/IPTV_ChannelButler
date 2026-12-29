export interface CatalogChannel {
  id: number
  name: string
  group_id: number | null
  group_name: string | null
  logo_id: number | null
  logo_url: string | null
  logo_image_url?: string | null
}

export interface CatalogGroup {
  id: number
  name: string
  sort_order: number
  channel_count: number
}

export type SourceKind = 'official' | 'custom' | 'iptv'

export interface IptvChannelOptions {
  include_epg: boolean
  multicast_enabled: boolean
  multicast_group: string
  rtsp_enabled: boolean
  rtsp_group: string
}

export interface IptvSchedule {
  interval_hours: number
  schedule_enabled: boolean
}

export interface IptvOptions extends IptvChannelOptions, IptvSchedule {
  auth_method: 'pppoe'
  domain: string
  port: number
  fcc: string
  address_transform: boolean
}

export interface IptvSettings {
  options: IptvOptions
  account: string
  mac: string
  password_configured: boolean
  proxy_token_configured: boolean
  credentials_unreadable: boolean
  configured: boolean
  next_run_at: string | null
  last_run_at: string | null
  catalogue: { channels: number; multicast?: number; rtsp?: number }
  task: Task | null
}

export type IptvSettingsWrite = Omit<IptvOptions, keyof (IptvChannelOptions & IptvSchedule)> & {
  account: string
  mac: string
  password: string | null
  proxy_token: string | null
}
export interface IptvCatalogueChannel {
  id: string
  name: string
  multicast: number
  rtsp: number
  live_channels: { id: number; name: string }[]
}

export type TaskStatus = 'queued' | 'running' | 'success' | 'failed' | 'skipped'

export interface LiveChannelMergeTarget {
  id: number
  name: string
  group_id: number | null
  group_name: string | null
}

export interface AuthStatus {
  needs_setup: boolean
  authenticated: boolean
  username: string | null
}

export interface Source {
  id: number
  key: string
  name: string
  kind: SourceKind
  provider: string
  description: string
  enabled: boolean
  schedule_enabled: boolean
  interval_minutes: number
  merge_priority: number
  config: Record<string, unknown>
  is_builtin: boolean
  last_run_at: string | null
  last_status: string | null
  last_error: string | null
  next_run_at: string | null
  created_at: string
  updated_at: string
  channel_count: number
  program_count: number
}

export interface TaskStats {
  raw?: number
  channels?: number
  inserted?: number
  updated?: number
  duplicates?: number
  filtered?: number
  errors?: number
  programs?: number
  deleted?: number
  sources?: number
  source_successes?: number
  source_failures?: number
  alive?: number
  dead?: number
  channels_auto_disabled?: number
  groups?: number
  groups_auto_disabled?: number
  duration_ms?: number
  [key: string]: number | undefined
}

export interface Task {
  id: number
  type: string
  source_id: number | null
  source_name: string
  trigger: string
  status: TaskStatus
  stats: TaskStats
  error: string | null
  created_at: string
  started_at: string | null
  finished_at: string | null
}

export interface TaskLog {
  id: number
  task_id: number
  ts: string
  level: string
  stage: string
  message: string
  source_name?: string
}

export interface ChannelSourceInfo {
  code: string
  source_id: number
  name: string
  channel_name: string
}

export interface SmartGroup {
  id: string
  name: string
  type: string
}

export interface SmartGroupNode extends SmartGroup {
  count: number
  children?: SmartGroupNode[]
}

export interface Channel {
  id: number
  key: string
  xmltv_id: string
  name: string
  group_name: string
  smart_groups: SmartGroup[]
  logo_url: string | null
  is_shared: boolean
  program_count: number
  sources: ChannelSourceInfo[]
  current_program: {
    title: string
    start_time: string
    end_time: string
  } | null
}

export interface Program {
  id: number
  channel_id: number
  channel_name: string
  xmltv_id: string
  title: string
  description: string | null
  start_time: string
  end_time: string
  source_id: number
  source_name: string
  local_start: string
  local_end: string
}

export interface Dashboard {
  now: string
  counts: {
    sources: number
    enabled_sources: number
    official_sources: number
    channels: number
    programs: number
    live_groups: number
    live_channels: number
    live_sources: number
    live_sources_alive: number
    live_sources_dead: number
    live_channels_auto_disabled: number
    live_groups_auto_disabled: number
    logos: number
  }
  daily: Array<{ date: string; weekday: string; count: number }>
  active_task: Task | null
  latest_tasks: Task[]
  latest_logs: TaskLog[]
  scheduler_enabled: boolean
  next_scheduled_at: string | null
  next_cleanup_at: string | null
  last_cleanup_at: string | null
  live_check_enabled: boolean
  live_check_interval_hours: number
  next_live_check_at: string | null
  last_live_check_at: string | null
  last_live_check_stats: TaskStats
}

export interface AppSettings {
  iptv_collection_enabled: boolean
  scheduler_enabled: boolean
  retention_days: number
  collect_days: number
  last_cleanup_at: string | null
  next_cleanup_at: string | null
  live_check_enabled: boolean
  live_check_interval_hours: number
  next_live_check_at: string | null
  last_live_check_at: string | null
  last_live_check_stats: TaskStats
  live_plain_enabled: boolean
}

export type DatabaseBackend = 'sqlite' | 'postgresql'

export interface SiteStorage {
  backend: DatabaseBackend
  version: string
  max_backup_bytes: number
}

export interface LiveGroup {
  id: number
  name: string
  sort_order: number
  enabled: boolean
  auto_disabled: boolean
  channel_count?: number
  enabled_channel_count?: number
  alive_channel_count?: number
  created_at: string
  updated_at: string
}

export interface LiveLogoBrief {
  id: number
  name: string
  image_url: string
}

export interface LiveSource {
  id: number
  channel_id: number
  label: string
  url: string
  sort_order: number
  enabled: boolean
  is_alive: boolean | null
  last_checked_at: string | null
  last_check_ms: number | null
  last_http_status: number | null
  last_error: string | null
  last_check_kind: string | null
  created_at: string
  updated_at: string
}

export interface LiveChannel {
  id: number
  catalog_channel_id?: number | null
  name: string
  group_id: number | null
  group: LiveGroup | null
  logo_id: number | null
  logo: LiveLogoBrief | null
  sort_order: number
  enabled: boolean
  auto_disabled: boolean
  source_count: number
  alive_source_count: number
  sources: LiveSource[]
  created_at: string
  updated_at: string
}

export interface DisabledLiveSource {
  id: number
  channel_name: string
  group_name: string | null
  label: string
  url: string
  reason: 'manual' | 'automatic'
  iptv_managed: boolean
}

export interface LiveProbeResult {
  ok: boolean
  kind: string
  status_code: number | null
  latency_ms: number
  error: string | null
  content_type: string | null
  final_url: string | null
  bytes_read: number
}

export interface LiveImportFailure {
  group: string | null
  name: string
  url: string
  error: string
}

export interface LiveImportResult {
  format: 'txt' | 'm3u' | string
  entries: number
  unique_entries: number
  duplicate_entries: number
  probed_urls: number
  groups_created: number
  channels_created: number
  channels_merged: number
  sources_added: number
  sources_duplicate: number
  sources_failed: number
  failed: LiveImportFailure[]
  warnings: string[]
  duration_ms: number
}

export type LiveImportAction = 'created' | 'merged' | 'duplicate' | 'failed'

export interface LiveImportStartEvent {
  type: 'start'
  format: string
  entries: number
  unique_entries: number
  duplicate_entries: number
  unique_urls: number
  warnings: string[]
}

export interface LiveImportLineEvent {
  type: 'line'
  ok: boolean
  action: LiveImportAction
  name: string
  group: string | null
  url: string
  kind: string | null
  status_code: number | null
  latency_ms: number
  error: string | null
  progress: number
  total: number
}

export interface LiveImportDoneEvent {
  type: 'done'
  result: LiveImportResult
}

export interface LiveImportErrorEvent {
  type: 'error'
  message: string
}

export type LiveImportEvent =
  | LiveImportStartEvent
  | LiveImportLineEvent
  | LiveImportDoneEvent
  | LiveImportErrorEvent

export interface LiveImportJobSnapshot {
  id: string
  status: 'running' | 'done' | 'error'
  format: string
  progress: number
  total: number
  events: LiveImportEvent[]
  next: number
  result: LiveImportResult | null
  error: string | null
}

export interface ChannelLogo {
  id: number
  name: string
  filename: string
  is_preset: boolean
  mime: string
  size_bytes: number
  image_url: string
  direct_url: string
  created_at: string
  updated_at: string
}
