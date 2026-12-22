import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Clock3,
  Code2,
  Copy,
  ExternalLink,
  FileCode2,
  FileText,
  Globe2,
  Link2,
  Lock,
  ListChecks,
  Play,
  RadioTower,
  Server,
  Share2,
  ShieldCheck,
} from 'lucide-react'
import { useMemo, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'
import { clsx } from 'clsx'
import { Badge, PageHeader, Panel, Spinner, Toggle } from '../components/ui'
import { api } from '../lib/api'
import { copyText } from '../lib/format'

export function LiveDistributionPage() {
  const origin = typeof window !== 'undefined' ? window.location.origin : ''
  const queryClient = useQueryClient()
  const groups = useQuery({ queryKey: ['live-groups'], queryFn: api.liveGroups })
  const settingsQuery = useQuery({ queryKey: ['settings'], queryFn: api.settings })
  const settings = settingsQuery.data
  const distributionEnabled = settings?.live_plain_enabled ?? true
  const [onlyAlive, setOnlyAlive] = useState(true)
  const [grouped, setGrouped] = useState(true)
  const [groupId, setGroupId] = useState('')
  const [previewFormat, setPreviewFormat] = useState<'txt' | 'm3u' | null>(null)
  const [preview, setPreview] = useState<string | null>(null)

  const toggleDistribution = useMutation({
    mutationFn: (payload: {
      live_plain_enabled?: boolean
    }) => api.updateSettings(payload),
    onSuccess: (data) => {
      queryClient.setQueryData(['settings'], data)
      queryClient.invalidateQueries({ queryKey: ['settings'] })
      toast.success('分发设置已更新')
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const txtUrl = useMemo(() => {
    const params = new URLSearchParams()
    params.set('only_alive', onlyAlive ? 'true' : 'false')
    params.set('grouped', grouped ? 'true' : 'false')
    if (groupId) params.set('group_id', groupId)
    return `${origin}/api/live/txt?${params.toString()}`
  }, [grouped, groupId, onlyAlive, origin])

  const m3uUrl = useMemo(() => {
    const params = new URLSearchParams()
    params.set('only_alive', onlyAlive ? 'true' : 'false')
    if (groupId) params.set('group_id', groupId)
    return `${origin}/api/live/m3u?${params.toString()}`
  }, [groupId, onlyAlive, origin])

  const test = useMutation({
    mutationFn: async (format: 'txt' | 'm3u') => {
      if (!distributionEnabled) throw new Error('直播分发已关闭')
      const url = format === 'txt' ? txtUrl : m3uUrl
      const response = await fetch(url)
      const text = await response.text()
      if (!response.ok) throw new Error(`HTTP ${response.status}`)
      return { format, text }
    },
    onSuccess: ({ format, text }) => {
      setPreviewFormat(format)
      setPreview(text.length > 16000 ? `${text.slice(0, 16000)}\n\n… 预览已截断，完整内容请通过地址访问` : text)
    },
    onError: (error: Error) => {
      setPreview(null)
      toast.error(`预览失败：${error.message}`)
    },
  })

  const copy = async (value: string, label: string) => {
    await copyText(value)
    toast.success(`${label} 已复制`)
  }

  return (
    <div>
      <PageHeader
        title="直播分发"
        description="发布按分组和频道顺序排列的 TXT 与 M3U 直播列表。M3U 会附带已配置的频道台标。"
        actions={
          <>
            <Link to="/live" className="btn-ghost">
              <RadioTower className="h-3.5 w-3.5" />
              直播源管理
            </Link>
            {distributionEnabled ? (
              <a href={m3uUrl} target="_blank" rel="noreferrer" className="btn-signal">
                <Play className="h-3.5 w-3.5" />
                打开 M3U
              </a>
            ) : (
              <span className="btn-ghost cursor-not-allowed opacity-50">
                <Lock className="h-3.5 w-3.5" />
                直播分发已关闭
              </span>
            )}
          </>
        }
      />

      <Panel className="signal-glow flex flex-col gap-4 overflow-hidden p-5 sm:flex-row sm:items-center sm:justify-between sm:p-6">
        <div className="flex items-center gap-4">
          <div className="flex h-11 w-11 items-center justify-center rounded-2xl border border-signal-cyan/20 bg-signal-cyan/10 text-cyan-200">
            <Server className="h-5 w-5" />
          </div>
          <div>
            <div className="eyebrow">分发地址</div>
            <div className="mt-1 flex flex-wrap items-center gap-2">
              <span className="font-mono text-sm text-white/90">{origin}</span>
              <Badge tone={distributionEnabled ? "mint" : "neutral"}>
                <Globe2 className="h-3 w-3" /> {distributionEnabled ? "无需登录" : "已关闭"}
              </Badge>
            </div>
          </div>
        </div>
        <div className="flex items-center gap-2 text-xs text-white/52">
          <Clock3 className="h-3.5 w-3.5" />
          实时读取频道与线路状态 · 缓存 30 秒
        </div>
      </Panel>

      <Panel className="mt-5 p-5 sm:p-6">
        <div className="flex items-start gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-2xl border border-signal-amber/20 bg-signal-amber/10 text-amber-200">
            <ShieldCheck className="h-4 w-4" />
          </div>
          <div>
            <div className="eyebrow">分发开关</div>
            <h2 className="mt-1.5 font-display text-[21px] font-semibold tracking-[-0.04em] text-white">
              直播分发
            </h2>
            <p className="mt-1 max-w-3xl text-sm leading-6 text-white/58">
              开启后，播放器可通过订阅地址获取直播列表。
            </p>
          </div>
        </div>
        <div className="mt-5">
          <div className="rounded-2xl border border-white/[0.06] bg-white/[0.02] p-4">
            <div className="flex items-start justify-between gap-3">
              <div>
                <div className="flex items-center gap-2 text-sm font-medium text-white/86">
                  <Globe2 className="h-3.5 w-3.5 text-cyan-200/80" />
                  TXT / M3U
                </div>
                <p className="mt-1 text-xs leading-5 text-white/58">
                  <code className="font-mono text-white/70">/api/live/txt</code> 与{' '}
                  <code className="font-mono text-white/70">/api/live/m3u</code>，无需登录。
                  关闭后，播放器将无法获取列表。
                </p>
              </div>
              <Toggle
                checked={distributionEnabled}
                onChange={(value) =>
                  toggleDistribution.mutate({ live_plain_enabled: value })
                }
                disabled={toggleDistribution.isPending || settingsQuery.isLoading}
                title={distributionEnabled ? '关闭直播分发' : '启用直播分发'}
              />
            </div>
            <div className="mt-4 flex items-center gap-2">
              <Badge tone={distributionEnabled ? 'mint' : 'rose'}>
                {distributionEnabled ? '已启用' : '已关闭'}
              </Badge>
              <span className="text-xs text-white/42">
                状态写入系统设置
              </span>
            </div>
          </div>

        </div>
      </Panel>

      <Panel className="mt-5 p-5 sm:p-6">
        <div className="flex flex-col gap-5 lg:flex-row lg:items-start lg:justify-between">
          <div className="flex items-start gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-2xl border border-signal-violet/20 bg-signal-violet/10 text-violet-200">
              <ListChecks className="h-4 w-4" />
            </div>
            <div>
              <div className="eyebrow">分发选项</div>
              <h2 className="mt-1.5 font-display text-[21px] font-semibold tracking-[-0.04em] text-white">
                TXT / M3U 输出控制
              </h2>
              <p className="mt-1 max-w-2xl text-sm leading-6 text-white/58">
                按线路状态、分组和 TXT 格式选项生成订阅地址。
              </p>
            </div>
          </div>
        </div>

        <div className="mt-6 grid gap-4 lg:grid-cols-3">
          <div className="rounded-2xl border border-white/[0.06] bg-white/[0.02] p-4">
            <div className="flex items-start justify-between gap-3">
              <div>
                <div className="text-sm font-medium text-white/86">仅分发可用线路</div>
                <p className="mt-1 text-xs leading-5 text-white/58">
                  开启时只输出最近一次检测可用的线路。关闭时输出可分发频道下的全部已启用线路，包括失效或尚未检测的线路。
                </p>
              </div>
              <Toggle checked={onlyAlive} onChange={setOnlyAlive} />
            </div>
            <div className="mt-4 flex items-center gap-2 text-xs text-white/58">
              <Badge tone={onlyAlive ? 'mint' : 'amber'}>
                {onlyAlive ? '仅可用线路' : '全部已启用线路'}
              </Badge>
            </div>
          </div>

          <div className="rounded-2xl border border-white/[0.06] bg-white/[0.02] p-4">
            <div className="flex items-start justify-between gap-3">
              <div>
                <div className="text-sm font-medium text-white/86">按分组筛选</div>
                <p className="mt-1 text-xs leading-5 text-white/58">
                  只分发指定分组；不选择时输出全部分组与未分组频道。
                </p>
              </div>
            </div>
            <select
              className="field mt-4"
              value={groupId}
              onChange={(event) => setGroupId(event.target.value)}
            >
              <option value="" className="bg-ink-850">
                全部分组
              </option>
              {(groups.data?.items || []).map((group) => (
                <option key={group.id} value={group.id} className="bg-ink-850">
                  {group.name}
                </option>
              ))}
            </select>
          </div>

          <div className="rounded-2xl border border-white/[0.06] bg-white/[0.02] p-4">
            <div className="flex items-start justify-between gap-3">
              <div>
                <div className="text-sm font-medium text-white/86">TXT 分组标记</div>
                <p className="mt-1 text-xs leading-5 text-white/58">
                  开启后每段输出 `分组名,#genre#`；兼容支持该标记的播放器，M3U 不受影响。
                </p>
              </div>
              <Toggle checked={grouped} onChange={setGrouped} />
            </div>
            <div className="mt-4 flex items-center gap-2 text-xs text-white/58">
              <Badge tone={grouped ? 'violet' : 'neutral'}>
                {grouped ? 'TXT 含分组标记' : 'TXT 纯列表'}
              </Badge>
            </div>
          </div>
        </div>
      </Panel>

      <div className="mt-5 grid gap-5 xl:grid-cols-2 xl:items-stretch">
        <PlaylistCard
          icon={<FileText className="h-5 w-5" />}
          tone="violet"
          title="TXT 直播源"
          label="纯文本"
          description="每行 `频道名,URL`。同一频道有多条线路时按线路顺序输出多条记录；TXT 不携带台标。"
          url={txtUrl}
          onCopy={copy}
          onPreview={() => test.mutate('txt')}
          previewing={test.isPending && test.variables === 'txt'}
          disabled={!distributionEnabled}
        />
        <PlaylistCard
          icon={<FileCode2 className="h-5 w-5" />}
          tone="cyan"
          title="M3U 播放列表"
          label="含台标"
          description="标准 `#EXTM3U`。使用 group-title 保留分组，在频道配置了台标时写入 tvg-logo；适合 TVBox、DIYP / 百川、酷9 等客户端。"
          url={m3uUrl}
          onCopy={copy}
          onPreview={() => test.mutate('m3u')}
          previewing={test.isPending && test.variables === 'm3u'}
          disabled={!distributionEnabled}
        />
      </div>

      <div className="mt-5 grid gap-5 xl:grid-cols-2 xl:items-start">
        <Panel className="flex h-full flex-col overflow-hidden">
          <div className="flex items-center justify-between border-b border-white/[0.06] p-5">
            <div>
              <div className="eyebrow">在线测试</div>
              <h2 className="mt-1.5 font-display text-[21px] font-semibold tracking-[-0.04em] text-white">
                输出预览
              </h2>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                className="btn-ghost px-3 py-2"
                disabled={test.isPending || !distributionEnabled}
                onClick={() => test.mutate('txt')}
              >
                {test.isPending && test.variables === 'txt' ? (
                  <Spinner />
                ) : (
                  <Play className="h-3.5 w-3.5" />
                )}
                预览 TXT
              </button>
              <button
                type="button"
                className="btn-ghost px-3 py-2"
                disabled={test.isPending || !distributionEnabled}
                onClick={() => test.mutate('m3u')}
              >
                {test.isPending && test.variables === 'm3u' ? (
                  <Spinner />
                ) : (
                  <Play className="h-3.5 w-3.5" />
                )}
                预览 M3U
              </button>
            </div>
          </div>
          <div className="relative overflow-hidden rounded-b-2xl bg-[#07090d]">
            <div className="flex items-center justify-between border-b border-white/[0.05] px-4 py-2.5">
              <div className="flex items-center gap-2 text-xs text-white/52">
                <Code2 className="h-3.5 w-3.5" />
                响应预览
              </div>
              <span className="mono text-xs uppercase text-white/36">
                {previewFormat ? (previewFormat === 'txt' ? 'TXT' : 'M3U') : '—'}
              </span>
            </div>
            {preview === null ? (
              <div className="flex h-[260px] items-center justify-center px-6 text-center text-xs leading-6 text-white/45">
                点击预览按钮，这里会显示实际输出内容。
              </div>
            ) : (
              <pre className="log-scroll h-[260px] overflow-auto whitespace-pre-wrap break-words px-4 py-3 font-mono text-xs leading-5 text-white/78">
                {preview}
              </pre>
            )}
          </div>
        </Panel>

        <Panel className="flex h-full flex-col p-5 sm:p-6">
          <div className="eyebrow">接入提示</div>
          <h2 className="mt-2 font-display text-[22px] font-semibold tracking-[-0.04em] text-white">
            分发说明
          </h2>
          <div className="mt-5 space-y-4">
            <Note
              icon={<FileText className="h-4 w-4" />}
              title="TXT"
              text="每条线路占一行，格式为「频道名,线路地址」。开启分组标记时输出「分组名,#genre#」段头；是否支持由播放器决定。"
              accent="violet"
            />
            <Note
              icon={<FileCode2 className="h-4 w-4" />}
              title="M3U"
              text="包含 tvg-id、tvg-name、group-title 与可选的 tvg-logo。频道未配置台标时不会写入 tvg-logo。"
              accent="cyan"
            />
            <Note
              icon={<Share2 className="h-4 w-4" />}
              title="自动禁用"
              text="频道所有启用线路失效时自动暂时禁用；分组内所有频道均失效时分组自动暂时禁用。重新出现可用线路后自动恢复。"
              accent="amber"
            />
            <Note
              icon={<Link2 className="h-4 w-4" />}
              title="多线路"
              text="同一频道的线路按设置顺序输出。仅分发可用线路时，以每条线路的最近一次检测结果为准。"
              accent="violet"
            />
          </div>
          <div className="mt-auto rounded-2xl border border-white/[0.06] bg-white/[0.025] p-4 text-xs leading-5 text-white/58">
            台标直链与映射接口请到
            <Link to="/logos/distribution" className="mx-1 text-white/78 underline decoration-white/20 underline-offset-2 hover:text-white">
              台标分发
            </Link>
            查看；频道与线路管理在
            <Link to="/live" className="mx-1 text-white/78 underline decoration-white/20 underline-offset-2 hover:text-white">
              直播源管理
            </Link>
            。
          </div>
        </Panel>
      </div>
    </div>
  )
}

function PlaylistCard({
  icon,
  tone,
  title,
  label,
  description,
  url,
  onCopy,
  onPreview,
  previewing,
  disabled = false,
}: {
  icon: ReactNode
  tone: 'violet' | 'cyan'
  title: string
  label: string
  description: string
  url: string
  onCopy: (value: string, label: string) => Promise<void>
  onPreview: () => void
  previewing: boolean
  disabled?: boolean
}) {
  const toneClasses = {
    violet: 'border-signal-violet/20 bg-signal-violet/10 text-violet-200',
    cyan: 'border-signal-cyan/20 bg-signal-cyan/10 text-cyan-200',
  }
  return (
    <Panel
      className={clsx(
        'flex h-full flex-col p-5 transition duration-300 hover:border-white/[0.13] sm:p-6',
        disabled && 'opacity-55',
      )}
    >
      <div className="flex items-start justify-between gap-3">
        <div className={clsx('flex h-11 w-11 items-center justify-center rounded-2xl border', toneClasses[tone])}>
          {icon}
        </div>
        <Badge tone={disabled ? 'rose' : 'neutral'}>
          {disabled ? '直播分发已关闭' : label}
        </Badge>
      </div>
      <h2 className="mt-4 font-display text-[24px] font-semibold tracking-[-0.045em] text-white">
        {title}
      </h2>
      <p className="mt-2 min-h-[48px] text-xs leading-5 text-white/58">{description}</p>
      <div className="mt-5 flex items-center gap-2 rounded-xl border border-white/[0.06] bg-black/20 px-3 py-2.5">
        <span className="min-w-0 flex-1 truncate font-mono text-xs text-white/58" title={url}>
          {url.replace(/^https?:\/\//, '')}
        </span>
        <button
          type="button"
          className="text-white/45 transition hover:text-white/86"
          onClick={() => onCopy(url, `${title} 地址`)}
          title="复制地址"
          disabled={disabled}
        >
          <Copy className="h-3.5 w-3.5" />
        </button>
        {disabled ? (
          <span className="text-white/20" title="直播分发已关闭">
            <ExternalLink className="h-3.5 w-3.5" />
          </span>
        ) : (
          <a
            href={url}
            target="_blank"
            rel="noreferrer"
            className="text-white/45 transition hover:text-white/86"
            title="打开"
          >
            <ExternalLink className="h-3.5 w-3.5" />
          </a>
        )}
      </div>
      <div className="mt-4 flex items-center justify-end gap-2">
        <button
          type="button"
          className="btn-ghost"
          disabled={previewing || disabled}
          onClick={onPreview}
        >
          {previewing ? <Spinner /> : <Play className="h-3.5 w-3.5" />}
          预览
        </button>
        <button
          type="button"
          className="btn-signal"
          onClick={() => onCopy(url, `${title} 地址`)}
          disabled={disabled}
        >
          <Copy className="h-3.5 w-3.5" />
          复制地址
        </button>
      </div>
    </Panel>
  )
}

function Note({
  icon,
  title,
  text,
  accent,
}: {
  icon: ReactNode
  title: string
  text: string
  accent: 'violet' | 'cyan' | 'amber'
}) {
  const accentClass = {
    violet: 'text-violet-200 border-signal-violet/20 bg-signal-violet/[0.07]',
    cyan: 'text-cyan-200 border-signal-cyan/20 bg-signal-cyan/[0.07]',
    amber: 'text-amber-200 border-signal-amber/20 bg-signal-amber/[0.07]',
  }
  return (
    <div className="flex gap-3">
      <div className={clsx('flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border', accentClass[accent])}>
        {icon}
      </div>
      <div>
        <div className="text-xs font-medium text-white/83">{title}</div>
        <p className="mt-1 text-xs leading-5 text-white/52">{text}</p>
      </div>
    </div>
  )
}
