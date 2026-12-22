import { useQuery } from '@tanstack/react-query'
import {
  ArrowUpRight,
  Clock3,
  Layers3,
  RefreshCw,
  Search,
  SlidersHorizontal,
  Tv,
  Waypoints,
  X,
} from 'lucide-react'
import { useDeferredValue, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { clsx } from 'clsx'
import { Badge, EmptyState, PageHeader, Panel, Skeleton } from '../components/ui'
import { api } from '../lib/api'
import { clockTime } from '../lib/format'
import type { SmartGroup, SmartGroupNode } from '../lib/types'

export function ChannelsPage() {
  const [search, setSearch] = useState('')
  const [smartType, setSmartType] = useState('')
  const [smartSub, setSmartSub] = useState('')
  const [sourceId, setSourceId] = useState('')
  const deferredSearch = useDeferredValue(search)
  const smartGroupFilter = smartSub || smartType

  const sources = useQuery({ queryKey: ['sources'], queryFn: api.sources })
  const channels = useQuery({
    queryKey: ['channels', deferredSearch, smartType, smartSub, sourceId],
    queryFn: () =>
      api.channels({
        q: deferredSearch || undefined,
        smart_group: smartGroupFilter || undefined,
        source_id: sourceId ? Number(sourceId) : undefined,
        limit: 2000,
      }),
  })

  const items = channels.data?.items || []
  const total = channels.data?.total || 0
  const totalAll = channels.data?.total_all ?? total
  const smartGroupTree = channels.data?.smart_group_tree || []
  const activeSmartNode = smartGroupTree.find((node) => node.id === smartType)
  const currentCount = items.filter((item) => item.current_program).length
  const sharedCount = items.filter((item) => item.is_shared).length
  const mappedSourceCount = new Set(items.flatMap((item) => item.sources.map((source) => source.source_id))).size
  const hasFilters = Boolean(search || smartType || smartSub || sourceId)

  const resetFilters = () => {
    setSearch('')
    setSmartType('')
    setSmartSub('')
    setSourceId('')
  }

  const chooseSmartType = (type: string) => {
    setSmartType(type)
    setSmartSub('')
  }

  return (
    <div>
      <PageHeader
        title="频道库"
        description="多个节目源的频道按智能名称规则合并。共享频道沿用 CNTV 的 XMLTV ID，未能匹配的频道使用独立 XMLTV ID。"
        actions={
          <button type="button" className="btn-ghost" onClick={() => channels.refetch()}>
            <RefreshCw className={clsx('h-3.5 w-3.5', channels.isFetching && 'animate-spin')} />
            刷新
          </button>
        }
      />

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <MiniMetric icon={<Tv className="h-3.5 w-3.5" />} label="频道总数" value={total} />
        <MiniMetric icon={<Waypoints className="h-3.5 w-3.5" />} label="共享频道" value={sharedCount} />
        <MiniMetric icon={<Layers3 className="h-3.5 w-3.5" />} label="当前有节目" value={currentCount} />
        <MiniMetric icon={<SlidersHorizontal className="h-3.5 w-3.5" />} label="已关联节目源" value={mappedSourceCount} />
      </div>

      <Panel className="mt-5 p-4 sm:p-5">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
          <div>
            <div className="eyebrow">智能分组</div>
            <p className="mt-1.5 max-w-3xl text-sm leading-6 text-white/58">
              按频道类型和地区自动归类。省份分组包含该省卫视；同一频道在多个分组中复用，不重复存储频道和节目数据。
            </p>
          </div>
          <span className="shrink-0 text-xs text-white/45">无法识别的频道归入「其它」</span>
        </div>

        <div className="mt-4 flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => chooseSmartType('')}
            className={clsx(
              'inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs transition',
              !smartType
                ? 'border-signal-violet/35 bg-signal-violet/15 text-white'
                : 'border-white/[0.07] bg-white/[0.025] text-white/65 hover:border-white/15 hover:bg-white/[0.04]',
            )}
          >
            全部
            <span className="font-mono text-white/45">{totalAll.toLocaleString('zh-CN')}</span>
          </button>
          {smartGroupTree.map((node) => (
            <button
              key={node.id}
              type="button"
              onClick={() => chooseSmartType(node.id)}
              className={clsx(
                'inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs transition',
                smartType === node.id
                  ? 'border-signal-violet/35 bg-signal-violet/15 text-white'
                  : 'border-white/[0.07] bg-white/[0.025] text-white/65 hover:border-white/15 hover:bg-white/[0.04]',
              )}
            >
              {node.name}
              <span className="font-mono text-white/45">{node.count.toLocaleString('zh-CN')}</span>
            </button>
          ))}
        </div>

        {activeSmartNode?.children && activeSmartNode.children.length > 0 && (
          <div className="mt-4 flex flex-wrap items-center gap-3 rounded-xl border border-white/[0.06] bg-white/[0.02] px-4 py-3">
            <span className="text-xs text-white/45">
              {activeSmartNode.id === 'province' ? '选择省份' : '选择城市'}
            </span>
            <select
              className="field w-[180px] py-2 text-xs"
              value={smartSub}
              onChange={(event) => setSmartSub(event.target.value)}
            >
              <option value="" className="bg-ink-850">
                全部{activeSmartNode.name}
              </option>
              {activeSmartNode.children.map((child: SmartGroupNode) => (
                <option key={child.id} value={child.id} className="bg-ink-850">
                  {child.name}（{child.count.toLocaleString('zh-CN')}）
                </option>
              ))}
            </select>
            <span className="text-xs text-white/45">显示该分组下的频道</span>
          </div>
        )}
      </Panel>

      <Panel className="mt-5 overflow-hidden">
        <div className="flex flex-col gap-3 border-b border-white/[0.06] p-4 lg:flex-row lg:items-center">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-white/45" />
            <input
              className="field pl-9"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="搜索频道名或 XMLTV ID…"
            />
          </div>
          <div className="flex flex-wrap gap-2">
            <select
              className="field w-[190px] py-2 text-xs"
              value={sourceId}
              onChange={(event) => setSourceId(event.target.value)}
            >
              <option value="" className="bg-ink-850">全部节目源</option>
              {(sources.data?.items || []).map((source) => (
                <option key={source.id} value={source.id} className="bg-ink-850">
                  {source.kind === 'official' ? '官方 · ' : '第三方 · '}
                  {source.name}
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

        {channels.isLoading ? (
          <div className="space-y-2 p-5">
            {Array.from({ length: 8 }).map((_, index) => (
              <Skeleton key={index} className="h-14" />
            ))}
          </div>
        ) : items.length === 0 ? (
          <div className="p-8">
            <EmptyState
              icon={<Tv className="h-5 w-5" />}
              title="没有匹配的频道"
              description="还没有频道数据时，请先在节目源页面运行一次采集。也可以调整搜索条件。"
              action={
                hasFilters ? (
                  <button type="button" className="btn-ghost" onClick={resetFilters}>
                    清除筛选项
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
          <div className="max-h-[calc(100vh-520px)] min-h-[300px] overflow-auto">
            <table className="w-full min-w-[900px] border-collapse text-left">
              <thead className="sticky top-0 z-10 bg-ink-850/95 backdrop-blur">
                <tr className="border-b border-white/[0.06] text-xs tracking-[0.06em] text-white/45">
                  <th className="px-5 py-3 font-medium">频道</th>
                  <th className="px-4 py-3 font-medium">智能分组</th>
                  <th className="px-4 py-3 font-medium">关联节目源</th>
                  <th className="whitespace-nowrap px-4 py-3 text-right font-medium">节目数</th>
                  <th className="px-4 py-3 font-medium">当前节目</th>
                  <th className="px-5 py-3 text-right font-medium">节目单</th>
                </tr>
              </thead>
              <tbody>
                {items.map((channel) => (
                  <tr key={channel.id} className="row-hover border-b border-white/[0.035] last:border-0">
                    <td className="px-5 py-3.5">
                      <div className="flex items-center gap-3">
                        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-white/[0.07] bg-white/[0.03] text-white/52">
                          <Tv className="h-3.5 w-3.5" />
                        </div>
                        <div className="min-w-0">
                          <div className="flex items-center gap-2">
                            <span className="truncate text-[13px] font-medium text-white/86">{channel.name}</span>
                            {channel.is_shared && <Badge tone="violet">共享</Badge>}
                          </div>
                          <div className="mono mt-1 text-xs text-white/45">{channel.xmltv_id}</div>
                        </div>
                      </div>
                    </td>
                    <td className="px-4 py-3.5">
                      <div className="flex max-w-[180px] flex-wrap gap-1">
                        {channel.smart_groups.map((group) => (
                          <SmartGroupTag key={group.id} group={group} />
                        ))}
                      </div>
                    </td>
                    <td className="px-4 py-3.5">
                      <div className="flex max-w-[300px] flex-wrap gap-1">
                        {channel.sources.slice(0, 2).map((source) => (
                          <span
                            key={`${source.source_id}-${source.channel_name}`}
                            title={`${source.name} · ${source.channel_name}`}
                            className="max-w-[140px] truncate rounded-md border border-white/[0.06] bg-white/[0.02] px-1.5 py-0.5 text-xs text-white/58"
                          >
                            {source.name}
                          </span>
                        ))}
                        {channel.sources.length > 2 && (
                          <span className="rounded-md border border-white/[0.06] bg-white/[0.02] px-1.5 py-0.5 text-xs text-white/52">
                            +{channel.sources.length - 2}
                          </span>
                        )}
                        {channel.sources.length === 0 && <span className="text-xs text-white/36">—</span>}
                      </div>
                    </td>
                    <td className="px-4 py-3.5 text-right font-mono text-xs text-white/58">
                      {channel.program_count.toLocaleString('zh-CN')}
                    </td>
                    <td className="max-w-[250px] px-4 py-3.5">
                      {channel.current_program ? (
                        <div className="flex items-center gap-2">
                          <Clock3 className="h-3 w-3 shrink-0 text-signal-mint" />
                          <div className="min-w-0">
                            <div className="truncate text-[13px] text-white/86">{channel.current_program.title}</div>
                            <div className="mt-0.5 text-xs text-white/45">
                              至 {clockTime(channel.current_program.end_time)}
                            </div>
                          </div>
                        </div>
                      ) : (
                        <span className="text-xs text-white/36">当前无节目</span>
                      )}
                    </td>
                    <td className="px-5 py-3.5 text-right">
                      <Link
                        to={`/programs?channel=${channel.id}`}
                        className="inline-flex items-center gap-1 whitespace-nowrap rounded-lg border border-white/[0.07] bg-white/[0.025] px-2.5 py-1.5 text-xs text-white/65 transition hover:border-white/15 hover:text-white/86"
                      >
                        查看
                        <ArrowUpRight className="h-3 w-3" />
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-white/[0.06] px-5 py-3 text-xs text-white/45">
          <span>
            显示 {items.length.toLocaleString('zh-CN')} / {total.toLocaleString('zh-CN')} 个频道
          </span>
          <span>共享频道：多个节目源关联到同一个 XMLTV ID</span>
        </div>
      </Panel>
    </div>
  )
}

function MiniMetric({
  icon,
  label,
  value,
}: {
  icon: ReactNode
  label: string
  value: number
}) {
  return (
    <Panel className="flex items-center gap-3.5 p-4">
      <div className="flex h-9 w-9 items-center justify-center rounded-xl border border-white/[0.07] bg-white/[0.025] text-white/58">
        {icon}
      </div>
      <div>
        <div className="text-xs uppercase tracking-[0.16em] text-white/45">{label}</div>
        <div className="mt-0.5 font-display text-[22px] tracking-tight text-white/85">
          {value.toLocaleString('zh-CN')}
        </div>
      </div>
    </Panel>
  )
}

function SmartGroupTag({ group }: { group: SmartGroup }) {
  const tone = {
    cctv: 'violet',
    satellite: 'cyan',
    province: 'mint',
    city: 'neutral',
    region: 'amber',
    other: 'neutral',
  }[group.type] as 'violet' | 'cyan' | 'mint' | 'neutral' | 'amber'
  return <Badge tone={tone}>{group.name}</Badge>
}
