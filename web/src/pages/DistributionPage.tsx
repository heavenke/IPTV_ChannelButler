import { useMutation, useQuery } from '@tanstack/react-query'
import {
  Braces,
  Clock3,
  Code2,
  Copy,
  ExternalLink,
  FileCode2,
  Globe2,
  Link2,
  Play,
  RadioTower,
  Server,
  Tv2,
} from 'lucide-react'
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'
import { clsx } from 'clsx'
import { Badge, Panel, Spinner } from '../components/ui'
import { api } from '../lib/api'
import { channelLibraryPath } from '../lib/channelLibraryRoutes'
import { copyText, localDateInput } from '../lib/format'
import { DistributionToolbar } from './DistributionCenterPage'

type Format = 'diyp' | 'tvbox' | 'xmltv'

export function DistributionPage() {
  const origin = typeof window !== 'undefined' ? window.location.origin : ''
  const channels = useQuery({ queryKey: ['channels', 'all'], queryFn: () => api.channels({ limit: 2000, with_programmes: true }) })
  const [channelName, setChannelName] = useState('')
  const [date, setDate] = useState(localDateInput())
  const [format, setFormat] = useState<Format>('diyp')
  const [preview, setPreview] = useState<string | null>(null)

  useEffect(() => {
    if (!channelName && channels.data?.items.length) {
      const preferred = channels.data.items.find((item) => item.name === 'CCTV-1 综合') || channels.data.items[0]
      setChannelName(preferred.name)
    }
  }, [channels.data, channelName])

  const xmltvUrl = `${origin}/api/epg/xmltv.xml`
  const xmltvGzUrl = `${origin}/api/epg/xmltv.xml.gz`
  const diypTemplate = `${origin}/api/epg/diyp?ch={name}&date={date}`
  const tvboxTemplate = `${origin}/api/epg/tvbox?ch={name}&date={date}`

  const sampleUrl = useMemo(() => {
    const base = format === 'tvbox' ? `${origin}/api/epg/tvbox` : format === 'diyp' ? `${origin}/api/epg/diyp` : `${origin}/api/epg/xmltv.xml`
    if (format === 'xmltv') return base
    return `${base}?ch=${encodeURIComponent(channelName)}&date=${date}`
  }, [channelName, date, format, origin])

  const test = useMutation({
    mutationFn: async () => {
      const response = await fetch(sampleUrl)
      const text = await response.text()
      if (!response.ok) throw new Error(`HTTP ${response.status}`)
      return text
    },
    onSuccess: (text) => {
      setPreview(text.length > 12000 ? `${text.slice(0, 12000)}\n\n… 预览已截断，完整内容请通过地址访问` : text)
    },
    onError: (error: Error) => {
      setPreview(null)
      toast.error(`测试失败：${error.message}`)
    },
  })

  const copy = async (value: string, label: string) => {
    await copyText(value)
    toast.success(`${label} 已复制`)
  }

  return (
    <div>
      <DistributionToolbar />

      <Panel className="signal-glow flex flex-col gap-4 overflow-hidden p-5 sm:flex-row sm:items-center sm:justify-between sm:p-6">
        <div className="flex items-center gap-4">
          <div className="flex h-11 w-11 items-center justify-center rounded-2xl border border-signal-cyan/20 bg-signal-cyan/10 text-cyan-200">
            <Server className="h-5 w-5" />
          </div>
          <div>
            <div className="eyebrow">分发地址</div>
            <div className="mt-1 flex flex-wrap items-center gap-2">
              <span className="font-mono text-sm text-white/90">{origin}</span>
              <Badge tone="mint">
                <Globe2 className="h-3 w-3" /> 无需登录
              </Badge>
            </div>
          </div>
        </div>
        <div className="flex items-center gap-2 text-xs text-white/52">
          <RadioTower className="h-3.5 w-3.5" />
          数据与采集任务实时同步 · 缓存 30 秒
        </div>
      </Panel>

      <div className="mt-5 grid gap-5 xl:grid-cols-3">
        <FormatCard
          icon={<FileCode2 className="h-5 w-5" />}
          tone="violet"
          title="XMLTV"
          label="标准格式"
          description="标准 XMLTV 文档，包含频道与节目信息。提供 UTF-8 明文和 GZIP 两种形式。"
          endpoints={[
            { label: 'XML 文件', value: xmltvUrl, open: true },
            { label: 'GZIP 压缩', value: xmltvGzUrl, open: true },
          ]}
          onCopy={copy}
        />
        <FormatCard
          icon={<Braces className="h-5 w-5" />}
          tone="cyan"
          title="DIYP"
          label="JSON 查询"
          description="按频道和日期查询的 DIYP 节目单接口，返回 channel_name、date 与 epg_data 数组。"
          endpoints={[{ label: '接口模板', value: diypTemplate }]}
          onCopy={copy}
        />
        <FormatCard
          icon={<Tv2 className="h-5 w-5" />}
          tone="amber"
          title="TVBox"
          label="兼容 DIYP"
          description="面向 TVBox / FongMi / CatVod 系列的兼容接口，保留 epg_data，并补充 code、msg 与 data 字段。"
          endpoints={[{ label: '接口模板', value: tvboxTemplate }]}
          onCopy={copy}
        />
      </div>

      <div className="mt-5 grid gap-5 xl:grid-cols-2 xl:items-stretch">
        <Panel className="flex h-full flex-col overflow-hidden">
          <div className="border-b border-white/[0.06] p-5 sm:p-6">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <div className="eyebrow">在线测试</div>
                <h3 className="mt-2 font-display text-[22px] font-semibold tracking-[-0.04em] text-white">
                  接口测试
                </h3>
              </div>
              <div className="flex rounded-xl border border-white/[0.07] bg-black/20 p-1">
                {(['diyp', 'tvbox', 'xmltv'] as const).map((item) => (
                  <button
                    key={item}
                    type="button"
                    onClick={() => {
                      setFormat(item)
                      setPreview(null)
                    }}
                    className={clsx(
                      'rounded-lg px-3 py-1.5 text-xs font-medium uppercase tracking-wider transition',
                      format === item ? 'bg-white/[0.1] text-white' : 'text-white/52 hover:text-white/80',
                    )}
                  >
                    {item === 'tvbox' ? 'TVBox' : item.toUpperCase()}
                  </button>
                ))}
              </div>
            </div>
          </div>
          <div className="space-y-4 p-5 sm:p-6">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
              <div className="flex-1">
                <label className="field-label">频道名</label>
                <select
                  className="field"
                  value={channelName}
                  onChange={(event) => setChannelName(event.target.value)}
                >
                  {(channels.data?.items || []).map((channel) => (
                    <option key={channel.id} value={channel.name} className="bg-ink-850">
                      {channel.name}
                    </option>
                  ))}
                </select>
              </div>
              <div className="w-full sm:w-[168px]">
                <label className="field-label">日期</label>
                <input
                  type="date"
                  value={date}
                  onChange={(event) => setDate(event.target.value)}
                  className="field font-mono text-xs [color-scheme:dark]"
                />
              </div>
              <button
                type="button"
                className="btn-signal h-[42px]"
                disabled={test.isPending || (format !== 'xmltv' && !channelName)}
                onClick={() => test.mutate()}
              >
                {test.isPending ? <Spinner /> : <Play className="h-3.5 w-3.5" />}
                发送测试
              </button>
            </div>
            <div className="flex items-center gap-2 rounded-xl border border-white/[0.06] bg-black/20 px-3 py-2.5">
              <Link2 className="h-3.5 w-3.5 shrink-0 text-white/45" />
              <span className="min-w-0 flex-1 truncate font-mono text-xs text-white/65">{sampleUrl}</span>
              <button
                type="button"
                className="text-white/45 transition hover:text-white/86"
                onClick={() => copy(sampleUrl, '测试地址')}
                title="复制测试地址"
              >
                <Copy className="h-3.5 w-3.5" />
              </button>
            </div>
            <div className="relative overflow-hidden rounded-2xl border border-white/[0.06] bg-[#07090d]">
              <div className="flex items-center justify-between border-b border-white/[0.05] px-4 py-2.5">
                <div className="flex items-center gap-2 text-xs text-white/52">
                  <Code2 className="h-3.5 w-3.5" />
                  响应预览
                </div>
                <span className="mono text-xs uppercase text-white/36">
                  {format === 'xmltv' ? 'XMLTV' : 'JSON'}
                </span>
              </div>
              {preview === null ? (
                <div className="flex h-[200px] items-center justify-center px-6 text-center text-xs leading-6 text-white/45">
                  选择频道和日期后发送测试请求，这里会显示实际响应内容。
                </div>
              ) : (
                <pre className="log-scroll h-[200px] overflow-auto whitespace-pre-wrap break-words px-4 py-3 font-mono text-xs leading-5 text-white/78">
                  {preview}
                </pre>
              )}
            </div>
          </div>
        </Panel>

        <Panel className="flex h-full flex-col p-5 sm:p-6">
          <div className="eyebrow">接入提示</div>
          <h3 className="mt-2 font-display text-[22px] font-semibold tracking-[-0.04em] text-white">
            接入说明
          </h3>
          <div className="mt-5 space-y-4">
            <Note
              icon={<FileCode2 className="h-4 w-4" />}
              title="XMLTV"
              text="将 XMLTV 地址填入 tvheadend、xTeVe、Threadfin、TiviMate 等客户端的 EPG 地址。GZIP 地址适合带宽有限或定时拉取的场景。"
              accent="violet"
            />
            <Note
              icon={<Braces className="h-4 w-4" />}
              title="DIYP"
              text="参数 ch 传入频道名，date 传入 YYYY-MM-DD；省略 date 时默认今天。频道名支持显示名、XMLTV ID 与节目源频道 ID。"
              accent="cyan"
            />
            <Note
              icon={<Tv2 className="h-4 w-4" />}
              title="TVBox"
              text="与 DIYP 的 epg_data 字段一致，并附带 code、msg、data 兼容字段。频道名请与 TVBox 频道列表保持一致。"
              accent="amber"
            />
            <Note
              icon={<Clock3 className="h-4 w-4" />}
              title="时间"
              text="所有分发时间均按北京时间（UTC+8）输出，XMLTV 中会带上 +0800 时区偏移。"
              accent="violet"
            />
          </div>
          <div className="mt-auto rounded-2xl border border-white/[0.06] bg-white/[0.025] p-4 pt-4 text-xs leading-5 text-white/58">
            想确认频道对应的 XMLTV ID，可以到
            <Link to={channelLibraryPath} className="mx-1 text-white/78 underline decoration-white/20 underline-offset-2 hover:text-white">
              频道库
            </Link>
            查看。分享地址时，请确保客户端能访问当前服务的 IP 和端口。
          </div>
        </Panel>
      </div>
    </div>
  )
}

function FormatCard({
  icon,
  tone,
  title,
  label,
  description,
  endpoints,
  onCopy,
}: {
  icon: ReactNode
  tone: 'violet' | 'cyan' | 'amber'
  title: string
  label: string
  description: string
  endpoints: Array<{ label: string; value: string; open?: boolean }>
  onCopy: (value: string, label: string) => Promise<void>
}) {
  const toneClasses = {
    violet: 'border-signal-violet/20 bg-signal-violet/10 text-violet-200',
    cyan: 'border-signal-cyan/20 bg-signal-cyan/10 text-cyan-200',
    amber: 'border-signal-amber/20 bg-signal-amber/10 text-amber-200',
  }
  return (
    <Panel className="flex h-full flex-col p-5 transition duration-300 hover:border-white/[0.13]">
      <div className="flex items-start justify-between gap-3">
        <div className={clsx('flex h-11 w-11 items-center justify-center rounded-2xl border', toneClasses[tone])}>
          {icon}
        </div>
        <Badge>{label}</Badge>
      </div>
      <h3 className="mt-4 font-display text-[24px] font-semibold tracking-[-0.045em] text-white">{title}</h3>
      <p className="mt-2 min-h-[48px] text-xs leading-5 text-white/58">{description}</p>
      <div className="mt-5 space-y-2">
        {endpoints.map((endpoint) => (
          <div key={endpoint.label} className="flex items-center gap-2 rounded-xl border border-white/[0.06] bg-black/20 px-3 py-2.5">
            <span className="shrink-0 text-xs font-medium tracking-[0.04em] text-white/45">
              {endpoint.label}
            </span>
            <span className="min-w-0 flex-1 truncate font-mono text-xs text-white/58" title={endpoint.value}>
              {endpoint.value.replace(/^https?:\/\//, '')}
            </span>
            <button
              type="button"
              className="text-white/45 transition hover:text-white/86"
              onClick={() => onCopy(endpoint.value, `${title} ${endpoint.label}`)}
              title="复制地址"
            >
              <Copy className="h-3.5 w-3.5" />
            </button>
            {endpoint.open && (
              <a
                href={endpoint.value}
                target="_blank"
                rel="noreferrer"
                className="text-white/45 transition hover:text-white/86"
                title="打开"
              >
                <ExternalLink className="h-3.5 w-3.5" />
              </a>
            )}
          </div>
        ))}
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
