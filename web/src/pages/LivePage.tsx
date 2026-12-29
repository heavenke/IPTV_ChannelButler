import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock3,
  GripVertical,
  MonitorPlay,
  Pencil,
  Play,
  Plus,
  RadioTower,
  RefreshCw,
  Search,
  Settings2,
  Trash2,
  Upload,
} from 'lucide-react'
import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { toast } from 'sonner'
import { clsx } from 'clsx'
import {
  Badge,
  ConfirmDialog,
  EmptyState,
  Modal,
  PageHeader,
  Panel,
  Skeleton,
  Spinner,
  StatusDot,
  Toggle,
} from '../components/ui'
import { SourceEditorDialog } from '../components/LiveDialogs'
import { DisabledLiveSourcesDialog } from '../components/DisabledLiveSourcesDialog'
import { LiveSourceAddress } from '../components/LiveSourceAddress'
import { ImportLiveDialog } from '../components/ImportLiveDialog'
import { LivePreview } from '../components/LivePreview'
import { api } from '../lib/api'
import { channelLibraryPath } from '../lib/channelLibraryRoutes'
import { allowDragOver, readDragId, writeDragId } from '../lib/drag'
import { relativeTime } from '../lib/format'
import type {
  LiveChannel,
  LiveProbeResult,
  LiveSource,
} from '../lib/types'
import './live.css'

type GroupFilter = 'all' | 'ungrouped' | number
const CHANNEL_PAGE_SIZE = 12
function channelStatus(channel: LiveChannel): { label: string; tone: 'neutral' | 'mint' | 'amber' | 'rose'; dot: string } {
  if (!channel.enabled || channel.group?.enabled === false) return { label: '已停用', tone: 'neutral', dot: 'muted' }
  if (channel.auto_disabled) return { label: '自动禁用', tone: 'rose', dot: 'rose' }
  if (channel.group?.auto_disabled) return { label: '分组自动禁用', tone: 'rose', dot: 'rose' }
  const enabled = channel.sources.filter((source) => source.enabled)
  if (enabled.length === 0) return { label: '无启用线路', tone: 'neutral', dot: 'muted' }
  if (channel.alive_source_count === enabled.length) return { label: '可用', tone: 'mint', dot: 'mint' }
  if (channel.alive_source_count > 0) return { label: '部分可用', tone: 'amber', dot: 'amber' }
  if (enabled.some((source) => source.is_alive === false)) return { label: '未检出可用线路', tone: 'amber', dot: 'amber' }
  return { label: '待检测', tone: 'amber', dot: 'amber' }
}

function sourceStatus(source: LiveSource): { label: string; tone: 'neutral' | 'mint' | 'amber' | 'rose'; dot: string } {
  if (!source.enabled) return { label: '已停用', tone: 'neutral', dot: 'muted' }
  if (source.is_alive === true) return { label: '可用', tone: 'mint', dot: 'mint' }
  if (source.is_alive === false) return { label: '失效', tone: 'rose', dot: 'rose' }
  return { label: '未检测', tone: 'amber', dot: 'amber' }
}

function kindLabel(kind: string | null): string {
  if (kind === 'hls') return 'HLS'
  if (kind === 'direct') return '直连流'
  if (kind === 'http_error') return 'HTTP 异常'
  if (kind === 'timeout') return '超时'
  if (kind === 'network') return '网络错误'
  if (kind === 'invalid') return '无效内容'
  if (kind === 'unsupported') return '不支持的协议'
  return ''
}

function probeSummary(result: LiveProbeResult): string {
  if (!result.ok) return result.error || '直播源不可用'
  const parts = [kindLabel(result.kind) || result.kind]
  if (result.status_code) parts.push(`HTTP ${result.status_code}`)
  if (result.bytes_read) parts.push(`读取 ${result.bytes_read} 字节`)
  if (result.latency_ms) parts.push(`${result.latency_ms} ms`)
  return parts.join(' · ')
}

function channelLogo(channel: LiveChannel) {
  return (
    <span className="channel-mark">
      {channel.logo ? (
        <img src={channel.logo.image_url} alt="" draggable={false} loading="lazy" />
      ) : (
        <MonitorPlay size={18} aria-hidden="true" />
      )}
    </span>
  )
}

export default function LivePage() {
  const queryClient = useQueryClient()
  const [params] = useSearchParams()
  const groupsQuery = useQuery({
    queryKey: ['live-groups'],
    queryFn: api.liveGroups,
    refetchInterval: 15000,
  })
  const channelsQuery = useQuery({
    queryKey: ['live-channels'],
    queryFn: () => api.liveChannels({ limit: 5000 }),
    refetchInterval: 15000,
  })
  const settingsQuery = useQuery({
    queryKey: ['settings'],
    queryFn: api.settings,
    refetchInterval: 15000,
  })

  const groups = groupsQuery.data?.items.filter((item) => (item.channel_count ?? 0) > 0) ?? []
  const records = channelsQuery.data?.items
  const channels = useMemo(() => {
    const unique = new Map<number, LiveChannel>()
    for (const channel of records ?? []) {
      const id = channel.catalog_channel_id ?? -channel.id
      const linked = unique.get(id)
      if (linked) {
        linked.sources.push(...channel.sources)
        linked.source_count += channel.source_count
        linked.alive_source_count += channel.alive_source_count
        linked.enabled ||= channel.enabled
        linked.auto_disabled &&= channel.auto_disabled
      } else {
        unique.set(id, { ...channel, sources: [...channel.sources] })
      }
    }
    return [...unique.values()]
  }, [records])
  const settings = settingsQuery.data

  const [groupFilter, setGroupFilter] = useState<GroupFilter>('all')
  const [search, setSearch] = useState('')
  const [selectedId, setSelectedId] = useState<number | null>(() => Number(params.get('channel')) || null)
  const [page, setPage] = useState(1)
  const [previewChoice, setPreviewChoice] = useState<{ channelId: number; sourceId: number; attempt: number } | null>(null)
  const [addSourceOpen, setAddSourceOpen] = useState(false)
  const [importOpen, setImportOpen] = useState(false)
  const [disabledSourcesOpen, setDisabledSourcesOpen] = useState(false)
  const [attachNew, setAttachNew] = useState(false)
  const [catalogChannelId, setCatalogChannelId] = useState('')
  const [catalogSearch, setCatalogSearch] = useState('')
  const catalogMatches = useQuery({
    queryKey: ['channel-library', 'live-picker', catalogSearch],
    queryFn: () => api.channelLibrary({ q: catalogSearch.trim() || undefined, limit: 80 }),
    enabled: addSourceOpen && attachNew,
  })
  const [sourceDialogOpen, setSourceDialogOpen] = useState(false)
  const [editingSource, setEditingSource] = useState<LiveSource | null>(null)
  const previewAreaRef = useRef<HTMLDivElement>(null)
  const draggedSourceId = useRef<number | null>(null)
  const [sourceDrop, setSourceDrop] = useState<{ id: number; placement: 'before' | 'after' } | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<LiveSource | null>(null)

  const [sourceUrl, setSourceUrl] = useState('')
  const [sourceLabel, setSourceLabel] = useState('')
  const [probeSnapshot, setProbeSnapshot] = useState<{ url: string; result: LiveProbeResult } | null>(null)
  const probeResult = probeSnapshot?.url === sourceUrl.trim() ? probeSnapshot.result : null

  const refreshLive = () => {
    queryClient.invalidateQueries({ queryKey: ['live-groups'] })
    queryClient.invalidateQueries({ queryKey: ['live-channels'] })
    queryClient.invalidateQueries({ queryKey: ['dashboard'] })
    queryClient.invalidateQueries({ queryKey: ['settings'] })
    queryClient.invalidateQueries({ queryKey: ['tasks'] })
  }

  const filteredChannels = useMemo(() => {
    const needle = search.trim().toLocaleLowerCase()
    return channels.filter((channel) => {
      if (groupFilter === 'ungrouped' && channel.group_id !== null) return false
      if (typeof groupFilter === 'number' && channel.group_id !== groupFilter) return false
      if (!needle) return true
      return (
        channel.name.toLocaleLowerCase().includes(needle) ||
        channel.sources.some(
          (source) =>
            source.label.toLocaleLowerCase().includes(needle) ||
            source.url.toLocaleLowerCase().includes(needle),
        )
      )
    })
  }, [groupFilter, search, channels])

  const selectedChannel = channels.find((channel) => channel.id === selectedId) || null
  const selectedStatus = selectedChannel ? channelStatus(selectedChannel) : null
  const selectedSources = [...(selectedChannel?.sources ?? [])]
    .sort((left, right) => left.sort_order - right.sort_order || left.id - right.id)
  const requestedSource = previewChoice?.channelId === selectedId
    ? selectedSources.find((source) => source.id === previewChoice.sourceId && source.enabled)
    : undefined
  const previewSource = requestedSource
    ?? selectedSources.find((source) => source.enabled && source.is_alive)
    ?? selectedSources.find((source) => source.enabled)
  const pageCount = Math.max(1, Math.ceil(filteredChannels.length / CHANNEL_PAGE_SIZE))
  const currentPage = Math.min(page, pageCount)
  const pageStart = (currentPage - 1) * CHANNEL_PAGE_SIZE
  const visibleChannels = filteredChannels.slice(pageStart, pageStart + CHANNEL_PAGE_SIZE)

  function selectGroup(filter: GroupFilter) {
    setGroupFilter(filter)
    setPage(1)
  }

  function selectChannel(id: number) {
    if (id !== selectedId) setPreviewChoice(null)
    setSelectedId(id)
  }

  useEffect(() => {
    if (page > pageCount) setPage(pageCount)
  }, [page, pageCount])

  useEffect(() => {
    if (!channelsQuery.data) return
    if (!filteredChannels.some((channel) => channel.id === selectedId)) {
      setPreviewChoice(null)
      setSelectedId(filteredChannels[0]?.id ?? null)
    }
  }, [channelsQuery.data, filteredChannels, selectedId])

  useEffect(() => {
    if (!selectedChannel) return
    setSourceUrl('')
    setSourceLabel('')
    setProbeSnapshot(null)
  }, [selectedChannel?.id])

  const addSource = useMutation({
    mutationFn: (payload: {
      channel_id?: number
      catalog_channel_id?: number
      url: string
      label: string
    }) => api.createLiveSource({ ...payload, enabled: true }),
    onSuccess: (result) => {
      setSourceUrl('')
      setSourceLabel('')
      setProbeSnapshot(null)
      setAddSourceOpen(false)
      setPreviewChoice(null)
      const attached = records?.find((item) => item.id === result.item.channel_id)
      const master = attached?.catalog_channel_id
      const target = master ? channels.find((item) => item.catalog_channel_id === master)?.id : undefined
      setSelectedId(target ?? result.item.channel_id)
      setGroupFilter('all')
      setSearch('')
      refreshLive()
      toast.success(`线路已添加 · ${kindLabel(result.probe.kind) || '可用'}`)
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const probeUrl = useMutation({
    mutationFn: (url: string) => api.probeLive(url),
    onSuccess: (result, url) => setProbeSnapshot({ url, result: result.probe }),
    onError: (error: Error) => toast.error(error.message),
  })

  const sourceCheck = useMutation({
    mutationFn: (id: number) => api.checkLiveSource(id),
    onSuccess: (result) => {
      refreshLive()
      if (result.probe.ok) toast.success(`检测通过 · ${probeSummary(result.probe)}`)
      else toast.error(`检测失败 · ${probeSummary(result.probe)}`)
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const sourceReorder = useMutation({
    mutationFn: ({ channelId, sourceId, anchorId, placement }: {
      channelId: number; sourceId: number; anchorId: number; placement: 'before' | 'after'
    }) => api.reorderLiveSource(channelId, { source_id: sourceId, anchor_id: anchorId, placement }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['live-channels'] }),
    onError: (error: Error) => toast.error(error.message),
  })

  function moveSource(sourceId: number, anchorId: number, placement: 'before' | 'after') {
    if (selectedChannel && sourceId !== anchorId && !sourceReorder.isPending) {
      sourceReorder.mutate({ channelId: selectedChannel.id, sourceId, anchorId, placement })
    }
  }

  function finishSourceDrag() {
    draggedSourceId.current = null
    setSourceDrop(null)
  }

  const sourceUpdate = useMutation({
    mutationFn: ({ id, enabled }: { id: number; enabled: boolean }) =>
      api.updateLiveSource(id, { enabled }),
    onSuccess: () => {
      refreshLive()
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const checkAll = useMutation({
    mutationFn: api.checkAllLive,
    onSuccess: (result) => {
      refreshLive()
      toast.success(
        result.reused
          ? '已有直播检测任务正在运行'
          : '直播检测任务已排队，完成后会自动更新状态',
      )
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const deleteMutation = useMutation({
    mutationFn: (source: LiveSource) => api.deleteLiveSource(source.id),
    onSuccess: () => {
      setDeleteTarget(null)
      refreshLive()
      toast.success('已删除直播线路')
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const allSources = channels.flatMap((channel) => channel.sources)
  const enabledSources = allSources.filter((source) => source.enabled)
  const aliveSources = enabledSources.filter((source) => source.is_alive === true)
  const deadSources = enabledSources.filter((source) => source.is_alive === false)
  const untestedCount = enabledSources.length - aliveSources.length - deadSources.length
  const autoDisabledChannels = channels.filter((channel) => channel.auto_disabled).length
  const hasManuallyDisabledSource = allSources.some((source) => !source.enabled)
  const ungroupedCount = channels.filter((channel) => channel.group_id === null).length

  const submitAddSource = (event: FormEvent) => {
    event.preventDefault()
    if (attachNew ? !catalogChannelId : !selectedChannel) return toast.error('请先选择频道')
    if (!sourceUrl.trim()) return toast.error('请输入直播源地址')
    addSource.mutate({
      ...(attachNew ? { catalog_channel_id: Number(catalogChannelId) } : { channel_id: selectedChannel!.id }),
      url: sourceUrl.trim(),
      label: sourceLabel.trim(),
    })
  }

  const submitProbe = () => {
    if (!sourceUrl.trim()) return toast.error('请输入直播源地址')
    setProbeSnapshot(null)
    probeUrl.mutate(sourceUrl.trim())
  }

  const loading = groupsQuery.isLoading || channelsQuery.isLoading

  return (
    <div>
      <PageHeader
        title="直播源管理"
        actions={(
          <>
            <button type="button" className="btn-ghost" disabled={checkAll.isPending} onClick={() => checkAll.mutate()}>
              {checkAll.isPending ? <Spinner /> : <RefreshCw size={15} />}
              检测全部线路
            </button>
            <button type="button" className="btn-ghost" onClick={() => setImportOpen(true)}><Upload size={15} />导入直播源</button>
            <button type="button" className="btn-signal" onClick={() => {
              setAttachNew(true)
              setCatalogChannelId('')
              setCatalogSearch('')
              setSourceUrl('')
              setSourceLabel('')
              setProbeSnapshot(null)
              setAddSourceOpen(true)
            }}><Plus size={15} />添加直播线路</button>
          </>
        )}
      />

      <section className="live-metrics" aria-label="直播概况">
        <Panel className="live-metric">
          <span className="live-metric-icon"><MonitorPlay size={17} /></span>
          <div>
            <h2>直播频道</h2>
            <p><strong>{channelsQuery.data ? channels.length : '—'}</strong> 个频道
              <span className="live-metric-note"> · {groupsQuery.data ? groups.length : '—'} 个分组</span>
            </p>
          </div>
          {(autoDisabledChannels > 0 || hasManuallyDisabledSource) && (
            <button type="button" className="shrink-0 rounded-full hover:bg-white/10 focus-visible:outline focus-visible:outline-signal-violet"
              title="管理已禁用线路" onClick={() => setDisabledSourcesOpen(true)}>
              <Badge tone="rose">{autoDisabledChannels > 0 ? `${autoDisabledChannels} 个自动禁用` : '管理已停用线路'}</Badge>
            </button>
          )}
        </Panel>
        <Panel className="live-metric">
          <span className="live-metric-icon metric-mint"><RadioTower size={17} /></span>
          <div>
            <h2>可用线路</h2>
            <p><strong>{channelsQuery.data ? aliveSources.length : '—'}</strong> 条可用
              <span className="live-metric-note"> · {channelsQuery.data ? enabledSources.length : '—'} 条已启用</span>
            </p>
          </div>
        </Panel>
        <Panel className="live-metric">
          <span className="live-metric-icon metric-mint"><Clock3 size={17} /></span>
          <div>
            <h2>定时检测</h2>
            <p><strong>{settings ? settings.live_check_enabled ? '已开启' : '已关闭' : '—'}</strong>
              {settings?.live_check_enabled && <span className="live-metric-note"> · 每 {settings.live_check_interval_hours} 小时</span>}
            </p>
          </div>
          <Link to="/tasks/schedule" className="icon-btn" title="检测设置" aria-label="检测设置">
            <Settings2 size={15} />
          </Link>
        </Panel>
      </section>

      {loading ? (
        <div className="live-workspace" aria-label="正在加载直播数据" aria-busy="true">
          <Skeleton className="h-80" />
          <Skeleton className="h-80" />
        </div>
      ) : !groupsQuery.data || !channelsQuery.data ? (
        <Panel className="mt-4 p-4">
          <EmptyState
            icon={<AlertTriangle size={19} />}
            title="直播频道加载失败"
            action={<button type="button" className="btn-ghost" onClick={refreshLive}>重试</button>}
          />
        </Panel>
      ) : (
        <div className="live-workspace">
          <div className="live-main">
            <div ref={previewAreaRef}>
              <LivePreview
                key={`${selectedId}:${previewSource?.id ?? ''}:${requestedSource ? previewChoice?.attempt : 0}:${previewSource?.url ?? ''}`}
                channel={selectedChannel}
                source={previewSource}
                autoStart={Boolean(requestedSource)}
              />
            </div>
            <Panel className="channel-panel">
              <div className="channel-heading">
                <h2 className="text-[15px] font-semibold">选择频道</h2>
                <div className="channel-tools">
                  <label className="channel-search">
                    <Search size={15} aria-hidden="true" />
                    <input
                      className="field"
                      type="search"
                      aria-label="搜索频道、线路名称或地址"
                      placeholder="搜索频道、线路名称或地址"
                      value={search}
                      onChange={(event) => {
                        setSearch(event.target.value)
                        setPage(1)
                      }}
                    />
                  </label>
                </div>
              </div>

              <div className="channel-filters" role="group" aria-label="按频道分组筛选">
                <button type="button" className="channel-filter" aria-pressed={groupFilter === 'all'} onClick={() => selectGroup('all')}>
                  全部分组 <span>{channels.length}</span>
                </button>
                {groups.map((group) => (
                  <button
                    key={group.id}
                    className="channel-filter max-w-48 min-w-0"
                    type="button"
                    aria-pressed={groupFilter === group.id}
                    onClick={() => selectGroup(group.id)}
                  >
                    {(!group.enabled || group.auto_disabled) && <StatusDot tone={group.auto_disabled ? 'rose' : 'muted'} />}
                    <span className="truncate !text-inherit">{group.name}</span>
                    <span>{group.channel_count ?? channels.filter((channel) => channel.group_id === group.id).length}</span>
                  </button>
                ))}
                <button type="button" className="channel-filter" aria-pressed={groupFilter === 'ungrouped'} onClick={() => selectGroup('ungrouped')}>
                  未分组 <span>{ungroupedCount}</span>
                </button>
              </div>

              {visibleChannels.length === 0 ? (
                <EmptyState
                  icon={<MonitorPlay size={19} />}
                  title={channels.length === 0 ? '还没有直播频道' : '没有匹配的频道'}
                  description={channels.length === 0 ? '前往频道库创建或导入频道。' : '试试其他分组或关键词。'}
                  action={channels.length === 0 ? (
                    <Link to={channelLibraryPath} className="btn-ghost">前往频道库</Link>
                  ) : undefined}
                />
              ) : (
                <div className="channel-grid">
                  {visibleChannels.map((channel) => {
                    const status = channelStatus(channel)
                    const selected = channel.id === selectedId
                    const enabledCount = channel.sources.filter((source) => source.enabled).length
                    return (
                      <div
                        key={channel.id}
                        data-channel-id={channel.id}
                        data-tone={status.dot}
                        className={clsx('channel-card', selected && 'channel-card-active')}
                      >
                        <button type="button" className="channel-select" aria-pressed={selected} onClick={() => selectChannel(channel.id)}>
                          {channelLogo(channel)}
                          <span className="channel-name" title={channel.name}>{channel.name}</span>
                          <span className="channel-state" data-tone={status.dot}>
                            <StatusDot tone={status.dot} />
                            <span className="truncate">{status.label}</span>
                          </span>
                          <span className="channel-count" title={`已启用 ${enabledCount} 条线路，其中 ${channel.alive_source_count} 条可用`}>
                            {channel.alive_source_count} / {enabledCount} 条可用
                          </span>
                        </button>
                      </div>
                    )
                  })}
                </div>
              )}
              {pageCount > 1 && (
                <div className="channel-pagination">
                  <span>
                    第 {pageStart + 1}{visibleChannels.length > 1 && `–${pageStart + visibleChannels.length}`} 个，
                    共 {filteredChannels.length} 个频道
                  </span>
                  <div className="flex items-center gap-1.5">
                    <button type="button" className="icon-btn" aria-label="上一页" disabled={currentPage <= 1} onClick={() => setPage(currentPage - 1)}>
                      <ArrowLeft size={14} />
                    </button>
                    <button type="button" className="icon-btn" aria-label="下一页" disabled={currentPage >= pageCount} onClick={() => setPage(currentPage + 1)}>
                      <ArrowRight size={14} />
                    </button>
                  </div>
                </div>
              )}
            </Panel>
          </div>

          <Panel className="line-panel">
            <div className="line-heading">
              <div className="min-w-0">
                <h2 className="text-[15px] font-semibold">线路监控</h2>
                {selectedChannel && selectedStatus && (
                  <div className="line-subtitle">
                    <span className="truncate" title={selectedChannel.name}>{selectedChannel.name}</span>
                    <span className="truncate text-white/55" title={selectedChannel.group?.name}>{selectedChannel.group?.name || '未分组'}</span>
                    <Badge tone={selectedStatus.tone}>{selectedStatus.label}</Badge>
                  </div>
                )}
              </div>
              {selectedChannel && (
                <button type="button" className="btn-ghost shrink-0" onClick={() => {
                  setAttachNew(false)
                  setSourceUrl('')
                  setSourceLabel('')
                  setProbeSnapshot(null)
                  setAddSourceOpen(true)
                }}>
                  <Plus size={15} />
                  添加线路
                </button>
              )}
            </div>
            {selectedChannel ? (
              <>
                <div className="line-channel-actions">
                  <span>
                    {selectedChannel.logo ? `台标：${selectedChannel.logo.name}` : '未设台标'}
                  </span>
                  <Link className="text-xs text-violet-200 hover:underline" to={channelLibraryPath}>
                    在频道库编辑
                  </Link>
                </div>

                {selectedSources.length === 0 ? (
                  <p className="line-empty">该频道尚未添加线路。</p>
                ) : (
                  <div className="line-list">
                    {selectedSources.map((source, index) => {
                      const status = sourceStatus(source)
                      const name = source.label || `线路 ${index + 1}`
                      const kind = kindLabel(source.last_check_kind)
                      const checking = sourceCheck.isPending && sourceCheck.variables === source.id
                      const showKind = source.last_check_kind === 'hls' || source.last_check_kind === 'direct'
                      return (
                        <div key={source.id} data-tone={status.dot}
                          className={clsx('line-card', sourceDrop?.id === source.id && (sourceDrop.placement === 'before'
                            ? 'before:absolute before:inset-x-3 before:top-0 before:h-0.5 before:bg-signal-cyan'
                            : 'after:absolute after:inset-x-3 after:bottom-0 after:h-0.5 after:bg-signal-cyan'))}
                          onDragOver={(event) => {
                            if (draggedSourceId.current === null || draggedSourceId.current === source.id || sourceReorder.isPending) return
                            allowDragOver(event)
                            const row = event.currentTarget.getBoundingClientRect()
                            setSourceDrop({ id: source.id, placement: event.clientY < row.top + row.height / 2 ? 'before' : 'after' })
                          }}
                          onDrop={(event) => {
                            if (draggedSourceId.current === null) return
                            event.preventDefault()
                            const id = readDragId(event, draggedSourceId.current)
                            const row = event.currentTarget.getBoundingClientRect()
                            if (id !== null) moveSource(id, source.id, event.clientY < row.top + row.height / 2 ? 'before' : 'after')
                            finishSourceDrag()
                          }}>
                          <span className="line-indicator"><StatusDot tone={status.dot} pulse={checking} /></span>
                          <div className="line-card-heading">
                            {selectedSources.length > 1 && (
                              <span className="inline-flex shrink-0 cursor-grab p-1 text-white/55 active:cursor-grabbing"
                                draggable={!sourceReorder.isPending} title="拖动调整线路分发顺序"
                                onDragStart={(event) => {
                                  draggedSourceId.current = source.id
                                  writeDragId(event, source.id)
                                }}
                                onDragEnd={finishSourceDrag}>
                                <GripVertical size={15} aria-hidden="true" />
                              </span>
                            )}
                            <h3 className="truncate text-sm font-semibold" title={name}>{name}</h3>
                            {showKind && <Badge tone="neutral">{kind}</Badge>}
                            <Badge tone={status.tone}>{status.label}</Badge>
                            {selectedSources.length > 1 && (
                              <div className="flex shrink-0 gap-1">
                                <button type="button" className="icon-btn h-6 w-6" aria-label={`上移 ${name}`}
                                  disabled={index === 0 || sourceReorder.isPending}
                                  onClick={() => moveSource(source.id, selectedSources[index - 1].id, 'before')}><ChevronUp size={13} /></button>
                                <button type="button" className="icon-btn h-6 w-6" aria-label={`下移 ${name}`}
                                  disabled={index === selectedSources.length - 1 || sourceReorder.isPending}
                                  onClick={() => moveSource(source.id, selectedSources[index + 1].id, 'after')}><ChevronDown size={13} /></button>
                              </div>
                            )}
                          </div>
                          <LiveSourceAddress url={source.url} />
                          {source.last_error && !source.is_alive && (
                            <p className="line-error">{source.last_error}</p>
                          )}
                          <div className="line-card-footer">
                            <div className="line-reading">
                              {source.last_check_ms !== null ? (
                                <p><strong>{source.last_check_ms}<small> ms</small></strong> <span>检测耗时</span></p>
                              ) : (
                                <p>尚未检测</p>
                              )}
                              {source.last_checked_at && (
                                <p className="line-reading-time">
                                  {relativeTime(source.last_checked_at)}
                                  {source.last_http_status ? ` · HTTP ${source.last_http_status}` : ''}
                                </p>
                              )}
                            </div>
                            <div className="line-actions">
                              <Toggle
                                checked={source.enabled}
                                disabled={sourceUpdate.isPending}
                                title={source.enabled ? '停用线路' : '启用线路'}
                                onChange={(enabled) => sourceUpdate.mutate({ id: source.id, enabled })}
                              />
                              <button
                                type="button"
                                className="icon-btn"
                                disabled={!source.enabled}
                                aria-label={`预览 ${name}`}
                                title="预览此线路"
                                onClick={() => {
                                  setPreviewChoice((previous) => ({
                                    channelId: selectedChannel.id,
                                    sourceId: source.id,
                                    attempt: (previous?.attempt ?? 0) + 1,
                                  }))
                                  previewAreaRef.current?.scrollIntoView({ block: 'nearest' })
                                }}
                              ><Play size={13} /></button>
                              <button
                                type="button"
                                className="icon-btn"
                                disabled={sourceCheck.isPending}
                                aria-label={`检测 ${name}`}
                                title="立即检测"
                                onClick={() => sourceCheck.mutate(source.id)}
                              >{checking ? <Spinner className="h-3.5 w-3.5" /> : <RefreshCw size={13} />}</button>
                              <button
                                type="button"
                                className="icon-btn"
                                title="编辑线路"
                                aria-label={`编辑 ${name}`}
                                onClick={() => {
                                  setEditingSource(source)
                                  setSourceDialogOpen(true)
                                }}
                              ><Pencil size={13} /></button>
                              <button
                                type="button"
                                className="icon-btn hover:text-rose-200"
                                title="删除线路"
                                aria-label={`删除 ${name}`}
                                onClick={() => setDeleteTarget(source)}
                              ><Trash2 size={13} /></button>
                            </div>
                          </div>
                        </div>
                      )
                    })}
                  </div>
                )}
              </>
            ) : (
              <p className="line-empty">选择频道后查看线路及检测结果。</p>
            )}

            <div className="patrol-card">
              <h3><RadioTower size={15} aria-hidden="true" /> 全部已启用线路</h3>
              {enabledSources.length > 0 ? (
                <>
                  <div className="patrol-bar" aria-hidden="true">
                    <span className="bg-signal-mint" style={{ flexGrow: aliveSources.length }} />
                    <span className="bg-signal-rose" style={{ flexGrow: deadSources.length }} />
                    <span className="bg-white/25" style={{ flexGrow: untestedCount }} />
                  </div>
                  <div className="patrol-legend">
                    <span><StatusDot tone="mint" /> 可用 {aliveSources.length}</span>
                    <span><StatusDot tone="rose" /> 失效 {deadSources.length}</span>
                    <span><StatusDot tone="muted" /> 未检测 {untestedCount}</span>
                  </div>
                </>
              ) : <p className="patrol-empty">暂无已启用的线路</p>}
              {(settings?.last_live_check_at || settings?.live_check_enabled && settings.next_live_check_at) && (
                <div className="patrol-timing">
                  {settings.last_live_check_at && <span>上次检测 {relativeTime(settings.last_live_check_at)}</span>}
                  {settings.live_check_enabled && settings.next_live_check_at && (
                    <span>下次检测 {relativeTime(settings.next_live_check_at)}</span>
                  )}
                </div>
              )}
            </div>
          </Panel>
        </div>
      )}

      {addSourceOpen && (attachNew || selectedChannel) && (
        <Modal
          open
          onClose={() => setAddSourceOpen(false)}
          title="添加直播线路"
          description={attachNew ? '选择频道库中的频道，检测通过后添加线路。' : selectedChannel?.name}
        >
          <form onSubmit={submitAddSource}>
            {attachNew && <div className="mb-3 space-y-2">
              <input className="field" type="search" aria-label="搜索频道库" placeholder="搜索频道库"
                value={catalogSearch} onChange={(event) => { setCatalogSearch(event.target.value); setCatalogChannelId('') }} />
              <select className="field" aria-label="选择频道库中的频道" value={catalogChannelId} onChange={(event) => setCatalogChannelId(event.target.value)}>
                <option value="">选择频道</option>
                {(catalogMatches.data?.items ?? []).map((channel) => <option key={channel.id} value={channel.id}>{channel.name}{channel.group_name ? ' · ' + channel.group_name : ''}</option>)}
              </select>
              <Link className="text-xs text-violet-200 hover:underline" to={channelLibraryPath}>在频道库创建或管理频道</Link>
            </div>}
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="sm:col-span-2">
                <span className="field-label">直播地址</span>
                <input
                  className="field font-mono text-xs"
                  value={sourceUrl}
                  onChange={(event) => {
                    setSourceUrl(event.target.value)
                    setProbeSnapshot(null)
                  }}
                  placeholder="可填写 HTTP、HTTPS 或 RTSP 地址"
                  autoFocus
                />
              </label>
              <label>
                <span className="field-label">线路名称（可选）</span>
                <input className="field" value={sourceLabel} onChange={(event) => setSourceLabel(event.target.value)} placeholder="例如：主线路" />
              </label>
            </div>
            {probeResult && (
              <div role="status" className={clsx(
                'mt-3 flex items-start gap-2 rounded-lg border px-3.5 py-2.5 text-xs leading-5',
                probeResult.ok ? 'border-signal-mint/20 bg-signal-mint/[0.06] text-emerald-100' : 'border-signal-rose/20 bg-signal-rose/[0.06] text-rose-100',
              )}>
                {probeResult.ok ? <CheckCircle2 className="mt-0.5 shrink-0" size={15} /> : <AlertTriangle className="mt-0.5 shrink-0" size={15} />}
                {probeResult.ok ? '线路可用 · ' : '检测失败 · '}{probeSummary(probeResult)}
              </div>
            )}
            <div className="mt-4 flex flex-wrap justify-end gap-2">
              <button type="button" className="btn-ghost" disabled={probeUrl.isPending || addSource.isPending || !sourceUrl.trim()} onClick={submitProbe}>
                {probeUrl.isPending ? <Spinner /> : <RefreshCw size={14} />}
                仅检测
              </button>
              <button type="submit" className="btn-signal" disabled={addSource.isPending || probeUrl.isPending || !sourceUrl.trim() || (attachNew && !catalogChannelId)}>
                {addSource.isPending ? <Spinner /> : <Plus size={15} />}
                检测并添加
              </button>
            </div>
          </form>
        </Modal>
      )}

      {sourceDialogOpen && editingSource && (
        <SourceEditorDialog
          open={sourceDialogOpen}
          source={editingSource}
          groupId={records?.find((channel) => channel.id === editingSource.channel_id)?.group_id ?? null}
          onClose={() => {
            setSourceDialogOpen(false)
            setEditingSource(null)
          }}
        />
      )}
      {importOpen && <ImportLiveDialog onClose={() => setImportOpen(false)} />}
      {disabledSourcesOpen && <DisabledLiveSourcesDialog onClose={() => setDisabledSourcesOpen(false)} onRemoved={refreshLive} />}
      <ConfirmDialog
        open={Boolean(deleteTarget)}
        title="删除直播线路"
        description={deleteTarget && deleteTarget.label ? '确认删除直播线路「' + deleteTarget.label + '」？' : '确认删除这条直播线路？'}
        confirmLabel="确认删除"
        loading={deleteMutation.isPending}
        onCancel={() => setDeleteTarget(null)}
        onConfirm={() => { if (deleteTarget) deleteMutation.mutate(deleteTarget) }}
      />
    </div>
  )
}
