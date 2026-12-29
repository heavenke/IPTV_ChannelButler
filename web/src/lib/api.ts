import type {
  AppSettings,
  AuthStatus,
  CatalogChannel,
  CatalogGroup,
  Channel,
  ChannelLogo,
  DisabledLiveSource,
  Dashboard,
  DatabaseBackend,
  IptvCatalogueChannel,
  IptvChannelOptions,
  IptvSchedule,
  IptvSettings,
  IptvSettingsWrite,
  LiveChannel,
  LiveChannelMergeTarget,
  LiveImportEvent,
  LiveImportJobSnapshot,
  LiveGroup,
  LiveImportResult,
  LiveProbeResult,
  LiveSource,
  Program,
  SmartGroupNode,
  SiteStorage,
  Source,
  Task,
  TaskLog,
} from './types'

export class LiveChannelNameConflict extends Error {
  constructor(message: string, readonly target: LiveChannelMergeTarget) {
    super(message)
  }
}

export class CatalogChannelNameConflict extends Error {
  constructor(message: string, readonly target: Pick<CatalogChannel, 'id' | 'name' | 'group_name'>) {
    super(message)
  }
}

async function checked(response: Response): Promise<Response> {
  if (response.ok) return response
  const detail = (await response.json().catch(() => null))?.detail
  const fallback = `请求失败 (${response.status})`
  if (response.status === 409 && detail?.code === 'live_channel_name_conflict' && detail.target) {
    throw new LiveChannelNameConflict(detail.message || fallback, detail.target)
  }
  if (response.status === 409 && detail?.code === 'catalog_channel_name_conflict' && typeof detail.target?.id === 'number') {
    throw new CatalogChannelNameConflict(detail.message || fallback, detail.target)
  }
  throw new Error(typeof detail === 'string' ? detail : fallback)
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(path, {
    credentials: 'include',
    ...options,
    headers: {
      ...(options.body ? { 'Content-Type': 'application/json' } : {}),
      ...(options.headers || {}),
    },
  })
  return (await checked(response)).json() as Promise<T>
}

async function uploadRequest<T>(path: string, form: FormData): Promise<T> {
  const response = await fetch(path, {
    method: 'POST',
    credentials: 'include',
    body: form,
  })
  return (await checked(response)).json() as Promise<T>
}

const json = (method: string, body: unknown): RequestInit => ({
  method,
  body: JSON.stringify(body),
})

export const api = {
  authStatus: () => request<AuthStatus>('/api/auth/status'),
  setup: (username: string, password: string) =>
    request<{ ok: boolean; authenticated: boolean; username: string }>(
      '/api/auth/setup',
      json('POST', { username, password }),
    ),
  login: (username: string, password: string) =>
    request<{ ok: boolean; authenticated: boolean; username: string }>(
      '/api/auth/login',
      json('POST', { username, password }),
    ),
  logout: () => request<{ ok: boolean }>('/api/auth/logout', { method: 'POST' }),
  changePassword: (current_password: string, new_password: string) =>
    request<{ ok: boolean }>('/api/auth/password', json('POST', { current_password, new_password })),

  dashboard: () => request<Dashboard>('/api/dashboard'),
  iptvSettings: () => request<IptvSettings>('/api/iptv'),
  saveIptv: (payload: IptvSettingsWrite) => request<IptvSettings>('/api/iptv', json('PUT', payload)),
  iptvChannelCatalogue: () => request<{ items: IptvCatalogueChannel[] }>('/api/iptv/channels'),
  updateIptvChannelOptions: (payload: Partial<IptvChannelOptions>) =>
    request<IptvSettings>('/api/iptv/channels', json('PATCH', payload)),
  updateIptvSchedule: (payload: IptvSchedule) => request<IptvSettings>('/api/iptv/schedule', json('PATCH', payload)),
  runIptv: () => request<{ item: Task; reused: boolean }>('/api/iptv/run', { method: 'POST' }),
  officialSources: () => request<{ items: { key: string; name: string; description: string; added: boolean }[] }>('/api/sources/official'),
  addOfficialSources: (keys: string[]) => request<{ added: string[] }>('/api/sources/official', json('POST', { keys })),
  sources: () => request<{ items: Source[] }>('/api/sources'),
  updateSource: (id: number, payload: Partial<Source>) =>
    request<{ item: Source }>(`/api/sources/${id}`, json('PATCH', payload)),
  createSource: (payload: {
    name: string
    source_type: 'xmltv' | 'diyp'
    url: string
    channels: string[]
    merge_priority: number
    enabled: boolean
    schedule_enabled: boolean
    interval_minutes: number
  }) => request<{ item: Source }>('/api/sources', json('POST', payload)),
  deleteSource: (id: number) => request<{ ok: boolean }>(`/api/sources/${id}`, { method: 'DELETE' }),

  tasks: (params?: { limit?: number; status?: string; type?: string }) => {
    const search = new URLSearchParams()
    if (params?.limit) search.set('limit', String(params.limit))
    if (params?.status) search.set('status', params.status)
    if (params?.type) search.set('type', params.type)
    const suffix = search.toString()
    return request<{ items: Task[] }>(`/api/tasks${suffix ? `?${suffix}` : ''}`)
  },
  task: (id: number) => request<{ item: Task }>(`/api/tasks/${id}`),
  taskLogs: (id: number, afterId = 0) =>
    request<{ items: TaskLog[] }>(`/api/tasks/${id}/logs?after_id=${afterId}`),
  runTask: (sourceId: number | null) =>
    request<{ item: Task; reused: boolean }>('/api/tasks/run', json('POST', { source_id: sourceId })),

  channels: (params?: {
    q?: string
    group?: string
    smart_group?: string
    source_id?: number
    limit?: number
    with_programmes?: boolean
  }) => {
    const search = new URLSearchParams()
    if (params?.with_programmes) search.set('with_programmes', 'true')
    if (params?.q) search.set('q', params.q)
    if (params?.group) search.set('group', params.group)
    if (params?.smart_group) search.set('smart_group', params.smart_group)
    if (params?.source_id) search.set('source_id', String(params.source_id))
    search.set('limit', String(params?.limit || 500))
    return request<{
      total: number
      total_all: number
      groups: string[]
      smart_group_tree: SmartGroupNode[]
      items: Channel[]
    }>(
      `/api/channels?${search.toString()}`,
    )
  },
  programs: (params: {
    date?: string
    channel_id?: number
    q?: string
    limit?: number
    offset?: number
  }) => {
    const search = new URLSearchParams()
    if (params.date) search.set('date', params.date)
    if (params.channel_id) search.set('channel_id', String(params.channel_id))
    if (params.q) search.set('q', params.q)
    if (params.limit) search.set('limit', String(params.limit))
    if (params.offset) search.set('offset', String(params.offset))
    return request<{ total: number; date: string; items: Program[] }>(
      `/api/programs?${search.toString()}`,
    )
  },

  settings: () => request<AppSettings>('/api/settings'),
  siteStorage: () => request<SiteStorage>('/api/system/storage'),
  changeDatabase: (backend: DatabaseBackend, url?: string) =>
    request<SiteStorage>('/api/system/database', json('POST', { backend, url })),
  exportBackup: async () => {
    const response = await checked(await fetch('/api/system/backup', { credentials: 'include' }))
    const filename = response.headers.get('Content-Disposition')?.match(/filename="([\w.-]+)"/)?.[1]
    return { blob: await response.blob(), filename: filename ?? 'channelbutler-backup.zip' }
  },
  importBackup: (archive: File) => {
    const form = new FormData()
    form.set('backup', archive)
    form.set('confirm_replace', 'true')
    return uploadRequest<{ ok: boolean; login_required: boolean }>('/api/system/backup/import', form)
  },
  updateSettings: (payload: Partial<AppSettings>) =>
    request<AppSettings>('/api/settings', json('PATCH', payload)),
  cleanup: () => request<{ item: Task; reused: boolean }>('/api/maintenance/cleanup', { method: 'POST' }),

  channelLibrary: (params: { q?: string; group_id?: number; ungrouped?: boolean; limit?: number; offset?: number } = {}) => {
    const search = new URLSearchParams()
    Object.entries(params).forEach(([key, value]) => {
      if (value !== undefined) search.set(key, String(value))
    })
    return request<{ total: number; items: CatalogChannel[] }>('/api/channel-library?' + search.toString())
  },
  channelLibraryGroups: () => request<{ items: CatalogGroup[] }>('/api/channel-library/groups'),
  reorderCatalogChannel: (payload: { group_id: number | null; channel_id: number; anchor_id: number; placement: 'before' | 'after' }) =>
    request<{ ok: boolean }>('/api/channel-library/reorder', json('POST', payload)),
  createCatalogChannel: (payload: { name: string; group_id: number | null; logo_id?: number | null }) =>
    request<{ id: number }>('/api/channel-library', json('POST', payload)),
  updateCatalogChannel: (id: number, payload: { name: string; group_id: number | null; logo_id?: number | null; merge_target_id?: number }) =>
    request<{ id: number; item: CatalogChannel }>('/api/channel-library/' + id, json('PATCH', payload)),
  deleteCatalogChannel: (id: number) => request<{ ok: boolean }>('/api/channel-library/' + id, { method: 'DELETE' }),
  deleteCatalogGroup: (id: number) => request<{ ok: boolean }>('/api/channel-library/groups/' + id, { method: 'DELETE' }),

  liveGroups: () => request<{ items: LiveGroup[] }>('/api/live/groups'),
  livePreview: (sourceId: number, signal: AbortSignal) =>
    request<{ format: 'hls' | 'mpegts' | 'flv' | 'native'; url: string }>(
      `/api/live/preview/${sourceId}/info`,
      { signal },
    ),
  createLiveGroup: (payload: { name: string; enabled?: boolean; sort_order?: number }) =>
    request<{ item: LiveGroup }>('/api/live/groups', json('POST', payload)),
  updateLiveGroup: (
    id: number,
    payload: { name?: string; enabled?: boolean; sort_order?: number },
  ) => request<{ item: LiveGroup }>(`/api/live/groups/${id}`, json('PATCH', payload)),
  deleteLiveGroup: (id: number, force = false) =>
    request<{ ok: boolean; deleted_channels?: number }>(
      `/api/live/groups/${id}${force ? '?force=true' : ''}`,
      { method: 'DELETE' },
    ),
  reorderLiveGroups: (ids: number[]) =>
    request<{ ok: boolean; ids: number[] }>('/api/live/groups/reorder', json('POST', { ids })),

  liveChannels: (params?: {
    q?: string
    group_id?: number
    ungrouped?: boolean
    limit?: number
  }) => {
    const search = new URLSearchParams()
    if (params?.q) search.set('q', params.q)
    if (params?.group_id !== undefined) search.set('group_id', String(params.group_id))
    if (params?.ungrouped) search.set('ungrouped', 'true')
    search.set('limit', String(params?.limit || 2000))
    return request<{ total: number; items: LiveChannel[] }>(
      `/api/live/channels?${search.toString()}`,
    )
  },
  createLiveChannel: (payload: {
    name: string
    source_url?: string
    group_id?: number | null
    logo_id?: number | null
    enabled?: boolean
    sort_order?: number
  }) => request<{ item: LiveChannel }>('/api/live/channels', json('POST', payload)),
  updateLiveChannel: (
    id: number,
    payload: {
      name?: string
      group_id?: number | null
      logo_id?: number | null
      enabled?: boolean
      sort_order?: number
    },
  ) => request<{ item: LiveChannel }>(`/api/live/channels/${id}`, json('PATCH', payload)),
  mergeLiveChannel: (id: number, payload: { target_id: number; target_name: string }) =>
    request<{ item: LiveChannel; moved: number; duplicates: number }>(`/api/live/channels/${id}/merge`, json('POST', payload)),
  deleteLiveChannel: (id: number) =>
    request<{ ok: boolean }>(`/api/live/channels/${id}`, { method: 'DELETE' }),
  deleteAllLiveChannels: (includeGroups = false) =>
    request<{
      ok: boolean
      deleted_channels: number
      deleted_sources: number
      deleted_groups: number
    }>(`/api/live/channels?include_groups=${includeGroups ? 'true' : 'false'}`, {
      method: 'DELETE',
    }),
  reorderLiveChannels: (group_id: number | null, ids: number[]) =>
    request<{ ok: boolean; ids: number[] }>(
      '/api/live/channels/reorder',
      json('POST', { group_id, ids }),
    ),

  createLiveSource: (payload: {
    channel_id?: number
    catalog_channel_id?: number
    url: string
    label?: string
    logo_id?: number | null
    enabled?: boolean
    sort_order?: number
  }) =>
    request<{ item: LiveSource; probe: LiveProbeResult }>(
      '/api/live/sources',
      json('POST', payload),
    ),
  updateLiveSource: (
    id: number,
    payload: { label?: string; url?: string; enabled?: boolean; sort_order?: number; group_id?: number | null },
  ) =>
    request<{ item: LiveSource }>(`/api/live/sources/${id}`, json('PATCH', payload)),
  reorderLiveSource: (channelId: number, payload: { source_id: number; anchor_id: number; placement: 'before' | 'after' }) =>
    request<{ ok: boolean }>(`/api/live/channels/${channelId}/sources/reorder`, json('POST', payload)),
  deleteLiveSource: (id: number) =>
    request<{ ok: boolean }>(`/api/live/sources/${id}`, { method: 'DELETE' }),
  disabledLiveSources: () => request<{ items: DisabledLiveSource[] }>('/api/live/sources/disabled'),
  deleteDisabledLiveSources: (ids: number[]) =>
    request<{ deleted: number; skipped: number }>('/api/live/sources/disabled/delete', json('POST', { ids })),
  checkLiveSource: (id: number) =>
    request<{ item: LiveSource; probe: LiveProbeResult }>(
      `/api/live/sources/${id}/check`,
      { method: 'POST' },
    ),
  probeLive: (url: string) =>
    request<{ probe: LiveProbeResult }>('/api/live/probe', json('POST', { url })),
  importLive: (payload: { file?: File | null; text?: string; defaultGroup?: string }) => {
    const form = new FormData()
    if (payload.file) form.append('file', payload.file)
    if (payload.text) form.append('text', payload.text)
    form.append('default_group', payload.defaultGroup || '')
    return uploadRequest<LiveImportResult>('/api/live/import', form)
  },
  importLiveStream: async (
    payload: { file?: File | null; text?: string; defaultGroup?: string },
    onEvent: (event: LiveImportEvent) => void,
  ): Promise<LiveImportResult> => {
    const form = new FormData()
    if (payload.file) form.append('file', payload.file)
    if (payload.text) form.append('text', payload.text)
    form.append('default_group', payload.defaultGroup || '')
    const response = await fetch('/api/live/import/stream', {
      method: 'POST',
      credentials: 'include',
      body: form,
    })
    if (!response.ok) {
      let message: string | LiveChannelNameConflict = `请求失败 (${response.status})`
      try {
        const data = await response.json()
        if (typeof data.detail === 'string') message = data.detail
      } catch {
        // keep default message
      }
      throw typeof message === 'string' ? new Error(message) : message
    }
    if (!response.body) throw new Error('当前浏览器不支持流式读取导入日志')
    const reader = response.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    let result: LiveImportResult | null = null

    const consume = (line: string) => {
      const trimmed = line.trim()
      if (!trimmed) return
      const event = JSON.parse(trimmed) as LiveImportEvent
      if (event.type === 'error') throw new Error(event.message)
      if (event.type === 'done') result = event.result
      onEvent(event)
    }

    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const lines = buffer.split('\n')
      buffer = lines.pop() ?? ''
      for (const line of lines) consume(line)
    }
    buffer += decoder.decode()
    for (const line of buffer.split('\n')) consume(line)
    if (!result) throw new Error('导入流提前结束，未收到最终结果')
    return result
  },
  startLiveImport: (payload: {
    file?: File | null
    text?: string
    defaultGroup?: string
  }) => {
    const form = new FormData()
    if (payload.file) form.append('file', payload.file)
    if (payload.text) form.append('text', payload.text)
    form.append('default_group', payload.defaultGroup || '')
    return uploadRequest<{ id: string; status: string }>(
      '/api/live/import/jobs',
      form,
    )
  },
  liveImportJob: (id: string, after = 0) =>
    request<LiveImportJobSnapshot>(
      `/api/live/import/jobs/${encodeURIComponent(id)}?after=${after}`,
    ),
  checkAllLive: () =>
    request<{ item: Task; reused: boolean }>('/api/live/check', { method: 'POST' }),

  logos: (params?: {
    q?: string
    kind?: 'all' | 'preset' | 'custom'
    limit?: number
    offset?: number
  }) => {
    const search = new URLSearchParams()
    if (params?.q) search.set('q', params.q)
    if (params?.kind) search.set('kind', params.kind)
    if (params?.limit !== undefined) search.set('limit', String(params.limit))
    if (params?.offset !== undefined) search.set('offset', String(params.offset))
    return request<{
      total: number
      preset_total: number
      custom_total: number
      items: ChannelLogo[]
    }>(`/api/logos?${search.toString()}`)
  },
  createLogo: (name: string, file: File) => {
    const form = new FormData()
    form.append('name', name)
    form.append('file', file)
    return uploadRequest<{ item: ChannelLogo }>('/api/logos', form)
  },
  renameLogo: (id: number, name: string) =>
    request<{ item: ChannelLogo }>(`/api/logos/${id}`, json('PATCH', { name })),
  replaceLogo: (id: number, name: string, file: File) => {
    const form = new FormData()
    form.append('name', name)
    form.append('file', file)
    return uploadRequest<{ item: ChannelLogo }>('/api/logos/' + id + '/replace', form)
  },
  deleteLogo: (id: number) =>
    request<{ ok: boolean }>(`/api/logos/${id}`, { method: 'DELETE' }),
  syncLogos: () =>
    request<{
      ok: boolean
      added: number
      skipped: number
      removed: number
      directory: string | null
    }>(
      '/api/logos/sync-presets',
      { method: 'POST' },
    ),
}
