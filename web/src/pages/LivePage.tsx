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
import { useEffect, useMemo, useRef, useState, type DragEvent, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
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
import {
  ChannelEditorDialog,
  DeleteAllLiveDialog,
  GroupManagerDialog,
  SourceEditorDialog,
} from '../components/LiveDialogs'
import { ImportLiveDialog } from '../components/ImportLiveDialog'
import { LivePreview } from '../components/LivePreview'
import { LogoPicker } from '../components/LogoPicker'
import { api } from '../lib/api'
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
type DeleteTarget =
  | { kind: 'group'; id: number; name: string; channelCount: number }
  | { kind: 'channel'; id: number; name: string }
  | { kind: 'source'; id: number; name: string }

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

  const groups = groupsQuery.data?.items || []
  const channels = channelsQuery.data?.items || []
  const settings = settingsQuery.data

  const [groupFilter, setGroupFilter] = useState<GroupFilter>('all')
  const [search, setSearch] = useState('')
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [page, setPage] = useState(1)
  const [previewChoice, setPreviewChoice] = useState<{ channelId: number; sourceId: number; attempt: number } | null>(null)
  const [addSourceOpen, setAddSourceOpen] = useState(false)
  const [groupDialogOpen, setGroupDialogOpen] = useState(false)
  const [channelDialogOpen, setChannelDialogOpen] = useState(false)
  const [editingChannel, setEditingChannel] = useState<LiveChannel | null>(null)
  const [sourceDialogOpen, setSourceDialogOpen] = useState(false)
  const [editingSource, setEditingSource] = useState<LiveSource | null>(null)
  const [importOpen, setImportOpen] = useState(false)
  const [deleteAllOpen, setDeleteAllOpen] = useState(false)
  const [draggingGroupId, setDraggingGroupId] = useState<number | null>(null)
  const [dragOverGroupId, setDragOverGroupId] = useState<number | null>(null)
  const [draggingChannelId, setDraggingChannelId] = useState<number | null>(null)
  const [dragOverChannelId, setDragOverChannelId] = useState<number | null>(null)
  const draggingGroupIdRef = useRef<number | null>(null)
  const draggingChannelIdRef = useRef<number | null>(null)
  const previewAreaRef = useRef<HTMLDivElement>(null)
  const [deleteTarget, setDeleteTarget] = useState<DeleteTarget | null>(null)

  const [sourceUrl, setSourceUrl] = useState('')
  const [sourceLabel, setSourceLabel] = useState('')
  const [sourceLogoId, setSourceLogoId] = useState<number | null>(null)
  const [probeSnapshot, setProbeSnapshot] = useState<{ url: string; result: LiveProbeResult } | null>(null)
  const probeResult = probeSnapshot?.url === sourceUrl.trim() ? probeSnapshot.result : null

  const refreshLive = () => {
    queryClient.invalidateQueries({ queryKey: ['live-groups'] })
    queryClient.invalidateQueries({ queryKey: ['live-channels'] })
    queryClient.invalidateQueries({ queryKey: ['dashboard'] })
    queryClient.invalidateQueries({ queryKey: ['settings'] })
    queryClient.invalidateQueries({ queryKey: ['tasks'] })
  }

  const groupOrder = useMemo(() => {
    const map = new Map<number, number>()
    groups.forEach((group, index) => map.set(group.id, index))
    return map
  }, [groups])

  const sortedChannels = useMemo(() => {
    const list = [...channels]
    list.sort((left, right) => {
      const leftGroup =
        left.group_id === null ? Number.MAX_SAFE_INTEGER : groupOrder.get(left.group_id) ?? 0
      const rightGroup =
        right.group_id === null ? Number.MAX_SAFE_INTEGER : groupOrder.get(right.group_id) ?? 0
      if (leftGroup !== rightGroup) return leftGroup - rightGroup
      if (left.sort_order !== right.sort_order) return left.sort_order - right.sort_order
      return left.id - right.id
    })
    return list
  }, [channels, groupOrder])

  const filteredChannels = useMemo(() => {
    const needle = search.trim().toLocaleLowerCase()
    return sortedChannels.filter((channel) => {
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
  }, [groupFilter, search, sortedChannels])

  const selectedChannel = sortedChannels.find((channel) => channel.id === selectedId) || null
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
    if (!filteredChannels.some((channel) => channel.id === selectedId)) {
      setPreviewChoice(null)
      setSelectedId(filteredChannels[0]?.id ?? null)
    }
  }, [filteredChannels, selectedId])

  useEffect(() => {
    if (!selectedChannel) return
    setSourceUrl('')
    setSourceLabel('')
    setProbeSnapshot(null)
    setSourceLogoId(selectedChannel.logo_id ?? null)
  }, [selectedChannel?.id])

  const addSource = useMutation({
    mutationFn: (payload: {
      channel_id: number
      url: string
      label: string
      logo_id: number | null
    }) => api.createLiveSource({ ...payload, enabled: true }),
    onSuccess: (result) => {
      setSourceUrl('')
      setSourceLabel('')
      setProbeSnapshot(null)
      setAddSourceOpen(false)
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

  const sourceUpdate = useMutation({
    mutationFn: ({ id, enabled }: { id: number; enabled: boolean }) =>
      api.updateLiveSource(id, { enabled }),
    onSuccess: () => {
      refreshLive()
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const channelReorder = useMutation({
    mutationFn: ({ groupId, ids }: { groupId: number | null; ids: number[] }) =>
      api.reorderLiveChannels(groupId, ids),
    onSuccess: () => refreshLive(),
    onError: (error: Error) => toast.error(error.message),
  })

  const groupReorder = useMutation({
    mutationFn: (ids: number[]) => api.reorderLiveGroups(ids),
    onSuccess: () => refreshLive(),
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
    mutationFn: async () => {
      if (!deleteTarget) throw new Error('没有待删除对象')
      if (deleteTarget.kind === 'group') {
        return api.deleteLiveGroup(deleteTarget.id, deleteTarget.channelCount > 0)
      }
      if (deleteTarget.kind === 'channel') return api.deleteLiveChannel(deleteTarget.id)
      return api.deleteLiveSource(deleteTarget.id)
    },
    onSuccess: () => {
      const forceGroup =
        deleteTarget?.kind === 'group' && deleteTarget.channelCount > 0
      if (
        forceGroup &&
        selectedChannel?.group_id === deleteTarget.id
      ) {
        setSelectedId(null)
      }
      if (deleteTarget?.kind === 'channel' && selectedId === deleteTarget.id) {
        setSelectedId(null)
      }
      if (deleteTarget?.kind === 'group' && groupFilter === deleteTarget.id) {
        selectGroup('all')
      }
      refreshLive()
      setDeleteTarget(null)
      toast.success(forceGroup ? '已删除分组及其频道' : '已删除')
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const deleteAllMutation = useMutation({
    mutationFn: (includeGroups: boolean) =>
      api.deleteAllLiveChannels(includeGroups),
    onSuccess: (result, includeGroups) => {
      setDeleteAllOpen(false)
      setDeleteTarget(null)
      setSelectedId(null)
      selectGroup('all')
      refreshLive()
      toast.success(
        includeGroups
          ? `已清空 ${result.deleted_channels} 个频道、${result.deleted_groups} 个分组`
          : `已清空 ${result.deleted_channels} 个频道，分组已保留`,
      )
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const allSources = channels.flatMap((channel) => channel.sources)
  const enabledSources = allSources.filter((source) => source.enabled)
  const aliveSources = enabledSources.filter((source) => source.is_alive === true)
  const deadSources = enabledSources.filter((source) => source.is_alive === false)
  const untestedCount = enabledSources.length - aliveSources.length - deadSources.length
  const autoDisabledChannels = channels.filter((channel) => channel.auto_disabled).length
  const ungroupedCount = channels.filter((channel) => channel.group_id === null).length

  function clearGroupDrag() {
    draggingGroupIdRef.current = null
    setDraggingGroupId(null)
    setDragOverGroupId(null)
  }

  function clearChannelDrag() {
    draggingChannelIdRef.current = null
    setDraggingChannelId(null)
    setDragOverChannelId(null)
  }

  function onGroupDragOver(event: DragEvent<HTMLElement>, groupId: number) {
    const sourceId = draggingGroupIdRef.current
    if (sourceId === null || sourceId === groupId) return
    allowDragOver(event)
    setDragOverGroupId(groupId)
  }

  function onChannelDragOver(event: DragEvent<HTMLElement>, channel: LiveChannel) {
    const sourceId = draggingChannelIdRef.current
    const source = sortedChannels.find((item) => item.id === sourceId)
    if (!source || sourceId === channel.id || source.group_id !== channel.group_id) return
    allowDragOver(event)
    setDragOverChannelId(channel.id)
  }

  const moveChannel = (channel: LiveChannel, direction: -1 | 1) => {
    const siblings = sortedChannels.filter((item) => item.group_id === channel.group_id)
    const index = siblings.findIndex((item) => item.id === channel.id)
    const target = index + direction
    if (index < 0 || target < 0 || target >= siblings.length) return
    const ids = siblings.map((item) => item.id)
    ;[ids[index], ids[target]] = [ids[target], ids[index]]
    channelReorder.mutate({ groupId: channel.group_id, ids })
  }

  const dropChannelOn = (sourceId: number, targetId: number) => {
    if (sourceId === targetId) return
    const source = sortedChannels.find((channel) => channel.id === sourceId)
    const target = sortedChannels.find((channel) => channel.id === targetId)
    if (!source || !target || source.group_id !== target.group_id) return
    const siblings = sortedChannels.filter(
      (channel) => channel.group_id === source.group_id,
    )
    const from = siblings.findIndex((channel) => channel.id === sourceId)
    const to = siblings.findIndex((channel) => channel.id === targetId)
    if (from < 0 || to < 0) return
    const ids = siblings.map((channel) => channel.id)
    const [moved] = ids.splice(from, 1)
    ids.splice(to, 0, moved)
    channelReorder.mutate({ groupId: source.group_id, ids })
  }

  const dropGroupOn = (sourceId: number, targetId: number) => {
    if (sourceId === targetId) return
    const ids = groups.map((group) => group.id)
    const from = ids.indexOf(sourceId)
    const to = ids.indexOf(targetId)
    if (from < 0 || to < 0) return
    const [moved] = ids.splice(from, 1)
    ids.splice(to, 0, moved)
    groupReorder.mutate(ids)
  }

  const requestDelete = (target: DeleteTarget) => {
    setGroupDialogOpen(false)
    setDeleteTarget(target)
  }

  const submitAddSource = (event: FormEvent) => {
    event.preventDefault()
    if (!selectedChannel) return toast.error('请先选择频道')
    if (!sourceUrl.trim()) return toast.error('请输入直播源地址')
    addSource.mutate({
      channel_id: selectedChannel.id,
      url: sourceUrl.trim(),
      label: sourceLabel.trim(),
      logo_id: sourceLogoId,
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
        description="管理频道分组与直播线路，支持 TXT 和 M3U 批量导入。"
        actions={(
          <>
            <button type="button" className="btn-ghost" disabled={checkAll.isPending} onClick={() => checkAll.mutate()}>
              {checkAll.isPending ? <Spinner /> : <RefreshCw size={15} />}
              检测全部线路
            </button>
            <button type="button" className="btn-ghost" onClick={() => setImportOpen(true)}>
              <Upload size={15} />
              导入直播源
            </button>
            <button
              type="button"
              className="btn-signal"
              onClick={() => {
                setEditingChannel(null)
                setChannelDialogOpen(true)
              }}
            >
              <Plus size={16} />
              新建频道
            </button>
          </>
        )}
      />

      <section className="live-metrics" aria-label="直播概况">
        <Panel className="live-metric">
          <span className="live-metric-icon"><MonitorPlay size={17} /></span>
          <div>
            <h2>直播频道</h2>
            <p><strong>{channelsQuery.data ? channelsQuery.data.total : '—'}</strong> 个频道
              <span className="live-metric-note"> · {groupsQuery.data ? groups.length : '—'} 个分组</span>
            </p>
          </div>
          {autoDisabledChannels > 0 && <Badge tone="rose">{autoDisabledChannels} 个自动禁用</Badge>}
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
          <Link to="/settings" className="icon-btn" title="检测设置" aria-label="检测设置">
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
                <h2 className="text-[15px] font-semibold">直播频道</h2>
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
                  <button type="button" className="btn-ghost shrink-0" onClick={() => setGroupDialogOpen(true)}>
                    <Settings2 size={14} />
                    分组管理
                  </button>
                </div>
              </div>

              <div className="channel-filters" role="group" aria-label="按频道分组筛选">
                <button type="button" className="channel-filter" aria-pressed={groupFilter === 'all'} onClick={() => selectGroup('all')}>
                  全部分组 <span>{channelsQuery.data.total}</span>
                </button>
                {groups.map((group) => (
                  <button
                    key={group.id}
                    data-group-chip-id={group.id}
                    className={clsx('channel-filter group-filter', draggingGroupId === group.id && 'opacity-45', dragOverGroupId === group.id && 'drop-target')}
                    type="button"
                    aria-pressed={groupFilter === group.id}
                    title="筛选分组或拖动排序"
                    draggable={!groupReorder.isPending}
                    onClick={() => selectGroup(group.id)}
                    onDragStart={(event) => {
                      draggingGroupIdRef.current = group.id
                      writeDragId(event, group.id)
                      setDraggingGroupId(group.id)
                    }}
                    onDragEnd={clearGroupDrag}
                    onDragEnter={(event) => onGroupDragOver(event, group.id)}
                    onDragOver={(event) => onGroupDragOver(event, group.id)}
                    onDrop={(event) => {
                      if (draggingGroupIdRef.current === null) return
                      event.preventDefault()
                      const sourceId = readDragId(event, draggingGroupIdRef.current)
                      clearGroupDrag()
                      if (sourceId !== null) dropGroupOn(sourceId, group.id)
                    }}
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
                  description={channels.length === 0 ? '创建频道后添加线路，或导入 TXT 和 M3U 播放列表。' : '试试其他分组或关键词。'}
                  action={channels.length === 0 ? (
                    <button type="button" className="btn-ghost" onClick={() => setImportOpen(true)}>
                      <Upload size={15} />
                      导入直播源
                    </button>
                  ) : undefined}
                />
              ) : (
                <div className="channel-grid">
                  {visibleChannels.map((channel) => {
                    const status = channelStatus(channel)
                    const selected = channel.id === selectedId
                    const enabledCount = channel.sources.filter((source) => source.enabled).length
                    const siblings = sortedChannels.filter((item) => item.group_id === channel.group_id)
                    const index = siblings.findIndex((item) => item.id === channel.id)
                    return (
                      <div
                        key={channel.id}
                        data-channel-id={channel.id}
                        data-tone={status.dot}
                        className={clsx('channel-card', selected && 'channel-card-active', draggingChannelId === channel.id && 'opacity-45', dragOverChannelId === channel.id && 'drop-target')}
                        draggable={!channelReorder.isPending}
                        onDragStart={(event) => {
                          if (event.target instanceof Element && event.target.closest('.channel-order button')) {
                            event.preventDefault()
                            return
                          }
                          draggingChannelIdRef.current = channel.id
                          writeDragId(event, channel.id)
                          setDraggingChannelId(channel.id)
                        }}
                        onDragEnd={clearChannelDrag}
                        onDragEnter={(event) => onChannelDragOver(event, channel)}
                        onDragOver={(event) => onChannelDragOver(event, channel)}
                        onDrop={(event) => {
                          if (draggingChannelIdRef.current === null) return
                          event.preventDefault()
                          const sourceId = readDragId(event, draggingChannelIdRef.current)
                          clearChannelDrag()
                          if (sourceId !== null) dropChannelOn(sourceId, channel.id)
                        }}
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
                        {siblings.length > 1 && (
                          <div className="channel-order" role="group" aria-label="分组内频道排序">
                            <span className="channel-grip" title="拖动调整分组内顺序" aria-hidden="true"><GripVertical size={13} /></span>
                            <button
                              type="button"
                              className="icon-btn"
                              disabled={index <= 0 || channelReorder.isPending}
                              aria-label={`上移 ${channel.name}`}
                              title="在分组内上移"
                              onClick={() => moveChannel(channel, -1)}
                            ><ChevronUp size={13} /></button>
                            <button
                              type="button"
                              className="icon-btn"
                              disabled={index >= siblings.length - 1 || channelReorder.isPending}
                              aria-label={`下移 ${channel.name}`}
                              title="在分组内下移"
                              onClick={() => moveChannel(channel, 1)}
                            ><ChevronDown size={13} /></button>
                          </div>
                        )}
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
                  setSourceUrl('')
                  setSourceLabel('')
                  setSourceLogoId(selectedChannel.logo_id)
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
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      className="icon-btn"
                      title="编辑频道"
                      aria-label="编辑频道"
                      onClick={() => {
                        setEditingChannel(selectedChannel)
                        setChannelDialogOpen(true)
                      }}
                    ><Pencil size={14} /></button>
                    <button
                      type="button"
                      className="icon-btn hover:text-rose-200"
                      title="删除频道"
                      aria-label="删除频道"
                      onClick={() => requestDelete({ kind: 'channel', id: selectedChannel.id, name: selectedChannel.name })}
                    ><Trash2 size={14} /></button>
                  </div>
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
                        <div key={source.id} className="line-card" data-tone={status.dot}>
                          <span className="line-indicator"><StatusDot tone={status.dot} pulse={checking} /></span>
                          <div className="line-card-heading">
                            <h3 className="truncate text-sm font-semibold" title={name}>{name}</h3>
                            {showKind && <Badge tone="neutral">{kind}</Badge>}
                            <Badge tone={status.tone}>{status.label}</Badge>
                          </div>
                          <code className="line-address" title={source.url} tabIndex={0}>{source.url}</code>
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
                                onClick={() => requestDelete({ kind: 'source', id: source.id, name })}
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

      {addSourceOpen && selectedChannel && (
        <Modal
          open
          onClose={() => setAddSourceOpen(false)}
          title="添加直播线路"
          description={`${selectedChannel.name} · 保存前会自动检测线路可用性。`}
        >
          <form onSubmit={submitAddSource}>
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
              <div>
                <span className="field-label">频道台标（可选）</span>
                <LogoPicker value={sourceLogoId} onChange={setSourceLogoId} />
              </div>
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
              <button type="submit" className="btn-signal" disabled={addSource.isPending || probeUrl.isPending || !sourceUrl.trim()}>
                {addSource.isPending ? <Spinner /> : <Plus size={15} />}
                检测并添加
              </button>
            </div>
          </form>
        </Modal>
      )}

      {groupDialogOpen && (
        <GroupManagerDialog
          open={groupDialogOpen}
          groups={groups}
          channelCount={channels.length}
          onClose={() => setGroupDialogOpen(false)}
          onDelete={(group) =>
            requestDelete({
              kind: 'group',
              id: group.id,
              name: group.name,
              channelCount: group.channel_count ?? 0,
            })
          }
          onDeleteAll={() => {
            setGroupDialogOpen(false)
            setDeleteAllOpen(true)
          }}
        />
      )}
      {channelDialogOpen && (
        <ChannelEditorDialog
          open={channelDialogOpen}
          channel={editingChannel}
          groups={groups}
          onMerged={(channel) => {
            setSearch('')
            selectChannel(channel.id)
          }}
          onClose={() => {
            setChannelDialogOpen(false)
            setEditingChannel(null)
          }}
        />
      )}
      {sourceDialogOpen && editingSource && (
        <SourceEditorDialog
          open={sourceDialogOpen}
          source={editingSource}
          onClose={() => {
            setSourceDialogOpen(false)
            setEditingSource(null)
          }}
        />
      )}
      {importOpen && <ImportLiveDialog onClose={() => setImportOpen(false)} />}
      {deleteAllOpen && (
        <DeleteAllLiveDialog
          open
          channelCount={channels.length}
          sourceCount={allSources.length}
          groupCount={groups.length}
          loading={deleteAllMutation.isPending}
          onClose={() => setDeleteAllOpen(false)}
          onConfirm={(includeGroups) => deleteAllMutation.mutate(includeGroups)}
        />
      )}
      <ConfirmDialog
        open={Boolean(deleteTarget)}
        title={
          deleteTarget?.kind === 'group'
            ? deleteTarget.channelCount > 0
              ? '强制删除频道分组'
              : '删除频道分组'
            : deleteTarget?.kind === 'channel'
              ? '删除频道'
              : '删除直播线路'
        }
        description={
          deleteTarget?.kind === 'group'
            ? deleteTarget.channelCount > 0
              ? `分组「${deleteTarget.name}」内有 ${deleteTarget.channelCount} 个频道。确认强制删除该分组及其所有频道和直播线路？此操作不可恢复。`
              : `确认删除分组「${deleteTarget.name}」？`
            : deleteTarget?.kind === 'channel'
              ? `确认删除频道「${deleteTarget.name}」？该频道下的所有直播线路也会一并删除。`
              : `确认删除直播线路「${deleteTarget?.name || ''}」？删除后该频道可能被自动禁用。`
        }
        confirmLabel={
          deleteTarget?.kind === 'group' && deleteTarget.channelCount > 0
            ? '强制删除'
            : '确认删除'
        }
        loading={deleteMutation.isPending}
        onCancel={() => setDeleteTarget(null)}
        onConfirm={() => deleteMutation.mutate()}
      />
    </div>
  )
}
