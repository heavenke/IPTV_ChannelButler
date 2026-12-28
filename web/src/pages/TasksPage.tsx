import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  CheckCircle2,
  Clock3,
  Database,
  Eraser,
  ListChecks,
  Play,
  RefreshCw,
  RotateCcw,
  Terminal,
  Timer,
} from 'lucide-react'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useSearchParams } from 'react-router-dom'
import { toast } from 'sonner'
import { clsx } from 'clsx'
import { EmptyState, PageHeader, Panel, Skeleton, Spinner, StatusDot } from '../components/ui'
import { api } from '../lib/api'
import { taskPages } from '../lib/navigation'
import { clockTime, dateTime, relativeTime, statusLabel, statusTone, taskTypeLabel, triggerLabel } from '../lib/format'
import type { Task, TaskLog, TaskStatus } from '../lib/types'

type Filter = 'all' | 'active' | 'success' | 'failed'

const FILTERS: Array<{ value: Filter; label: string }> = [
  { value: 'all', label: '全部' },
  { value: 'active', label: '运行中' },
  { value: 'success', label: '已完成' },
  { value: 'failed', label: '失败' },
]

export function TasksPage() {
  const queryClient = useQueryClient()
  const [searchParams, setSearchParams] = useSearchParams()
  const [filter, setFilter] = useState<Filter>('all')

  const tasks = useQuery({
    queryKey: ['tasks'],
    queryFn: () => api.tasks({ limit: 100 }),
    refetchInterval: 3000,
  })

  const taskIdParam = Number(searchParams.get('task'))
  const items = tasks.data?.items || []
  const selectedId = Number.isFinite(taskIdParam) && taskIdParam > 0
    ? taskIdParam
    : items[0]?.id ?? null

  useEffect(() => {
    if (!searchParams.get('task') && items[0]) {
      setSearchParams({ task: String(items[0].id) }, { replace: true })
    }
  }, [items, searchParams, setSearchParams])

  const taskDetail = useQuery({
    queryKey: ['task', selectedId],
    queryFn: () => api.task(selectedId as number),
    enabled: Boolean(selectedId),
    refetchInterval: (query) => {
      const status = query.state.data?.item.status
      return status === 'queued' || status === 'running' ? 1500 : 5000
    },
  })

  const runAll = useMutation({
    mutationFn: () => api.runTask(null),
    onSuccess: async (result) => {
      await queryClient.invalidateQueries({ queryKey: ['tasks'] })
      setSearchParams({ task: String(result.item.id) })
      toast.success(result.reused ? '已有批量任务在运行' : '批量采集已排队')
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const cleanup = useMutation({
    mutationFn: api.cleanup,
    onSuccess: async (result) => {
      await queryClient.invalidateQueries({ queryKey: ['tasks'] })
      setSearchParams({ task: String(result.item.id) })
      toast.success(result.reused ? '已有清理任务在运行' : '清理任务已排队')
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const rerun = useMutation({
    mutationFn: async (task: Task) => {
      if (task.type === 'iptv_collect') return api.runIptv()
      if (task.type === 'collect' && task.source_id) return api.runTask(task.source_id)
      if (task.type === 'cleanup') return api.cleanup()
      if (task.type === 'live_check') return api.checkAllLive()
      return api.runTask(null)
    },
    onSuccess: async (result) => {
      await queryClient.invalidateQueries({ queryKey: ['tasks'] })
      setSearchParams({ task: String(result.item.id) })
      toast.success(result.reused ? '已有任务在运行' : '任务已重新排队')
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const filtered = useMemo(() => {
    if (filter === 'all') return items
    if (filter === 'active') return items.filter((task) => task.status === 'queued' || task.status === 'running')
    return items.filter((task) => task.status === filter)
  }, [items, filter])

  const selected = taskDetail.data?.item || items.find((task) => task.id === selectedId) || null

  return (
    <div>
      <PageHeader
        title="任务管理" tabs={taskPages} tabsLabel="任务管理分页"
        actions={
          <>
            <button
              type="button"
              className="btn-ghost"
              disabled={cleanup.isPending}
              onClick={() => cleanup.mutate()}
            >
              {cleanup.isPending ? <Spinner /> : <Eraser className="h-3.5 w-3.5" />}
              清理过期节目
            </button>
            <button
              type="button"
              className="btn-signal"
              disabled={runAll.isPending}
              onClick={() => runAll.mutate()}
            >
              {runAll.isPending ? <Spinner /> : <Play className="h-3.5 w-3.5" />}
              全部采集
            </button>
          </>
        }
      />

      <div className="grid gap-5 xl:h-[calc(100vh-190px)] xl:min-h-[620px] xl:grid-cols-[370px_1fr]">
        <Panel className="flex max-h-[calc(100vh-190px)] min-h-[560px] flex-col overflow-hidden xl:h-full xl:max-h-none xl:min-h-0">
          <div className="border-b border-white/[0.06] p-4">
            <div className="mb-4 flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <ListChecks className="h-3.5 w-3.5 text-white/52" />
                <span className="text-xs font-semibold tracking-[0.08em] text-white/75">
                  任务历史
                </span>
              </div>
              <button
                type="button"
                className="icon-btn h-8 w-8"
                onClick={() => tasks.refetch()}
                title="刷新任务"
              >
                <RefreshCw className={clsx('h-3.5 w-3.5', tasks.isFetching && 'animate-spin')} />
              </button>
            </div>
            <div className="flex gap-1 rounded-xl border border-white/[0.06] bg-black/20 p-1">
              {FILTERS.map((item) => (
                <button
                  key={item.value}
                  type="button"
                  onClick={() => setFilter(item.value)}
                  className={clsx(
                    'flex-1 rounded-lg px-2 py-1.5 text-xs font-medium transition',
                    filter === item.value ? 'bg-white/[0.09] text-white' : 'text-white/52 hover:text-white/80',
                  )}
                >
                  {item.label}
                </button>
              ))}
            </div>
          </div>
          <div className="flex-1 overflow-y-auto p-2">
            {tasks.isLoading && (
              <div className="space-y-2 p-1">
                {Array.from({ length: 6 }).map((_, index) => (
                  <Skeleton key={index} className="h-[68px]" />
                ))}
              </div>
            )}
            {!tasks.isLoading && filtered.length === 0 && (
              <div className="flex h-full items-center justify-center p-9">
                <EmptyState
                  icon={<ListChecks className="h-5 w-5" />}
                  title="没有符合条件的任务"
                  description="运行一次采集或切换筛选条件，任务记录会出现在这里。"
                />
              </div>
            )}
            {filtered.map((task) => (
              <TaskListItem
                key={task.id}
                task={task}
                active={task.id === selectedId}
                onClick={() => setSearchParams({ task: String(task.id) })}
              />
            ))}
          </div>
        </Panel>

        <div className="flex min-h-0 min-w-0 flex-col gap-5 xl:h-full">
          {!selected ? (
            <Panel className="flex min-h-[560px] flex-1 items-center justify-center p-8 xl:min-h-0">
              <EmptyState
                icon={<Terminal className="h-5 w-5" />}
                title="选择一个任务查看日志"
                description="任务日志会在右侧实时滚动；采集阶段、聚合阶段、去重阶段与入库结果都会以结构化日志呈现。"
              />
            </Panel>
          ) : (
            <>
              <div className="shrink-0">
                <TaskSummary
                  task={selected}
                  rerunning={rerun.isPending}
                  onRerun={() => rerun.mutate(selected)}
                />
              </div>
              <LogConsole
                task={selected}
                onFinished={async () => {
                  await queryClient.invalidateQueries({ queryKey: ['tasks'] })
                  await queryClient.invalidateQueries({ queryKey: ['task', selected.id] })
                  await queryClient.invalidateQueries({ queryKey: ['dashboard'] })
                }}
              />
            </>
          )}
        </div>
      </div>
    </div>
  )
}

function TaskListItem({ task, active, onClick }: { task: Task; active: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={clsx(
        'group mb-1 flex w-full items-start gap-3 rounded-xl border px-3 py-3 text-left transition',
        active
          ? 'border-signal-violet/25 bg-gradient-to-r from-signal-violet/[0.13] to-transparent'
          : 'border-transparent hover:border-white/[0.06] hover:bg-white/[0.025]',
      )}
    >
      <div
        className={clsx(
          'mt-1 h-1.5 w-1.5 shrink-0 rounded-full',
          task.status === 'success'
            ? 'bg-signal-mint'
            : task.status === 'failed'
              ? 'bg-signal-rose'
              : task.status === 'running'
                ? 'animate-pulse bg-signal-cyan'
                : task.status === 'queued'
                  ? 'bg-signal-amber'
                  : 'bg-white/25',
        )}
      />
      <div className="min-w-0 flex-1">
        <div className="flex items-center justify-between gap-2">
          <div className="truncate text-xs font-medium text-white/90">{task.source_name || '系统任务'}</div>
          <span className="mono shrink-0 text-xs text-white/36">#{task.id}</span>
        </div>
        <div className="mt-1.5 flex items-center gap-1.5 text-xs text-white/52">
          <span>{taskTypeLabel(task.type)}</span>
          <span>·</span>
          <span>{triggerLabel(task.trigger)}</span>
          <span>·</span>
          <span>{relativeTime(task.created_at)}</span>
        </div>
        <div className="mt-2 flex items-center gap-1.5 text-xs text-white/45">
          <span
            className={clsx(
              'inline-flex rounded-full border px-1.5 py-0.5 text-xs font-medium leading-none',
              statusTone(task.status),
            )}
          >
            {statusLabel[task.status as TaskStatus] || task.status}
          </span>
          {task.stats?.inserted !== undefined && (
            <span>+{task.stats.inserted.toLocaleString('zh-CN')} 入库</span>
          )}
          {task.stats?.deleted !== undefined && (
            <span>−{task.stats.deleted.toLocaleString('zh-CN')} 清理</span>
          )}
          {task.type === 'live_check' && task.stats?.sources !== undefined && (
            <span>
              存活 {(task.stats.alive ?? 0).toLocaleString('zh-CN')} /{' '}
              {task.stats.sources.toLocaleString('zh-CN')}
            </span>
          )}
        </div>
      </div>
    </button>
  )
}

function TaskSummary({
  task,
  rerunning,
  onRerun,
}: {
  task: Task
  rerunning: boolean
  onRerun: () => void
}) {
  const duration = task.started_at
    ? Math.max(0, (new Date(task.finished_at || new Date()).getTime() - new Date(task.started_at).getTime()) / 1000)
    : null
  return (
    <Panel className="p-5 sm:p-6">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex items-start gap-3">
          <div
            className={clsx(
              'flex h-10 w-10 items-center justify-center rounded-2xl border',
              task.status === 'success'
                ? 'border-signal-mint/20 bg-signal-mint/10 text-emerald-200'
                : task.status === 'failed'
                  ? 'border-signal-rose/20 bg-signal-rose/10 text-rose-200'
                  : task.status === 'running'
                    ? 'border-signal-cyan/20 bg-signal-cyan/10 text-cyan-200'
                    : 'border-white/10 bg-white/[0.03] text-white/65',
            )}
          >
            {task.status === 'success' ? (
              <CheckCircle2 className="h-4 w-4" />
            ) : task.status === 'failed' ? (
              <AlertTriangle className="h-4 w-4" />
            ) : (
              <Clock3 className="h-4 w-4" />
            )}
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="font-display text-xl font-semibold tracking-[-0.04em] text-white">
                {task.source_name || '系统任务'}
              </h2>
              <span className={clsx('badge', statusTone(task.status))}>
                {statusLabel[task.status as TaskStatus] || task.status}
              </span>
            </div>
            <div className="mt-1.5 flex flex-wrap items-center gap-2 text-xs text-white/52">
              <span className="mono">任务 #{task.id}</span>
              <span>·</span>
              <span>{taskTypeLabel(task.type)}</span>
              <span>·</span>
              <span>{triggerLabel(task.trigger)}</span>
              <span>·</span>
              <span>{dateTime(task.created_at)}</span>
            </div>
          </div>
        </div>
        <button type="button" className="btn-ghost" disabled={rerunning} onClick={onRerun}>
          {rerunning ? <Spinner /> : <RotateCcw className="h-3.5 w-3.5" />}
          重新执行
        </button>
      </div>

      {task.error && (
        <div className="mt-4 max-h-32 overflow-y-auto rounded-xl border border-signal-rose/20 bg-signal-rose/[0.06] px-4 py-3 text-xs leading-5 text-rose-100/70">
          {task.error}
        </div>
      )}

      {task.type === 'live_check' ? (
        <div className="mt-5 grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
          <SummaryStat
            icon={<Timer className="h-3.5 w-3.5" />}
            label="耗时"
            value={duration === null ? '—' : duration < 1 ? '< 1s' : `${Math.round(duration)}s`}
          />
          <SummaryStat
            icon={<RefreshCw className="h-3.5 w-3.5" />}
            label="检测线路"
            value={(task.stats?.sources ?? 0).toLocaleString('zh-CN')}
          />
          <SummaryStat
            icon={<CheckCircle2 className="h-3.5 w-3.5" />}
            label="存活 / 失效"
            value={`${(task.stats?.alive ?? 0).toLocaleString('zh-CN')} / ${(task.stats?.dead ?? 0).toLocaleString('zh-CN')}`}
          />
          <SummaryStat
            icon={<AlertTriangle className="h-3.5 w-3.5" />}
            label="自动禁用频道 / 分组"
            value={`${(task.stats?.channels_auto_disabled ?? 0).toLocaleString('zh-CN')} / ${(task.stats?.groups_auto_disabled ?? 0).toLocaleString('zh-CN')}`}
            warning={Boolean(task.stats?.channels_auto_disabled || task.stats?.groups_auto_disabled)}
          />
        </div>
      ) : (
        <div className="mt-5 grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
          <SummaryStat
            icon={<Timer className="h-3.5 w-3.5" />}
            label="耗时"
            value={duration === null ? '—' : duration < 1 ? '< 1s' : `${Math.round(duration)}s`}
          />
          <SummaryStat
            icon={<Database className="h-3.5 w-3.5" />}
            label={task.type === 'cleanup' ? '已清理' : '新增 / 更新'}
            value={
              task.type === 'cleanup'
                ? (task.stats?.deleted ?? 0).toLocaleString('zh-CN')
                : `${(task.stats?.inserted ?? 0).toLocaleString('zh-CN')} / ${(task.stats?.updated ?? 0).toLocaleString('zh-CN')}`
            }
          />
          <SummaryStat
            icon={<RefreshCw className="h-3.5 w-3.5" />}
            label="去重 / 过滤"
            value={`${(task.stats?.duplicates ?? 0).toLocaleString('zh-CN')} / ${(task.stats?.filtered ?? 0).toLocaleString('zh-CN')}`}
          />
          <SummaryStat
            icon={<AlertTriangle className="h-3.5 w-3.5" />}
            label="请求异常"
            value={(task.stats?.errors ?? 0).toLocaleString('zh-CN')}
            warning={Boolean(task.stats?.errors)}
          />
        </div>
      )}
    </Panel>
  )
}

function SummaryStat({
  icon,
  label,
  value,
  warning,
}: {
  icon: ReactNode
  label: string
  value: string
  warning?: boolean
}) {
  return (
    <div className={clsx('rounded-xl border px-3.5 py-3', warning ? 'border-signal-amber/20 bg-signal-amber/[0.04]' : 'border-white/[0.06] bg-white/[0.02]')}>
      <div className="flex items-center gap-1.5 text-xs font-medium tracking-[0.06em] text-white/45">
        <span className="text-white/36">{icon}</span>
        {label}
      </div>
      <div className="mt-1.5 font-mono text-[15px] tracking-tight text-white/90">{value}</div>
    </div>
  )
}

function LogConsole({ task, onFinished }: { task: Task; onFinished: () => Promise<void> }) {
  const [logs, setLogs] = useState<TaskLog[]>([])
  const [connection, setConnection] = useState<'connecting' | 'live' | 'ended' | 'fallback'>('connecting')
  const scrollRef = useRef<HTMLDivElement>(null)
  const stickRef = useRef(true)
  const onFinishedRef = useRef(onFinished)

  useEffect(() => {
    onFinishedRef.current = onFinished
  }, [onFinished])

  useEffect(() => {
    setLogs([])
    stickRef.current = true
    setConnection('connecting')
    const source = new EventSource(`/api/tasks/${task.id}/stream`)
    let closed = false
    source.onopen = () => setConnection('live')
    source.addEventListener('log', (event) => {
      try {
        const log = JSON.parse((event as MessageEvent).data) as TaskLog
        setLogs((current) => {
          if (current.some((item) => item.id === log.id)) return current
          return [...current, log]
        })
      } catch {
        // Ignore malformed event payloads.
      }
    })
    source.addEventListener('end', () => {
      setConnection('ended')
      source.close()
      void onFinishedRef.current()
    })
    source.onerror = async () => {
      if (closed) return
      source.close()
      setConnection('fallback')
      try {
        const fallback = await api.taskLogs(task.id)
        setLogs(fallback.items)
      } catch {
        // keep already received logs
      }
    }
    return () => {
      closed = true
      source.close()
    }
    // The stream naturally ends when a task reaches a terminal state.  A status
    // change is a signal to reconnect once and fetch the final persisted rows.
  }, [task.id])

  useEffect(() => {
    const element = scrollRef.current
    if (!element || !stickRef.current) return
    element.scrollTop = element.scrollHeight
  }, [logs])

  return (
    <Panel className="flex min-h-0 flex-1 flex-col overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.06] px-5 py-4">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl border border-white/[0.07] bg-black/25 text-white/65">
            <Terminal className="h-4 w-4" />
          </div>
          <div>
            <div className="text-xs font-medium text-white/86">实时日志</div>
            <div className="mt-0.5 text-xs text-white/45">任务 #{task.id}</div>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <span className="text-xs text-white/45">{logs.length} 条</span>
          <span
            className={clsx(
              'badge',
              connection === 'live'
                ? 'border-signal-cyan/25 bg-signal-cyan/10 text-cyan-200'
                : connection === 'fallback'
                  ? 'border-signal-amber/25 bg-signal-amber/10 text-amber-200'
                  : 'border-white/10 bg-white/[0.03] text-white/58',
            )}
          >
            <StatusDot
              tone={connection === 'live' ? 'cyan' : connection === 'fallback' ? 'amber' : 'muted'}
              pulse={connection === 'live'}
            />
            {connection === 'live'
              ? '实时'
              : connection === 'fallback'
                ? '轮询'
                : connection === 'ended'
                  ? '已结束'
                  : '连接中'}
          </span>
        </div>
      </div>
      <div
        ref={scrollRef}
        onScroll={(event) => {
          const element = event.currentTarget
          stickRef.current = element.scrollHeight - element.scrollTop - element.clientHeight < 90
        }}
        className="log-scroll relative h-[560px] min-h-[260px] overflow-y-auto bg-[#07090d] px-4 py-3 sm:px-5 xl:h-auto xl:flex-1"
      >
        {logs.length === 0 && (
          <div className="flex h-full flex-col items-center justify-center gap-3 text-center">
            <div className="flex h-10 w-10 items-center justify-center rounded-full border border-white/[0.06] bg-white/[0.02] text-white/45">
              {task.status === 'queued' ? <Clock3 className="h-4 w-4" /> : <Terminal className="h-4 w-4" />}
            </div>
            <div className="text-xs text-white/58">
              {task.status === 'queued' ? '任务已排队，等待开始执行…' : '等待日志…'}
            </div>
          </div>
        )}
        {logs.map((log) => (
          <LogRow key={log.id} log={log} />
        ))}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-white/[0.06] px-5 py-3 text-xs text-white/45">
        <span className="flex items-center gap-2">
          <span className="h-1.5 w-1.5 rounded-full bg-signal-mint" />
          采集 → 聚合 → 去重 → 写入
        </span>
        <span>日志保存到数据库 · 支持断线重连</span>
      </div>
    </Panel>
  )
}

const STAGE_LABELS: Record<string, string> = {
  task: '任务',
  system: '系统',
  fetch: '采集',
  aggregate: '聚合',
  dedup: '去重',
  write: '写入',
  cleanup: '清理',
}

function LogRow({ log }: { log: TaskLog }) {
  return (
    <div className="group flex items-start gap-3 border-b border-white/[0.035] py-2.5 last:border-0">
      <span className="mono w-[62px] shrink-0 pt-0.5 text-xs text-white/36">
        {clockTime(log.ts).replace(' ', '')}
      </span>
      <span
        className={clsx(
          'shrink-0 rounded-md border px-1.5 py-0.5 text-xs font-medium leading-none',
          log.stage === 'write' || log.stage === 'cleanup'
            ? 'border-signal-mint/20 bg-signal-mint/[0.06] text-emerald-200/70'
            : log.stage === 'dedup'
              ? 'border-signal-amber/20 bg-signal-amber/[0.06] text-amber-200/70'
              : log.stage === 'aggregate'
                ? 'border-signal-cyan/20 bg-signal-cyan/[0.06] text-cyan-200/70'
                : 'border-white/[0.07] bg-white/[0.025] text-white/58',
        )}
      >
        {STAGE_LABELS[log.stage] || log.stage}
      </span>
      <span
        className={clsx(
          'mt-1 h-1.5 w-1.5 shrink-0 rounded-full',
          log.level === 'error'
            ? 'bg-signal-rose'
            : log.level === 'warn'
              ? 'bg-signal-amber'
              : log.level === 'success'
                ? 'bg-signal-mint'
                : 'bg-white/20',
        )}
      />
      <span
        className={clsx(
          'min-w-0 flex-1 whitespace-pre-wrap break-words font-mono text-xs leading-5',
          log.level === 'error'
            ? 'text-rose-100/80'
            : log.level === 'warn'
              ? 'text-amber-100/70'
              : log.level === 'success'
                ? 'text-emerald-100/70'
                : 'text-white/78',
        )}
      >
        {log.message}
      </span>
    </div>
  )
}
