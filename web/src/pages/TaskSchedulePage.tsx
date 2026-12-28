import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Clock3, HardDrive, RadioTower, RefreshCw, SlidersHorizontal, Trash2 } from 'lucide-react'
import type { ReactNode } from 'react'
import { useNavigate } from 'react-router-dom'
import { toast } from 'sonner'
import { IptvSchedulePanel } from '../components/IptvSchedulePanel'
import { Badge, PageHeader, Panel, Spinner, StatusDot, Toggle } from '../components/ui'
import { api } from '../lib/api'
import { taskPages } from '../lib/navigation'
import { dateTime, relativeTime } from '../lib/format'
import type { AppSettings } from '../lib/types'

export function TaskSchedulePage() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const settings = useQuery({ queryKey: ['settings'], queryFn: api.settings })

  const update = useMutation({
    mutationFn: (payload: Partial<AppSettings>) => api.updateSettings(payload),
    onSuccess: async (data) => {
      queryClient.setQueryData(['settings'], data)
      await queryClient.invalidateQueries({ queryKey: ['dashboard'] })
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const cleanup = useMutation({
    mutationFn: api.cleanup,
    onSuccess: async (result) => {
      await queryClient.invalidateQueries({ queryKey: ['tasks'] })
      toast.success(result.reused ? '已有清理任务正在运行' : '清理任务已排队')
      navigate(`/tasks?task=${result.item.id}`)
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const liveCheck = useMutation({
    mutationFn: api.checkAllLive,
    onSuccess: async (result) => {
      await queryClient.invalidateQueries({ queryKey: ['tasks'] })
      await queryClient.invalidateQueries({ queryKey: ['settings'] })
      toast.success(result.reused ? '已有直播检测任务正在运行' : '直播检测任务已排队')
      navigate(`/tasks?task=${result.item.id}`)
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const updateSetting = (payload: Partial<AppSettings>) => update.mutate(payload)
  const saving = update.isPending
  const schedulerEnabled = settings.data?.scheduler_enabled ?? true
  const liveCheckEnabled = settings.data?.live_check_enabled ?? true
  const liveInterval = settings.data?.live_check_interval_hours ?? 6
  const liveIntervalOptions = Array.from(
    new Set([1, 2, 3, 4, 6, 8, 12, 24, liveInterval]),
  ).sort((left, right) => left - right)
  const liveStats = settings.data?.last_live_check_stats || {}

  return (
    <div>
      <PageHeader title="调度与检测" tabs={taskPages} tabsLabel="任务管理分页" />
      {!settings.data ? (
        <Panel className="p-5">
          {settings.isError
            ? <button type="button" className="btn-ghost" onClick={() => settings.refetch()}>重试读取调度设置</button>
            : <Spinner />}
        </Panel>
      ) : <>
        <Panel className="p-5 sm:p-6">
          <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
            <div className="flex items-start gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-2xl border border-signal-violet/20 bg-signal-violet/10 text-violet-200">
                <SlidersHorizontal className="h-4 w-4" />
              </div>
              <div>
                <div className="eyebrow">调度与数据</div>
                <h2 className="mt-1.5 font-display text-[21px] font-semibold tracking-[-0.04em] text-white">
                  调度与数据保留
                </h2>
                <p className="mt-1 max-w-2xl text-sm leading-6 text-white/58">
                  自动调度控制节目源是否按各自间隔采集；节目单覆盖和历史保留分别控制采集范围与数据清理窗口。
                </p>
              </div>
            </div>
            <Badge tone="cyan">
              <HardDrive className="h-3 w-3" />
              最长保留 7 天
            </Badge>
          </div>

          <div className="mt-6 grid gap-4 lg:grid-cols-3">
            <div className="rounded-2xl border border-white/[0.06] bg-white/[0.02] p-4">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <div className="text-sm font-medium text-white/86">自动调度</div>
                  <p className="mt-1 text-xs leading-5 text-white/58">EPG 节目源按各自间隔自动采集</p>
                </div>
                <Toggle
                  title="EPG 自动调度"
                  checked={schedulerEnabled}
                  onChange={(value) => updateSetting({ scheduler_enabled: value })}
                  disabled={saving}
                />
              </div>
              <div className="mt-4 flex items-center gap-2 text-xs text-white/65">
                <StatusDot tone={schedulerEnabled ? 'mint' : 'amber'} pulse={schedulerEnabled} />
                {schedulerEnabled ? 'EPG 自动调度已开启' : 'EPG 自动调度已关闭'}
              </div>
            </div>

            <SettingBox
              label="节目单覆盖"
              value={`${settings.data?.collect_days ?? 7} 天`}
            >
              <select
                className="field"
                value={settings.data?.collect_days ?? 7}
                disabled={saving}
                onChange={(event) => updateSetting({ collect_days: Number(event.target.value) })}
              >
                {[1, 2, 3, 4, 5, 6, 7].map((days) => (
                  <option key={days} value={days} className="bg-ink-850">
                    {days} 天
                  </option>
                ))}
              </select>
              <p className="mt-2 text-xs leading-5 text-white/58">
                每次采集从今天起覆盖未来 N 天，部分节目源会根据上游能力缩短范围。
              </p>
            </SettingBox>

            <SettingBox
              label="历史保留"
              value={`${settings.data?.retention_days ?? 7} 天`}
            >
              <select
                className="field"
                value={settings.data?.retention_days ?? 7}
                disabled={saving}
                onChange={(event) => updateSetting({ retention_days: Number(event.target.value) })}
              >
                {[1, 2, 3, 4, 5, 6, 7].map((days) => (
                  <option key={days} value={days} className="bg-ink-850">
                    {days} 天
                  </option>
                ))}
              </select>
              <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
                <p className="text-xs leading-5 text-white/58">超出保留期的节目会自动删除。</p>
                <button
                  type="button"
                  className="btn-ghost px-2.5 py-1.5"
                  disabled={cleanup.isPending}
                  onClick={() => cleanup.mutate()}
                >
                  {cleanup.isPending ? <Spinner /> : <Trash2 className="h-3.5 w-3.5" />}
                  立即清理
                </button>
              </div>
            </SettingBox>
          </div>

          <div className="mt-5 flex flex-wrap items-center gap-x-5 gap-y-2 border-t border-white/[0.06] pt-4 text-xs text-white/58">
            <span className="flex items-center gap-2">
              <Clock3 className="h-3.5 w-3.5 text-white/45" />
              上次清理：
              {settings.data?.last_cleanup_at ? dateTime(settings.data.last_cleanup_at) : '尚未执行'}
            </span>
            <span>
              下次清理：
              {settings.data?.next_cleanup_at
                ? `${dateTime(settings.data.next_cleanup_at)}（${relativeTime(settings.data.next_cleanup_at)}）`
                : '等待安排'}
            </span>
            <span className="text-white/45">后台每 6 小时检查一次，也可以立即手动清理。</span>
          </div>
        </Panel>

        <Panel className="mt-5 p-5 sm:p-6">
          <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
            <div className="flex items-start gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-2xl border border-signal-mint/20 bg-signal-mint/10 text-emerald-200">
                <RadioTower className="h-4 w-4" />
              </div>
              <div>
                <div className="eyebrow">直播源检测</div>
                <h2 className="mt-1.5 font-display text-[21px] font-semibold tracking-[-0.04em] text-white">
                  直播线路检测
                </h2>
                <p className="mt-1 max-w-2xl text-sm leading-6 text-white/58">
                  定时探测所有启用的直播线路。探测只读取少量数据，不下载完整流；频道所有线路失效时自动暂时禁用，分组内全部频道失效时分组自动暂时禁用。
                </p>
              </div>
            </div>
            <Badge tone={liveCheckEnabled ? 'mint' : 'amber'}>
              <Clock3 className="h-3 w-3" />
              {liveCheckEnabled ? `每 ${liveInterval} 小时` : '已关闭'}
            </Badge>
          </div>

          <div className="mt-6 grid gap-4 lg:grid-cols-3">
            <div className="rounded-2xl border border-white/[0.06] bg-white/[0.02] p-4">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <div className="text-sm font-medium text-white/86">定时检测</div>
                  <p className="mt-1 text-xs leading-5 text-white/58">
                    关闭后仍可在直播源管理页手动检测线路。
                  </p>
                </div>
                <Toggle
                  title="定时检测"
                  checked={liveCheckEnabled}
                  onChange={(value) => updateSetting({ live_check_enabled: value })}
                  disabled={saving}
                />
              </div>
              <div className="mt-4 flex items-center gap-2 text-xs text-white/65">
                <StatusDot
                  tone={liveCheckEnabled ? 'mint' : 'amber'}
                  pulse={liveCheckEnabled}
                />
                {liveCheckEnabled ? '定时检测已开启' : '定时检测已关闭'}
              </div>
            </div>

            <SettingBox label="检测间隔" value={`每 ${liveInterval} 小时`}>
              <select
                className="field"
                value={liveInterval}
                disabled={saving}
                onChange={(event) =>
                  updateSetting({ live_check_interval_hours: Number(event.target.value) })
                }
              >
                {liveIntervalOptions.map((hours) => (
                  <option key={hours} value={hours} className="bg-ink-850">
                    每 {hours} 小时
                  </option>
                ))}
              </select>
              <p className="mt-2 text-xs leading-5 text-white/58">
                最小 1 小时。修改间隔或重新开启后，会从现在起重新计算下一次检测时间。
              </p>
            </SettingBox>

            <SettingBox
              label="上次检测"
              value={
                settings.data?.last_live_check_at
                  ? dateTime(settings.data.last_live_check_at)
                  : '尚未检测'
              }
            >
              <div className="flex flex-wrap items-center gap-2 text-xs text-white/58">
                {liveStats.sources ? (
                  <>
                    <Badge tone="mint">可用 {liveStats.alive ?? 0}</Badge>
                    <Badge tone={liveStats.dead ? 'rose' : 'neutral'}>
                      失效 {liveStats.dead ?? 0}
                    </Badge>
                    <Badge tone="amber">
                      自动禁用频道 {liveStats.channels_auto_disabled ?? 0}
                    </Badge>
                  </>
                ) : (
                  <span>还没有检测结果</span>
                )}
              </div>
              <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
                <p className="text-xs leading-5 text-white/58">
                  下次：
                  {settings.data?.next_live_check_at
                    ? `${dateTime(settings.data.next_live_check_at)}（${relativeTime(settings.data.next_live_check_at)}）`
                    : '—'}
                </p>
                <button
                  type="button"
                  className="btn-ghost px-2.5 py-1.5"
                  disabled={liveCheck.isPending}
                  onClick={() => liveCheck.mutate()}
                >
                  {liveCheck.isPending ? <Spinner /> : <RefreshCw className="h-3.5 w-3.5" />}
                  立即检测
                </button>
              </div>
            </SettingBox>
          </div>
        </Panel>
      </>}
      <IptvSchedulePanel />
    </div>
  )
}

function SettingBox({
  label,
  value,
  children,
}: {
  label: string
  value: string
  children: ReactNode
}) {
  return (
    <div className="rounded-2xl border border-white/[0.06] bg-white/[0.02] p-4">
      <div className="mb-2 flex items-center justify-between gap-3">
        <div className="text-sm font-medium text-white/86">{label}</div>
        <div className="text-xs text-white/45">{value}</div>
      </div>
      {children}
    </div>
  )
}
