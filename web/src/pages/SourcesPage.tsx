import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Copy,
  Globe2,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  ShieldCheck,
  Trash2,
} from 'lucide-react'
import { useEffect, useMemo, useState, type FormEvent, type ReactNode } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { toast } from 'sonner'
import { clsx } from 'clsx'
import { Badge, EmptyState, Modal, PageHeader, Panel, Skeleton, Spinner, StatusDot, Toggle } from '../components/ui'
import { api } from '../lib/api'
import { copyText, dateTime, intervalLabel, relativeTime } from '../lib/format'
import type { Source } from '../lib/types'

const INTERVALS = [30, 60, 180, 360, 720, 1440]

interface SourceForm {
  name: string
  source_type: 'xmltv' | 'diyp'
  url: string
  channelsText: string
  merge_priority: number
  interval_minutes: number
  schedule_enabled: boolean
  enabled: boolean
}

function emptyForm(): SourceForm {
  return {
    name: '',
    source_type: 'xmltv',
    url: '',
    channelsText: '',
    merge_priority: 100,
    interval_minutes: 360,
    schedule_enabled: false,
    enabled: true,
  }
}

function formFromSource(source: Source): SourceForm {
  const config = source.config || {}
  const channels = Array.isArray(config.channels) ? config.channels : []
  return {
    name: source.name,
    source_type: source.provider === 'diyp' ? 'diyp' : 'xmltv',
    url: String(config.url_template || config.url || ''),
    channelsText: channels.join('\n'),
    merge_priority: source.merge_priority,
    interval_minutes: source.interval_minutes,
    schedule_enabled: source.schedule_enabled,
    enabled: source.enabled,
  }
}

export function SourcesPage() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const sources = useQuery({ queryKey: ['sources'], queryFn: api.sources })
  const iptv = useQuery({ queryKey: ['iptv'], queryFn: api.iptvSettings })
  const switchIptv = useMutation({
    mutationFn: api.updateIptvEpg,
    onSuccess: (result) => queryClient.setQueryData(['iptv'], result),
    onError: (error: Error) => toast.error(error.message),
  })
  const [modalOpen, setModalOpen] = useState(false)
  const [editing, setEditing] = useState<Source | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<Source | null>(null)

  const replaceSource = (item: Source) => {
    queryClient.setQueryData<{ items: Source[] }>(['sources'], (current) => {
      if (!current) return current
      return { items: current.items.map((source) => (source.id === item.id ? item : source)) }
    })
  }

  const patchSource = useMutation({
    mutationFn: ({ id, payload }: { id: number; payload: Partial<Source> }) =>
      api.updateSource(id, payload),
    onMutate: async ({ id, payload }) => {
      await queryClient.cancelQueries({ queryKey: ['sources'] })
      const previous = queryClient.getQueryData<{ items: Source[] }>(['sources'])
      queryClient.setQueryData<{ items: Source[] }>(['sources'], (current) => {
        if (!current) return current
        return {
          items: current.items.map((source) =>
            source.id === id ? { ...source, ...payload } : source,
          ),
        }
      })
      return { previous }
    },
    onSuccess: (result) => {
      replaceSource(result.item)
    },
    onError: (error: Error, _variables, context) => {
      if (context?.previous) queryClient.setQueryData(['sources'], context.previous)
      toast.error(error.message)
    },
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ['sources'] })
      queryClient.invalidateQueries({ queryKey: ['dashboard'] })
    },
  })

  const runSource = useMutation({
    mutationFn: (sourceId: number) => api.runTask(sourceId),
    onSuccess: async (result) => {
      toast.success(result.reused ? '该节目源已有任务在运行' : '采集任务已排队')
      await queryClient.invalidateQueries({ queryKey: ['tasks'] })
      navigate(`/tasks?task=${result.item.id}`)
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const deleteSource = useMutation({
    mutationFn: (sourceId: number) => api.deleteSource(sourceId),
    onSuccess: async () => {
      toast.success('第三方源已删除')
      setDeleteTarget(null)
      await queryClient.invalidateQueries({ queryKey: ['sources'] })
      await queryClient.invalidateQueries({ queryKey: ['dashboard'] })
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const all = sources.data?.items || []
  const official = useMemo(
    () => all.filter((source) => source.kind === 'official').sort((a, b) => a.id - b.id),
    [all],
  )
  const custom = all.filter((source) => source.kind === 'custom')

  const openCreate = () => {
    setEditing(null)
    setModalOpen(true)
  }
  const openEdit = (source: Source) => {
    setEditing(source)
    setModalOpen(true)
  }

  const isPatching = (id: number) => patchSource.isPending && patchSource.variables?.id === id

  return (
    <div>
      <PageHeader
        title="节目源"
        description="只内置经过验证的官方节目源。每个节目源独立开关、独立定时；第三方 XMLTV / DIYP 节目源由管理员自行添加，不预置社区源。"
        actions={
          <>
            <button type="button" className="btn-ghost" onClick={() => sources.refetch()}>
              <RefreshCw className={clsx('h-3.5 w-3.5', sources.isFetching && 'animate-spin')} />
              刷新
            </button>
            <button type="button" className="btn-signal" onClick={openCreate}>
              <Plus className="h-3.5 w-3.5" />
              添加第三方节目源
            </button>
          </>
        }
      />

      <Panel className="mb-5 flex flex-wrap items-center justify-between gap-3 p-4">
        <div>
          <h2 className="text-sm font-semibold text-white">广东电信 IPTV 节目单</h2>
          <p className="mt-1 text-xs text-white/60">控制 IPTV 采集的节目是否加入现有节目单。</p>
        </div>
        <div className="flex items-center gap-3">
          <Link to="/live/iptv" className="text-sm text-cyan-200 hover:underline">采集配置</Link>
          <Toggle title="加入 IPTV 节目单" checked={iptv.data?.options.include_epg ?? false}
            disabled={!iptv.data?.configured || switchIptv.isPending} onChange={(value) => switchIptv.mutate(value)} />
        </div>
      </Panel>

      <div className="mb-5 flex flex-wrap items-center gap-2 text-xs text-white/52">
        <Badge tone="violet">
          <ShieldCheck className="h-3 w-3" />
          {official.length} 个官方节目源
        </Badge>
        <Badge>
          <Globe2 className="h-3 w-3" />
          {custom.length} 个第三方节目源
        </Badge>
        <span className="ml-1">开关控制是否参与采集；定时开关控制是否自动调度。</span>
      </div>

      {sources.isLoading ? (
        <div className="space-y-3">
          {Array.from({ length: 8 }).map((_, index) => (
            <Skeleton key={index} className="h-[104px]" />
          ))}
        </div>
      ) : (
        <>
          <section>
            <SectionHeading
              icon={<ShieldCheck className="h-3.5 w-3.5" />}
              label="内置节目源"
              title="官方节目源"
              hint="内置采集适配器 · 随应用发布"
            />
            <Panel className="overflow-hidden">
              <div className="divide-y divide-white/[0.05]">
                {official.map((source, index) => (
                  <OfficialSourceRow
                    key={source.id}
                    index={index}
                    source={source}
                    patching={isPatching(source.id)}
                    running={runSource.isPending && runSource.variables === source.id}
                    onPatch={(payload) => patchSource.mutate({ id: source.id, payload })}
                    onRun={() => runSource.mutate(source.id)}
                  />
                ))}
              </div>
            </Panel>
          </section>

          <section className="mt-10">
            <SectionHeading
              icon={<Globe2 className="h-3.5 w-3.5" />}
              label="自定义节目源"
              title="第三方节目源"
              hint="由管理员添加 · 不预置社区数据"
              action={
                <button type="button" className="btn-ghost" onClick={openCreate}>
                  <Plus className="h-3.5 w-3.5" />
                  新增
                </button>
              }
            />
            {custom.length === 0 ? (
              <EmptyState
                icon={<Globe2 className="h-5 w-5" />}
                title="还没有第三方节目源"
                description="可以添加标准 XMLTV 地址，或添加带 URL 模板的 DIYP 接口。第三方节目源不会自动生成，也不会默认指向社区项目。"
                action={
                  <button type="button" className="btn-signal" onClick={openCreate}>
                    <Plus className="h-3.5 w-3.5" />
                    添加第一个第三方节目源
                  </button>
                }
              />
            ) : (
              <Panel className="overflow-hidden">
                <div className="divide-y divide-white/[0.05]">
                  {custom.map((source) => (
                    <CustomSourceRow
                      key={source.id}
                      source={source}
                      patching={isPatching(source.id)}
                      running={runSource.isPending && runSource.variables === source.id}
                      onPatch={(payload) => patchSource.mutate({ id: source.id, payload })}
                      onRun={() => runSource.mutate(source.id)}
                      onEdit={() => openEdit(source)}
                      onDelete={() => setDeleteTarget(source)}
                    />
                  ))}
                </div>
              </Panel>
            )}
            <p className="mt-4 text-xs leading-5 text-white/45">
              提示：社区/开源节目源只作为调研记录，不参与内置采集。若你自行添加，请确认对应数据的授权与使用条款。
            </p>
          </section>
        </>
      )}

      <SourceFormModal
        open={modalOpen}
        editing={editing}
        onClose={() => setModalOpen(false)}
        onSaved={async () => {
          setModalOpen(false)
          await Promise.all([
            queryClient.invalidateQueries({ queryKey: ['sources'] }),
            queryClient.invalidateQueries({ queryKey: ['dashboard'] }),
            queryClient.invalidateQueries({ queryKey: ['channels'] }),
            queryClient.invalidateQueries({ queryKey: ['programs'] }),
          ])
        }}
      />

      <Modal
        open={Boolean(deleteTarget)}
        onClose={() => setDeleteTarget(null)}
        title="删除第三方节目源"
        description="该节目源的频道映射与由它写入的节目记录也会被清理，操作不可撤销。"
      >
        <div className="rounded-2xl border border-signal-rose/20 bg-signal-rose/[0.05] p-4 text-sm text-white/83">
          <span className="font-medium text-white/90">{deleteTarget?.name}</span>
          <div className="mt-1 text-xs leading-5 text-white/58">
            官方节目源不能删除，只能关闭采集。若该节目源正在运行，请等待任务结束。
          </div>
        </div>
        <div className="mt-6 flex justify-end gap-2.5">
          <button type="button" className="btn-ghost" onClick={() => setDeleteTarget(null)}>
            取消
          </button>
          <button
            type="button"
            className="btn-danger"
            disabled={deleteSource.isPending}
            onClick={() => deleteTarget && deleteSource.mutate(deleteTarget.id)}
          >
            {deleteSource.isPending ? <Spinner /> : <Trash2 className="h-3.5 w-3.5" />}
            确认删除
          </button>
        </div>
      </Modal>
    </div>
  )
}

function SectionHeading({
  icon,
  label,
  title,
  hint,
  action,
}: {
  icon: ReactNode
  label: string
  title: string
  hint: string
  action?: ReactNode
}) {
  return (
    <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
      <div>
        <div className="flex items-center gap-2 text-xs font-medium tracking-[0.08em] text-white/45">
          {icon}
          {label}
        </div>
        <div className="mt-1.5 flex items-baseline gap-3">
          <h2 className="font-display text-[22px] font-semibold tracking-[-0.04em] text-white">{title}</h2>
          <span className="text-xs text-white/45">{hint}</span>
        </div>
      </div>
      {action}
    </div>
  )
}

function statusInfo(source: Source): { tone: 'mint' | 'rose' | 'amber' | 'muted'; label: string } {
  if (!source.enabled) return { tone: 'muted', label: '已停用' }
  if (source.last_status === 'success') return { tone: 'mint', label: '正常' }
  if (source.last_status === 'failed') return { tone: 'rose', label: '失败' }
  if (source.last_status === 'empty') return { tone: 'amber', label: '无节目' }
  return { tone: 'muted', label: '待采集' }
}

function SourceControls({
  source,
  patching,
  running,
  onPatch,
  onRun,
  onEdit,
  onDelete,
}: {
  source: Source
  patching: boolean
  running: boolean
  onPatch: (payload: Partial<Source>) => void
  onRun: () => void
  onEdit?: () => void
  onDelete?: () => void
}) {
  return (
    <div className="flex flex-wrap items-center gap-2.5 xl:justify-end">
      <div className="flex items-center gap-2 rounded-xl border border-white/[0.06] bg-white/[0.02] px-3 py-2">
        <span className="text-xs text-white/50">采集</span>
        <Toggle
          checked={source.enabled}
          onChange={(value) => onPatch({ enabled: value })}
          disabled={patching}
          title="启用采集"
        />
      </div>
      <div className="flex items-center gap-2 rounded-xl border border-white/[0.06] bg-white/[0.02] px-3 py-2">
        <span className="text-xs text-white/50">定时</span>
        <select
          value={source.interval_minutes}
          onChange={(event) => onPatch({ interval_minutes: Number(event.target.value) })}
          disabled={patching || !source.schedule_enabled}
          className="w-[108px] rounded-lg border border-white/[0.08] bg-black/25 px-2 py-1.5 text-xs text-white/78 outline-none transition hover:border-white/15 focus:border-signal-violet/50 disabled:opacity-40"
        >
          {Array.from(new Set([...INTERVALS, source.interval_minutes])).sort((a, b) => a - b).map((minutes) => (
            <option key={minutes} value={minutes} className="bg-ink-850">
              {intervalLabel(minutes)}
            </option>
          ))}
        </select>
        <Toggle
          checked={source.schedule_enabled}
          onChange={(value) => onPatch({ schedule_enabled: value })}
          disabled={patching}
          title="自动调度"
        />
      </div>
      <button
        type="button"
        className="btn-signal"
        disabled={!source.enabled || running || patching}
        onClick={onRun}
        title={!source.enabled ? '请先打开采集开关' : undefined}
      >
        {running ? <Spinner /> : <Play className="h-3.5 w-3.5" />}
        立即采集
      </button>
      {onEdit && (
        <button type="button" className="icon-btn" onClick={onEdit} title="编辑节目源">
          <Pencil className="h-3.5 w-3.5" />
        </button>
      )}
      {onDelete && (
        <button
          type="button"
          className="icon-btn hover:border-signal-rose/30 hover:text-rose-200"
          onClick={onDelete}
          title="删除节目源"
        >
          <Trash2 className="h-3.5 w-3.5" />
        </button>
      )}
    </div>
  )
}

function SourceMeta({ source }: { source: Source }) {
  return (
    <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs text-white/50">
      <span>
        频道 <span className="font-mono text-white/78">{source.channel_count}</span>
      </span>
      <span>
        节目 <span className="font-mono text-white/78">{new Intl.NumberFormat('zh-CN').format(source.program_count)}</span>
      </span>
      <span>
        优先级 <span className="font-mono text-white/78">{source.merge_priority}</span>
      </span>
      <span title={source.last_error || ''}>
        上次 {source.last_run_at ? relativeTime(source.last_run_at) : '尚未采集'}
      </span>
      <span>
        {source.schedule_enabled && source.next_run_at
          ? `下次 ${dateTime(source.next_run_at)}`
          : '未开启定时'}
      </span>
    </div>
  )
}

function OfficialSourceRow({
  source,
  index,
  patching,
  running,
  onPatch,
  onRun,
}: {
  source: Source
  index: number
  patching: boolean
  running: boolean
  onPatch: (payload: Partial<Source>) => void
  onRun: () => void
}) {
  const status = statusInfo(source)
  return (
    <div
      className={clsx(
        'grid gap-4 px-5 py-4 transition hover:bg-white/[0.02] xl:grid-cols-[minmax(0,1fr)_auto] xl:items-center',
        !source.enabled && 'opacity-70',
      )}
    >
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2.5">
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-white/[0.07] bg-white/[0.02] font-mono text-xs text-white/45">
            {String(index + 1).padStart(2, '0')}
          </span>
          <h3 className="font-display text-[15px] font-semibold tracking-[-0.02em] text-white/90">
            {source.name}
          </h3>
          <Badge tone="violet">官方</Badge>
          <span className="flex items-center gap-1.5 text-xs text-white/55">
            <StatusDot tone={status.tone} />
            {status.label}
          </span>
        </div>
        <p className="mt-2 max-w-4xl text-[13px] leading-5 text-white/60 line-clamp-1">{source.description}</p>
        <SourceMeta source={source} />
      </div>
      <SourceControls
        source={source}
        patching={patching}
        running={running}
        onPatch={onPatch}
        onRun={onRun}
      />
    </div>
  )
}

function CustomSourceRow({
  source,
  patching,
  running,
  onPatch,
  onRun,
  onEdit,
  onDelete,
}: {
  source: Source
  patching: boolean
  running: boolean
  onPatch: (payload: Partial<Source>) => void
  onRun: () => void
  onEdit: () => void
  onDelete: () => void
}) {
  const status = statusInfo(source)
  const config = source.config || {}
  const url = String(config.url_template || config.url || '')
  const channels = Array.isArray(config.channels) ? config.channels : []
  return (
    <div
      className={clsx(
        'grid gap-4 px-5 py-4 transition hover:bg-white/[0.02] xl:grid-cols-[minmax(0,1fr)_auto] xl:items-center',
        !source.enabled && 'opacity-70',
      )}
    >
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2.5">
          <h3 className="truncate font-display text-[15px] font-semibold tracking-[-0.02em] text-white/90">
            {source.name}
          </h3>
          <Badge tone={source.provider === 'xmltv' ? 'cyan' : 'amber'}>
            {source.provider === 'xmltv' ? 'XMLTV' : 'DIYP'}
          </Badge>
          <span className="flex items-center gap-1.5 text-xs text-white/55">
            <StatusDot tone={status.tone} />
            {status.label}
          </span>
          <span className="text-xs text-white/45">第三方</span>
        </div>
        <div className="mt-2 flex max-w-3xl items-center gap-2 rounded-lg border border-white/[0.06] bg-black/20 px-3 py-2">
          <Globe2 className="h-3.5 w-3.5 shrink-0 text-white/45" />
          <div className="min-w-0 flex-1 truncate font-mono text-xs text-white/65" title={url}>
            {url || '未配置地址'}
          </div>
          <button
            type="button"
            className="text-white/45 transition hover:text-white/86"
            onClick={async () => {
              await copyText(url)
              toast.success('地址已复制')
            }}
            title="复制地址"
          >
            <Copy className="h-3.5 w-3.5" />
          </button>
        </div>
        {source.provider === 'diyp' && (
          <div className="mt-2 truncate text-xs text-white/45" title={channels.join('、')}>
            {channels.length} 个编排频道：{channels.slice(0, 3).join(' · ')}
            {channels.length > 3 ? ' …' : ''}
          </div>
        )}
        <SourceMeta source={source} />
      </div>
      <SourceControls
        source={source}
        patching={patching}
        running={running}
        onPatch={onPatch}
        onRun={onRun}
        onEdit={onEdit}
        onDelete={onDelete}
      />
    </div>
  )
}
function SourceFormModal({
  open,
  editing,
  onClose,
  onSaved,
}: {
  open: boolean
  editing: Source | null
  onClose: () => void
  onSaved: () => Promise<void>
}) {
  const [form, setForm] = useState<SourceForm>(emptyForm())

  // Re-seed form whenever the modal opens for a new source/editing target.
  useEffect(() => {
    if (open) setForm(editing ? formFromSource(editing) : emptyForm())
  }, [open, editing])

  const create = useMutation({
    mutationFn: async () => {
      const channels = form.channelsText
        .split(/\n|,/)
        .map((value) => value.trim())
        .filter(Boolean)
      return api.createSource({
        name: form.name.trim(),
        source_type: form.source_type,
        url: form.url.trim(),
        channels,
        merge_priority: form.merge_priority,
        enabled: form.enabled,
        schedule_enabled: form.schedule_enabled,
        interval_minutes: form.interval_minutes,
      })
    },
    onSuccess: async () => {
      toast.success('第三方节目源已添加')
      await onSaved()
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const update = useMutation({
    mutationFn: async () => {
      if (!editing) throw new Error('没有编辑目标')
      const channels = form.channelsText
        .split(/\n|,/)
        .map((value) => value.trim())
        .filter(Boolean)
      const config =
        form.source_type === 'xmltv'
          ? { url: form.url.trim() }
          : { url_template: form.url.trim(), channels }
      return api.updateSource(editing.id, {
        name: form.name.trim(),
        config,
        merge_priority: form.merge_priority,
        enabled: form.enabled,
        schedule_enabled: form.schedule_enabled,
        interval_minutes: form.interval_minutes,
      })
    },
    onSuccess: async () => {
      toast.success('第三方节目源已更新')
      await onSaved()
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const pending = create.isPending || update.isPending

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!form.name.trim()) return toast.error('请输入节目源名称')
    if (!/^https?:\/\//i.test(form.url.trim())) return toast.error('请输入有效的 HTTP/HTTPS 地址')
    if (form.source_type === 'diyp') {
      if (!form.url.includes('{ch}') || !form.url.includes('{date}')) {
        return toast.error('DIYP 地址模板需要同时包含 {ch} 和 {date}')
      }
      if (!form.channelsText.trim()) return toast.error('DIYP 节目源至少需要一个频道名')
    }
    if (editing) update.mutate()
    else create.mutate()
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={editing ? '编辑第三方节目源' : '添加第三方节目源'}
      description="第三方节目源只会按你的配置采集，不会内置或自动发现任何社区节目源。"
      width="max-w-2xl"
    >
      <form onSubmit={submit} className="space-y-5">
        <div className="grid gap-4 sm:grid-cols-2">
          <div>
            <label className="field-label">节目源名称</label>
            <input
              className="field"
              value={form.name}
              onChange={(event) => setForm({ ...form, name: event.target.value })}
              placeholder="例如：我的 XMLTV 节目源"
              autoFocus
            />
          </div>
          <div>
            <label className="field-label">节目源类型</label>
            <div className="flex h-[42px] items-center rounded-xl border border-white/[0.09] bg-black/25 px-3.5 text-sm text-white/80">
              {editing ? (
                <>
                  <Badge tone={form.source_type === 'xmltv' ? 'cyan' : 'amber'}>
                    {form.source_type === 'xmltv' ? 'XMLTV' : 'DIYP'}
                  </Badge>
                  <span className="ml-2 text-xs text-white/52">类型不可修改</span>
                </>
              ) : (
                <div className="flex w-full gap-1">
                  {(['xmltv', 'diyp'] as const).map((type) => (
                    <button
                      key={type}
                      type="button"
                      onClick={() => setForm({ ...form, source_type: type })}
                      className={clsx(
                        'flex-1 rounded-lg px-2 py-1.5 text-xs font-medium transition',
                        form.source_type === type
                          ? 'bg-white/10 text-white'
                          : 'text-white/52 hover:text-white/80',
                      )}
                    >
                      {type === 'xmltv' ? 'XMLTV' : 'DIYP / TVBox JSON'}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>

        <div>
          <label className="field-label">
            {form.source_type === 'xmltv' ? 'XMLTV 地址' : 'DIYP URL 模板'}
          </label>
          <input
            className="field font-mono text-[13px]"
            value={form.url}
            onChange={(event) => setForm({ ...form, url: event.target.value })}
            placeholder={
              form.source_type === 'xmltv'
                ? 'https://example.com/guide.xml'
                : 'https://example.com/api/diyp?ch={ch}&date={date}'
            }
          />
          {form.source_type === 'xmltv' ? (
            <p className="mt-1.5 text-xs leading-4 text-white/45">
              支持标准 XMLTV（.xml、.xml.gz）。频道名称会按智能规则与现有频道合并；无法匹配时使用独立 XMLTV ID。
            </p>
          ) : (
            <p className="mt-1.5 text-xs leading-4 text-white/45">
              模板会按每个频道与未来日期展开，支持字面量 <span className="mono">{'{ch}'}</span> 与{' '}
              <span className="mono">{'{date}'}</span>。返回 JSON 需包含 epg_data 数组。
            </p>
          )}
        </div>

        {form.source_type === 'diyp' && (
          <div>
            <label className="field-label">频道列表（每行一个频道名）</label>
            <textarea
              className="field min-h-[96px] resize-y font-mono text-[13px]"
              value={form.channelsText}
              onChange={(event) => setForm({ ...form, channelsText: event.target.value })}
              placeholder={'CCTV1\nCCTV2\n浙江卫视'}
            />
            <p className="mt-1.5 text-xs leading-4 text-white/45">
              频道名需要与你的电视客户端、M3U 或 TVBox 配置中的名称一致。
            </p>
          </div>
        )}

        <div className="grid gap-4 sm:grid-cols-3">
          <div>
            <label className="field-label">合并优先级</label>
            <input
              className="field"
              type="number"
              min={1}
              max={1000}
              value={form.merge_priority}
              onChange={(event) => setForm({ ...form, merge_priority: Number(event.target.value) })}
            />
            <p className="mt-1.5 text-xs text-white/45">数字越小越优先</p>
          </div>
          <div>
            <label className="field-label">采集间隔</label>
            <select
              className="field"
              value={form.interval_minutes}
              onChange={(event) => setForm({ ...form, interval_minutes: Number(event.target.value) })}
            >
              {Array.from(new Set([...INTERVALS, form.interval_minutes])).sort((a, b) => a - b).map((minutes) => (
                <option key={minutes} value={minutes} className="bg-ink-850">
                  {intervalLabel(minutes)}
                </option>
              ))}
            </select>
          </div>
          <div className="space-y-3">
            <FormToggle
              label="启用采集"
              checked={form.enabled}
              onChange={(value) => setForm({ ...form, enabled: value })}
            />
            <FormToggle
              label="自动调度"
              checked={form.schedule_enabled}
              onChange={(value) => setForm({ ...form, schedule_enabled: value })}
            />
          </div>
        </div>

        <div className="rounded-2xl border border-white/[0.06] bg-white/[0.025] p-4 text-xs leading-5 text-white/52">
          <span className="font-semibold text-white/75">数据边界</span>
          <br />
          第三方节目源只负责把数据写入频道库；最终分发的 XMLTV / DIYP / TVBox 内容会与官方节目源一起按优先级去重。
          本应用不会下载或预置任何社区节目源。
        </div>

        <div className="flex justify-end gap-2.5">
          <button type="button" className="btn-ghost" onClick={onClose}>
            取消
          </button>
          <button type="submit" className="btn-primary min-w-[128px]" disabled={pending}>
            {pending ? <Spinner /> : editing ? <Pencil className="h-3.5 w-3.5" /> : <Plus className="h-3.5 w-3.5" />}
            {editing ? '保存修改' : '添加节目源'}
          </button>
        </div>
      </form>
    </Modal>
  )
}

function FormToggle({
  label,
  checked,
  onChange,
}: {
  label: string
  checked: boolean
  onChange: (next: boolean) => void
}) {
  return (
    <div className="flex items-center justify-between gap-3">
      <span className="text-xs text-white/72">{label}</span>
      <Toggle checked={checked} onChange={onChange} />
    </div>
  )
}
