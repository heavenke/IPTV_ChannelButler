import { useQuery } from '@tanstack/react-query'
import { ArrowUpRight, CalendarDays, ChevronRight, Eraser, Images, ListChecks, MonitorPlay, RefreshCw } from 'lucide-react'
import { clsx } from 'clsx'
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import aurixWordmark from '../assets/aurix-wordmark-transparent.png'
import { Badge, PageHeader, Panel, Skeleton } from '../components/ui'
import { api } from '../lib/api'
import { distributionRoutes } from '../lib/distributionRoutes'
import { dateTime, statusLabel, statusTone, taskTypeLabel, triggerLabel } from '../lib/format'
import type { Task } from '../lib/types'

const numberFormat = new Intl.NumberFormat('zh-CN')
const compactNumberFormat = new Intl.NumberFormat('zh-CN', { notation: 'compact', maximumFractionDigits: 1 })
const taskRow = 'grid min-h-14 grid-cols-[minmax(0,1fr)_auto] items-center gap-2 px-1 py-2'
const taskStatus = 'grid justify-items-end gap-1 text-right sm:grid-cols-[3.5rem_8rem] sm:items-center sm:gap-2'
const taskTime = 'whitespace-nowrap text-xs leading-4 tabular-nums text-white/60'

export function OverviewPage() {
  const dashboard = useQuery({
    queryKey: ['dashboard'],
    queryFn: api.dashboard,
    refetchInterval: 15_000,
  })
  const logoSummary = useQuery({
    queryKey: ['logos', 'overview'],
    queryFn: () => api.logos({ limit: 1 }),
    refetchInterval: 30_000,
  })
  const data = dashboard.data
  const counts = data?.counts
  const recentTasks = data
    ? [
        ...(data.active_task ? [data.active_task] : []),
        ...data.latest_tasks.filter((task) => task.id !== data.active_task?.id),
      ].slice(0, 5)
    : []

  return (
    <div>
      <PageHeader title="控制台总览" />

      {!data && dashboard.isError && (
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-signal-amber/25 bg-signal-amber/[0.06] px-4 py-2.5 text-sm text-amber-100" role="alert">
          <span>运行数据加载失败</span>
          <button type="button" className="btn-ghost" onClick={() => dashboard.refetch()}>
            <RefreshCw size={14} />
            重试
          </button>
        </div>
      )}

      <section aria-label="总览卡片" className="grid auto-rows-[270px] gap-3.5 sm:grid-cols-2 lg:grid-cols-3">
        <ModuleCard
          title="IPTV 直播"
          icon={<MonitorPlay size={18} />}
          accent="border-signal-violet/25 bg-signal-violet/10 text-violet-200"
          stats={[
            { label: '直播频道', value: counts?.live_channels },
            { label: '直播线路', value: counts?.live_sources },
            { label: '可用线路', value: counts?.live_sources_alive },
          ]}
          management={{ path: '/live', label: '直播源管理' }}
          distribution={{ path: distributionRoutes.live, label: '直播分发' }}
        />
        <ModuleCard
          title="EPG 节目单"
          icon={<CalendarDays size={18} />}
          accent="border-signal-cyan/25 bg-signal-cyan/10 text-cyan-200"
          stats={[
            { label: 'EPG 频道', value: counts?.channels },
            { label: '节目记录', value: counts?.programs },
            { label: '启用节目源', value: counts?.enabled_sources },
          ]}
          management={{ path: '/programs', label: '查看节目单' }}
          distribution={{ path: distributionRoutes.epg, label: '节目单分发' }}
        />
        <ModuleCard
          title="频道台标"
          icon={<Images size={18} />}
          accent="border-signal-mint/25 bg-signal-mint/10 text-emerald-200"
          stats={[
            { label: '台标总数', value: logoSummary.data?.total ?? counts?.logos },
            { label: '预置台标', value: logoSummary.data?.preset_total },
            { label: '自定义台标', value: logoSummary.data?.custom_total },
          ]}
          management={{ path: '/logos', label: '台标库' }}
          distribution={{ path: distributionRoutes.logos, label: '台标分发' }}
        />
        <Panel className="flex min-h-0 min-w-0 flex-col p-4 sm:p-5">
          <div className="mb-2 flex items-center justify-between gap-3">
            <h2 className="text-[15px] font-semibold">自动任务</h2>
            <Link to="/tasks/schedule" className="btn-ghost shrink-0 px-2.5 py-1.5 text-xs">
              调度设置
              <ChevronRight size={13} aria-hidden="true" />
            </Link>
          </div>
          {data ? (
            <ul className="grid flex-1 grid-rows-3 divide-y divide-white/[0.08]">
              <ScheduleRow
                icon={<MonitorPlay size={16} />}
                name="直播线路检测"
                detail={data.last_live_check_at ? `上次 ${dateTime(data.last_live_check_at)}` : '尚未检测'}
                enabled={data.live_check_enabled}
                next={data.next_live_check_at}
              />
              <ScheduleRow
                icon={<CalendarDays size={16} />}
                name="节目单采集"
                enabled={data.scheduler_enabled}
                next={data.next_scheduled_at}
                awaiting="暂无采集计划"
              />
              <ScheduleRow
                icon={<Eraser size={16} />}
                name="节目数据清理"
                detail={data.last_cleanup_at ? `上次 ${dateTime(data.last_cleanup_at)}` : '尚未清理'}
                enabled
                next={data.next_cleanup_at}
              />
            </ul>
          ) : dashboard.isLoading ? (
            <Skeleton className="mt-3 h-44" />
          ) : (
            <p className="py-6 text-sm text-white/60">暂无调度数据</p>
          )}
        </Panel>

        <Panel className="flex min-h-0 min-w-0 flex-col p-4 sm:p-5">
          <div className="mb-2 flex items-center justify-between gap-3">
            <h2 className="text-[15px] font-semibold">最近任务</h2>
            <Link to="/tasks" className="btn-ghost shrink-0 px-2.5 py-1.5 text-xs">
              任务管理
              <ChevronRight size={13} aria-hidden="true" />
            </Link>
          </div>
          {recentTasks.length > 0 ? (
            <ul className="flex min-h-0 flex-1 flex-col divide-y divide-white/[0.08] overflow-y-auto">
              {recentTasks.map((task) => <RecentTaskRow key={task.id} task={task} />)}
            </ul>
          ) : dashboard.isLoading ? (
            <Skeleton className="mt-3 h-44" />
          ) : (
            <div className="grid min-h-[180px] flex-1 content-center justify-items-center gap-2.5 rounded-xl border border-dashed border-white/10 p-6 text-sm text-white/60">
              <ListChecks size={21} className="text-white/40" aria-hidden="true" />
              {data ? '暂无任务记录' : '暂无任务数据'}
            </div>
          )}
        </Panel>
        <AurixProjectCard />
      </section>
    </div>
  )
}


const AURIX_URL = 'https://www.aurix-tv.com'
const aurixFeatures = ['IPTV 直播', 'FCC 快速换台', '影视服务器', 'TVBox 源', 'OpenList 挂载', '网盘挂载']

function AurixProjectCard() {
  return (
    <Panel
      aria-label="极光聚合"
      className="flex min-h-0 min-w-0 flex-col border-violet-300/25 p-4 sm:p-5"
      style={{
        background: 'radial-gradient(ellipse at 93% 0%, rgb(62 52 129 / .26), transparent 60%), radial-gradient(ellipse at 8% 14%, rgb(0 146 147 / .13), transparent 55%), rgb(19 27 40)',
      }}
    >
      <div className="flex min-h-[60px] items-start justify-between gap-2">
        <a href={AURIX_URL} target="_blank" rel="noopener noreferrer"
          className="block w-52 min-w-0 rounded-md focus-visible:outline focus-visible:outline-2 focus-visible:outline-violet-300"
          aria-label="打开极光聚合官网（新窗口）">
          <img src={aurixWordmark} alt="极光聚合 Aurix" className="h-auto w-full" />
        </a>
        <Badge tone="violet" className="mt-2 shrink-0">作者推荐</Badge>
      </div>
      <p className="mb-3 mt-2 text-[13px] leading-5 text-white/80">作者开发的聚合播放平台，支持 IPTV 直播与自有影音库。</p>
      <ul className="grid grid-cols-3 gap-1.5" aria-label="支持的功能">
        {aurixFeatures.map((feature) => (
          <li key={feature} className="flex min-h-8 items-center justify-center rounded-lg border border-white/10 bg-white/[0.035] px-0.5 text-center text-[11px] leading-tight text-white/80">
            {feature}
          </li>
        ))}
      </ul>
      <a href={AURIX_URL} target="_blank" rel="noopener noreferrer"
        className="mt-auto inline-flex w-fit items-center gap-1 rounded-md pt-2 text-xs text-violet-200 hover:text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-violet-300">
        访问官网 <ArrowUpRight size={13} aria-hidden="true" />
      </a>
    </Panel>
  )
}

type ModuleLink = { path: string; label: string }

function ModuleCard({
  title,
  icon,
  accent,
  stats,
  management,
  distribution,
}: {
  title: string
  icon: ReactNode
  accent: string
  stats: Array<{ label: string; value: number | undefined }>
  management: ModuleLink
  distribution: ModuleLink
}) {
  return (
    <article className="panel flex min-w-0 flex-col p-4 sm:p-5">
      <div className="flex items-center gap-2.5">
        <span className={clsx('grid h-9 w-9 shrink-0 place-items-center rounded-[10px] border', accent)} aria-hidden="true">
          {icon}
        </span>
        <h2 className="font-semibold text-white">{title}</h2>
      </div>
      <dl className="my-4 grid grid-cols-3 divide-x divide-white/[0.09] rounded-lg border border-white/[0.08] bg-ink-950/30 py-3">
        {stats.map(({ label, value }) => {
          const exactValue = value === undefined ? '—' : numberFormat.format(value)
          return (
            <div key={label} className="flex min-w-0 flex-col-reverse justify-between gap-1 px-2.5 sm:px-3.5">
              <dt className="text-xs leading-4 text-white/65">{label}</dt>
              <dd className="text-xl font-semibold leading-6 tabular-nums text-white xl:text-2xl" title={exactValue} aria-label={exactValue}>
                {value !== undefined && value >= 1_000_000 ? compactNumberFormat.format(value) : exactValue}
              </dd>
            </div>
          )
        })}
      </dl>
      <div className="mt-auto flex flex-wrap items-center gap-2">
        <Link to={management.path} className="btn-ghost min-w-28 justify-between gap-1.5 px-2.5 py-1.5 text-xs text-white/90">
          {management.label}
          <ChevronRight size={13} aria-hidden="true" />
        </Link>
        <Link
          to={distribution.path}
          className="inline-flex items-center gap-1 rounded-md px-2 py-1.5 text-xs text-white/60 transition hover:bg-white/[0.06] hover:text-white"
        >
          {distribution.label}
          <ArrowUpRight size={12} aria-hidden="true" />
        </Link>
      </div>
    </article>
  )
}

function ScheduleRow({
  icon,
  name,
  detail,
  enabled,
  next,
  awaiting = '等待调度',
}: {
  icon: ReactNode
  name: string
  detail?: string
  enabled: boolean
  next: string | null
  awaiting?: string
}) {
  return (
    <li>
      <div className={taskRow}>
        <div className="flex min-w-0 items-center gap-2.5">
          <span className="hidden h-8 w-8 shrink-0 place-items-center rounded-lg border border-white/[0.08] bg-white/[0.035] text-white/65 min-[420px]:grid" aria-hidden="true">
            {icon}
          </span>
          <div className="min-h-[38px] min-w-0">
            <p className="truncate text-sm font-medium leading-5 text-white/90" title={name}>{name}</p>
            {detail && <p className="mt-0.5 truncate text-[11px] leading-4 text-white/55">{detail}</p>}
          </div>
        </div>
        <div className={taskStatus}>
          <Badge tone={enabled ? 'mint' : 'neutral'} className="whitespace-nowrap px-2 py-[3px] text-[11px]">
            {enabled ? '已开启' : '已关闭'}
          </Badge>
          {enabled && (
            <span className={taskTime}>
              {next ? <>下次 <time dateTime={next}>{dateTime(next)}</time></> : awaiting}
            </span>
          )}
        </div>
      </div>
    </li>
  )
}

function RecentTaskRow({ task }: { task: Task }) {
  const type = taskTypeLabel(task.type)
  const isCollection = task.type === 'collect' || task.type === 'iptv_collect'
  const title = isCollection && task.source_name ? task.source_name : type
  const eventTime = task.finished_at ?? task.started_at ?? task.created_at

  return (
    <li className="flex min-h-[46px] max-h-16 flex-1">
      <Link
        to={`/tasks?task=${task.id}`}
        className="group grid min-w-0 flex-1 grid-cols-[minmax(0,1fr)_auto] items-center gap-2 rounded-md px-1 py-1 transition hover:bg-white/[0.05]"
      >
        <div className="min-w-0">
          <p className="truncate text-sm font-medium leading-5 text-white/90" title={title}>{title}</p>
          <p className="mt-0.5 truncate text-[11px] leading-4 text-white/55">
            {isCollection && task.source_name ? `${type} · ` : ''}{triggerLabel(task.trigger)}
          </p>
        </div>
        <div className={taskStatus}>
          <span className={clsx('badge whitespace-nowrap px-2 py-[3px] text-[11px]', statusTone(task.status))}>
            {statusLabel[task.status]}
          </span>
          <time dateTime={eventTime} className={clsx(taskTime, 'flex items-center gap-1')}>
            {dateTime(eventTime)}
            <ChevronRight size={13} className="hidden text-white/35 group-hover:text-white/75 sm:block" aria-hidden="true" />
          </time>
        </div>
      </Link>
    </li>
  )
}
