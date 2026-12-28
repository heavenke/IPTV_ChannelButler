import { useQuery } from '@tanstack/react-query'
import {
  ArrowUpRight,
  CalendarDays,
  ChevronLeft,
  ChevronRight,
  Clock3,
  RefreshCw,
  Search,
  Tv,
  X,
} from 'lucide-react'
import { useDeferredValue, useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { clsx } from 'clsx'
import { EmptyState, PageHeader, Panel, Skeleton } from '../components/ui'
import { api } from '../lib/api'
import { epgPages } from '../lib/navigation'
import { channelLibraryPath } from '../lib/channelLibraryRoutes'
import { clockTime, localDateInput, shiftDate } from '../lib/format'

const PAGE_SIZE = 80

export function ProgramsPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const [date, setDate] = useState(localDateInput())
  const [channelId, setChannelId] = useState(searchParams.get('channel') || '')
  const [search, setSearch] = useState('')
  const [offset, setOffset] = useState(0)
  const deferredSearch = useDeferredValue(search)

  useEffect(() => {
    const channel = searchParams.get('channel')
    if (channel) setChannelId(channel)
  }, [searchParams])

  const channels = useQuery({ queryKey: ['channels', 'all'], queryFn: () => api.channels({ limit: 2000, with_programmes: true }) })
  const programs = useQuery({
    queryKey: ['programs', date, channelId, deferredSearch, offset],
    queryFn: () =>
      api.programs({
        date,
        channel_id: channelId ? Number(channelId) : undefined,
        q: deferredSearch || undefined,
        limit: PAGE_SIZE,
        offset,
      }),
  })

  const channelLookup = useMemo(
    () => new Map((channels.data?.items || []).map((channel) => [channel.id, channel])),
    [channels.data],
  )
  const activeChannel = channelId ? channelLookup.get(Number(channelId)) : null
  const total = programs.data?.total || 0
  const items = programs.data?.items || []
  const page = Math.floor(offset / PAGE_SIZE) + 1
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE))
  const today = localDateInput()

  const changeDate = (next: string) => {
    setDate(next)
    setOffset(0)
  }
  const changeChannel = (value: string) => {
    setChannelId(value)
    setOffset(0)
    if (value) setSearchParams({ channel: value }, { replace: true })
    else setSearchParams({}, { replace: true })
  }

  const resetFilters = () => {
    setDate(today)
    setChannelId('')
    setSearch('')
    setOffset(0)
    setSearchParams({}, { replace: true })
  }
  const hasFilters = Boolean(channelId || search) || date !== today

  return (
    <div>
      <PageHeader
        title="节目单" tabs={epgPages} tabsLabel="EPG 分页"
        actions={<>
          <Link to={channelLibraryPath} className="btn-ghost">频道库</Link>
          <button type="button" className="btn-ghost" onClick={() => programs.refetch()}>
            <RefreshCw className={clsx('h-3.5 w-3.5', programs.isFetching && 'animate-spin')} />
            刷新
          </button>
        </>}
      />

      <Panel className="overflow-hidden">
        <div className="flex flex-col gap-4 border-b border-white/[0.06] p-4 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex items-center gap-2">
            <button type="button" className="icon-btn" onClick={() => changeDate(shiftDate(date, -1))} aria-label="前一天">
              <ChevronLeft className="h-4 w-4" />
            </button>
            <div className="relative">
              <CalendarDays className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-white/45" />
              <input
                type="date"
                value={date}
                onChange={(event) => changeDate(event.target.value)}
                className="field w-[170px] pl-9 font-mono text-xs [color-scheme:dark]"
              />
            </div>
            <button type="button" className="icon-btn" onClick={() => changeDate(shiftDate(date, 1))} aria-label="后一天">
              <ChevronRight className="h-4 w-4" />
            </button>
            <button
              type="button"
              className={clsx('btn-ghost ml-1', date === today && 'border-signal-violet/30 text-violet-200')}
              onClick={() => changeDate(today)}
            >
              今天
            </button>
          </div>

          <div className="flex flex-1 flex-wrap items-center gap-2 lg:justify-end">
            <div className="relative min-w-[200px] flex-1 lg:max-w-[280px]">
              <Search className="pointer-events-none absolute left-3.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-white/45" />
              <input
                className="field pl-9"
                value={search}
                onChange={(event) => {
                  setSearch(event.target.value)
                  setOffset(0)
                }}
                placeholder="搜索节目名称…"
              />
            </div>
            <select
              className="field w-[180px] text-xs"
              value={channelId}
              onChange={(event) => changeChannel(event.target.value)}
            >
              <option value="" className="bg-ink-850">全部频道</option>
              {(channels.data?.items || []).map((channel) => (
                <option key={channel.id} value={channel.id} className="bg-ink-850">
                  {channel.name}
                </option>
              ))}
            </select>
            {hasFilters && (
              <button type="button" className="btn-ghost" onClick={resetFilters}>
                <X className="h-3.5 w-3.5" />
                清除
              </button>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.06] bg-white/[0.012] px-5 py-3">
          <div className="flex items-center gap-2 text-xs text-white/58">
            <Clock3 className="h-3.5 w-3.5 text-white/45" />
            {date} 共 <span className="font-mono text-white/83">{total.toLocaleString('zh-CN')}</span> 条节目
            {activeChannel && (
              <>
                <span className="text-white/28">·</span>
                <span className="flex items-center gap-1 text-white/72">
                  <Tv className="h-3 w-3" />
                  {activeChannel.name}
                </span>
              </>
            )}
          </div>
          <div className="flex items-center gap-2 text-xs text-white/45">
            <span>显示第 {page} / {pages} 页</span>
          </div>
        </div>

        {programs.isLoading ? (
          <div className="space-y-2 p-5">
            {Array.from({ length: 8 }).map((_, index) => (
              <Skeleton key={index} className="h-12" />
            ))}
          </div>
        ) : items.length === 0 ? (
          <div className="p-8">
            <EmptyState
              icon={<CalendarDays className="h-5 w-5" />}
              title="这个日期没有节目"
              description="可以切换日期、清除筛选，或者先到节目源页面运行一次采集。"
              action={
                hasFilters ? (
                  <button type="button" className="btn-ghost" onClick={resetFilters}>
                    清除筛选
                  </button>
                ) : (
                  <Link to="/sources" className="btn-signal">
                    前往节目源
                    <ArrowUpRight className="h-3.5 w-3.5" />
                  </Link>
                )
              }
            />
          </div>
        ) : (
          <div className="max-h-[calc(100vh-500px)] min-h-[320px] overflow-auto">
            <table className="w-full min-w-[900px] border-collapse text-left">
              <thead className="sticky top-0 z-10 bg-ink-850/95 backdrop-blur">
                <tr className="border-b border-white/[0.06] text-xs tracking-[0.06em] text-white/45">
                  <th className="w-[150px] px-5 py-3 font-medium">时间</th>
                  <th className="w-[210px] px-4 py-3 font-medium">频道</th>
                  <th className="px-4 py-3 font-medium">节目</th>
                  <th className="w-[170px] px-5 py-3 font-medium">节目源</th>
                </tr>
              </thead>
              <tbody>
                {items.map((program) => {
                  const live =
                    date === today &&
                    new Date(program.start_time) <= new Date() &&
                    new Date(program.end_time) > new Date()
                  const endsNextDay = program.local_end.slice(0, 10) !== date
                  return (
                    <tr
                      key={program.id}
                      className={clsx(
                        'row-hover border-b border-white/[0.035] last:border-0',
                        live && 'bg-signal-mint/[0.025]',
                      )}
                    >
                      <td className="px-5 py-3.5">
                        <div className="flex items-center gap-2">
                          {live && <span className="h-1.5 w-1.5 rounded-full bg-signal-mint shadow-[0_0_8px_rgba(52,211,153,.8)]" />}
                          <div className="font-mono text-xs text-white/78">
                            {clockTime(program.start_time)}
                            <span className="mx-1.5 text-white/28">—</span>
                            {endsNextDay ? `次日 ${clockTime(program.end_time)}` : clockTime(program.end_time)}
                          </div>
                        </div>
                      </td>
                      <td className="px-4 py-3.5">
                        <div className="min-w-0">
                          <div className="truncate text-xs text-white/83">{program.channel_name}</div>
                          <div className="mt-0.5 truncate text-xs text-white/36">
                            {program.channel_group_name || program.xmltv_id}
                          </div>
                        </div>
                      </td>
                      <td className="max-w-[520px] px-4 py-3.5">
                        <div className="flex items-start gap-2">
                          <div className="min-w-0">
                            <div className="text-[13px] leading-5 text-white/90">{program.title}</div>
                            {program.description && (
                              <div className="mt-1 line-clamp-1 text-xs text-white/45">{program.description}</div>
                            )}
                          </div>
                          {live && (
                            <span className="shrink-0 rounded-full border border-signal-mint/20 bg-signal-mint/10 px-1.5 py-0.5 text-xs font-semibold text-emerald-200">
                              正在播出
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="px-5 py-3.5">
                        <span className="rounded-lg border border-white/[0.06] bg-white/[0.02] px-2 py-1 text-xs text-white/58">
                          {program.source_name}
                        </span>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-white/[0.06] px-5 py-3">
          <span className="text-xs text-white/45">
            {total > 0
              ? `第 ${offset + 1}–${Math.min(offset + PAGE_SIZE, total)} 条，共 ${total.toLocaleString('zh-CN')} 条`
              : '暂无数据'}
          </span>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              className="icon-btn h-8 w-8"
              disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
              aria-label="上一页"
            >
              <ChevronLeft className="h-3.5 w-3.5" />
            </button>
            <span className="px-2 font-mono text-xs text-white/52">
              {page} / {pages}
            </span>
            <button
              type="button"
              className="icon-btn h-8 w-8"
              disabled={offset + PAGE_SIZE >= total}
              onClick={() => setOffset(offset + PAGE_SIZE)}
              aria-label="下一页"
            >
              <ChevronRight className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </Panel>
    </div>
  )
}
