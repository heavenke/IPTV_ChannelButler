import { useQuery } from '@tanstack/react-query'
import {
  AlertTriangle,
  Braces,
  CheckCircle2,
  Code2,
  Copy,
  ExternalLink,
  FileCode2,
  Globe2,
  ImageDown,
  Images,
  Info,
  MonitorPlay,
  Search,
  Server,
  Smartphone,
  Tv2,
} from 'lucide-react'
import { useMemo, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'
import { clsx } from 'clsx'
import { Badge, Panel } from '../components/ui'
import { api } from '../lib/api'
import { distributionRoutes } from '../lib/distributionRoutes'
import { copyText } from '../lib/format'
import { DistributionToolbar } from './DistributionCenterPage'

export function LogoDistributionPage() {
  const origin = typeof window !== 'undefined' ? window.location.origin : ''
  const logos = useQuery({
    queryKey: ['logos', 'distribution-count'],
    queryFn: () => api.logos({ limit: 1 }),
  })
  const [testName, setTestName] = useState('CCTV1')
  const [testFailed, setTestFailed] = useState(false)

  const total = (logos.data?.preset_total ?? 0) + (logos.data?.custom_total ?? 0)
  const directBase = `${origin}/logo`
  const directExample = `${origin}/logo/CCTV1.png`
  const tvboxTemplate = `${origin}/logo/{name}.png`
  const ku9Mapping = `${origin}/logo/epg_data.json`
  const mappingUrl = `${origin}/api/logo/mapping.json`
  const simpleMapUrl = `${origin}/api/logo/map.json`
  const liveM3uUrl = `${origin}/api/live/m3u`
  const liveTxtUrl = `${origin}/api/live/txt`
  const testUrl = useMemo(
    () => `${origin}/logo/${encodeURIComponent(testName.trim())}.png`,
    [origin, testName],
  )

  const copy = async (value: string, label: string) => {
    await copyText(value)
    toast.success(`${label} 已复制`)
  }

  const tvboxConfig = `{
  "lives": [
    {
      "name": "频道管家直播",
      "type": 0,
      "url": "${liveTxtUrl}",
      "epg": "${origin}/api/epg/diyp?ch={name}&date={date}",
      "logo": "${tvboxTemplate}"
    }
  ]
}`

  return (
    <div>
      <DistributionToolbar
        actions={
          <>
            <Link to="/logos" className="btn-ghost">
              <Images className="h-3.5 w-3.5" />
              台标库
            </Link>
            <button
              type="button"
              className="btn-signal"
              onClick={() => copy(directBase, '台标直链前缀')}
            >
              <Copy className="h-3.5 w-3.5" />
              复制直链前缀
            </button>
          </>
        }
      />

      <Panel className="signal-glow flex flex-col gap-4 overflow-hidden p-5 sm:flex-row sm:items-center sm:justify-between sm:p-6">
        <div className="flex items-center gap-4">
          <div className="flex h-11 w-11 items-center justify-center rounded-2xl border border-signal-cyan/20 bg-signal-cyan/10 text-cyan-200">
            <ImageDown className="h-5 w-5" />
          </div>
          <div>
            <div className="eyebrow">分发地址</div>
            <div className="mt-1 flex flex-wrap items-center gap-2">
              <span className="font-mono text-sm text-white/90">{origin}</span>
              <Badge tone="mint">
                <Globe2 className="h-3 w-3" /> 无需登录
              </Badge>
              <Badge tone="violet">{total} 个台标</Badge>
            </div>
          </div>
        </div>
        <div className="flex items-center gap-2 text-xs text-white/52">
          <Server className="h-3.5 w-3.5" />
          图片缓存 24 小时 · 映射接口缓存 60 秒
        </div>
      </Panel>

      <div className="mt-5 grid gap-4 xl:grid-cols-3">
        <InterfaceCard
          icon={<ImageDown className="h-5 w-5" />}
          tone="violet"
          title="按频道名 PNG 直链"
          label="主接口"
          description="TVBox 的 logo 模板、M3U 的 tvg-logo 与自定义播放器可共用此地址。支持常见别名归一化（CCTV-1 / CCTV1、CCTV5+ 等）。"
          endpoint={`${directBase}/{name}.png`}
          example={directExample}
          onCopy={copy}
          openUrl={directExample}
        />
        <InterfaceCard
          icon={<Tv2 className="h-5 w-5" />}
          tone="cyan"
          title="TVBox 台标模板"
          label="lives[].logo"
          description="在 TVBox 直播配置的 lives[].logo 填入模板；{name} 会替换为频道显示名。也可直接使用 M3U 中的 tvg-logo。"
          endpoint={tvboxTemplate}
          example={`${origin}/logo/CCTV5%2B.png`}
          onCopy={copy}
        />
        <InterfaceCard
          icon={<Braces className="h-5 w-5" />}
          tone="amber"
          title="酷9 映射 JSON"
          label="epg_data.json"
          description="按酷9 本地 epg_data.json 结构输出 epgs[].epgid / logo / name（含频道别名），适合 TXT 源没有 M3U tvg-logo 的场景。"
          endpoint={ku9Mapping}
          example={ku9Mapping}
          onCopy={copy}
          openUrl={ku9Mapping}
        />
      </div>

      <div className="mt-5 grid gap-5 xl:grid-cols-2 xl:items-start">
        <Panel className="flex h-full flex-col overflow-hidden">
          <div className="border-b border-white/[0.06] p-5 sm:p-6">
            <div className="eyebrow">TVBox 示例</div>
            <h3 className="mt-2 font-display text-[22px] font-semibold tracking-[-0.04em] text-white">
              直播与台标配置
            </h3>
            <p className="mt-2 text-xs leading-5 text-white/58">
              TVBox 会按频道显示名替换 {"{name}"}。请让直播频道名与台标名尽量一致；本服务同时会尝试常见写法归一化。
            </p>
          </div>
          <div className="flex-1 bg-[#07090d] p-4 sm:p-5">
            <div className="mb-2 flex items-center justify-between">
              <div className="flex items-center gap-2 text-xs text-white/45">
                <Code2 className="h-3.5 w-3.5" />
                TVBox 直播配置片段
              </div>
              <button
                type="button"
                className="text-white/45 transition hover:text-white/86"
                onClick={() => copy(tvboxConfig, 'TVBox 配置')}
                title="复制配置"
              >
                <Copy className="h-3.5 w-3.5" />
              </button>
            </div>
            <pre className="log-scroll max-h-[310px] overflow-auto whitespace-pre-wrap break-words font-mono text-xs leading-5 text-white/78">
              {tvboxConfig}
            </pre>
          </div>
          <div className="border-t border-white/[0.06] p-4 text-xs leading-5 text-white/48">
            <span className="text-white/70">url</span> 也可以换成 M3U 地址；M3U 中的 tvg-logo 与 TVBox 的 logo 模板
            指向同一张台标。黑盒版 TVBox 只读内置 assets，服务端模板可能无效。
          </div>
        </Panel>

        <Panel className="flex h-full flex-col p-5 sm:p-6">
          <div className="eyebrow">在线测试</div>
          <h3 className="mt-2 font-display text-[22px] font-semibold tracking-[-0.04em] text-white">
            按频道名测试台标
          </h3>
          <p className="mt-2 text-xs leading-5 text-white/58">
            输入频道名或文件名，检查按名直链是否命中。例如 CCTV1、CCTV-1、CCTV5+、湖南卫视。
          </p>
          <div className="mt-4 flex gap-2">
            <div className="relative flex-1">
              <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-white/38" />
              <input
                className="field pl-10"
                value={testName}
                onChange={(event) => {
                  setTestName(event.target.value)
                  setTestFailed(false)
                }}
                placeholder="输入频道名"
              />
            </div>
          </div>
          <div className="mt-4 rounded-2xl border border-white/[0.06] bg-black/20 p-3">
            <div className="flex items-center justify-between gap-3">
              <span className="min-w-0 flex-1 truncate font-mono text-xs text-white/55" title={testUrl}>
                {testUrl.replace(/^https?:\/\//, '')}
              </span>
              <button
                type="button"
                className="text-white/45 transition hover:text-white/86"
                onClick={() => copy(testUrl, '台标地址')}
                title="复制地址"
              >
                <Copy className="h-3.5 w-3.5" />
              </button>
              <a
                href={testUrl}
                target="_blank"
                rel="noreferrer"
                className="text-white/45 transition hover:text-white/86"
                title="打开"
              >
                <ExternalLink className="h-3.5 w-3.5" />
              </a>
            </div>
            {testName.trim() && (
              <div className="mt-3 flex h-28 items-center justify-center overflow-hidden rounded-xl border border-white/[0.05] bg-white/[0.02]">
                {testFailed ? (
                  <div className="flex items-center gap-2 text-xs text-white/45">
                    <AlertTriangle className="h-4 w-4" />
                    未找到匹配台标
                  </div>
                ) : (
                  <img
                    key={testUrl}
                    src={testUrl}
                    alt={testName}
                    className="max-h-full max-w-full object-contain p-3"
                    onError={() => setTestFailed(true)}
                  />
                )}
              </div>
            )}
          </div>
          <div className="mt-5 space-y-1.5">
            <EndpointRow label="完整映射 JSON" value={mappingUrl} onCopy={copy} open />
            <EndpointRow label="简化映射 JSON" value={simpleMapUrl} onCopy={copy} open />
            <EndpointRow label="直播 M3U（含台标）" value={liveM3uUrl} onCopy={copy} open />
            <EndpointRow label="直播 TXT（无台标）" value={liveTxtUrl} onCopy={copy} open />
          </div>
        </Panel>
      </div>

      <div className="mt-5 grid gap-5 xl:grid-cols-2 xl:items-start">
        <Panel className="p-5 sm:p-6">
          <div className="eyebrow">兼容性</div>
          <h3 className="mt-2 font-display text-[22px] font-semibold tracking-[-0.04em] text-white">
            主流空壳 APP 接入说明
          </h3>
          <div className="mt-5 space-y-4">
            <Note
              icon={<Tv2 className="h-4 w-4" />}
              title="TVBox / FongMi / CatVod"
              text="在 lives[].logo 填入上方模板；{name} 会替换为频道显示名，大小写与别名需能匹配。也可使用 M3U 的 tvg-logo。标准分支支持；黑盒版通常不读服务端 logo。"
              accent="cyan"
            />
            <Note
              icon={<MonitorPlay className="h-4 w-4" />}
              title="极光聚合"
              text="支持标准 M3U、TXT 直播源，也兼容 TVBox 源。"
              accent="cyan"
            />
            <Note
              icon={<Smartphone className="h-4 w-4" />}
              title="酷9"
              text="M3U 直接使用 tvg-logo；使用 TXT 源时，将 epg_data.json 下载到 /酷9/logo/ 目录。酷9 对本地 JSON 图标的优先级通常高于 M3U logo。"
              accent="violet"
            />
            <Note
              icon={<FileCode2 className="h-4 w-4" />}
              title="TiviMate / Kodi / 标准 M3U"
              text="读取 M3U 中的 tvg-logo 即可；也可用完整映射 JSON 自行按频道名取图。"
              accent="amber"
            />
          </div>
        </Panel>

        <Panel className="p-5 sm:p-6">
          <div className="eyebrow">已知限制</div>
          <h3 className="mt-2 font-display text-[22px] font-semibold tracking-[-0.04em] text-white">
            兼容边界
          </h3>
          <div className="mt-5 space-y-4">
            <Note
              icon={<AlertTriangle className="h-4 w-4" />}
              title="DIYP / 百川"
              text="原版 DIYP / 百川没有可用的远程台标 URL 配置，TXT 也不携带台标。它们通常依赖本地 BenchMark 台标包或内置 assets；本服务提供 PNG 直链与映射 JSON，但不承诺这两款 APP 自动显示远程台标。"
              accent="amber"
            />
            <Note
              icon={<Info className="h-4 w-4" />}
              title="小薇直播 / 超级ITV / 电视家"
              text="这些 APP 的自定义源主要是平坦 TXT（频道名,地址），未发现通用台标 URL 配置。可关闭 TXT 分组标记后使用；台标建议使用支持 M3U tvg-logo 的播放器。"
              accent="amber"
            />
            <Note
              icon={<CheckCircle2 className="h-4 w-4" />}
              title="推荐组合"
              text="TVBox 用 TXT/M3U + logo 模板；酷9 用 M3U tvg-logo 或 epg_data.json；其它支持 M3U 的播放器直接用 tvg-logo。所有台标 URL 都使用当前访问域名，请确认客户端可访问。"
              accent="violet"
            />
          </div>
          <div className="mt-5 rounded-2xl border border-white/[0.06] bg-white/[0.025] p-4 text-xs leading-5 text-white/58">
            台标直链支持 `.png` 后缀与无后缀两种写法；M3U 与映射接口会统一使用 `.png` 并做 URL 编码。
            <Link to={distributionRoutes.live} className="ml-1 text-white/78 underline decoration-white/20 underline-offset-2 hover:text-white">
              查看直播分发
            </Link>
            。
          </div>
        </Panel>
      </div>
    </div>
  )
}

function InterfaceCard({
  icon,
  tone,
  title,
  label,
  description,
  endpoint,
  example,
  onCopy,
  openUrl,
}: {
  icon: ReactNode
  tone: 'violet' | 'cyan' | 'amber'
  title: string
  label: string
  description: string
  endpoint: string
  example: string
  onCopy: (value: string, label: string) => Promise<void>
  openUrl?: string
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
      <h3 className="mt-4 font-display text-[22px] font-semibold tracking-[-0.045em] text-white">
        {title}
      </h3>
      <p className="mt-2 min-h-[64px] text-xs leading-5 text-white/58">{description}</p>
      <div className="mt-4 space-y-2">
        <div className="flex items-center gap-2 rounded-xl border border-white/[0.06] bg-black/20 px-3 py-2.5">
          <span className="shrink-0 text-xs font-medium tracking-[0.04em] text-white/42">接口</span>
          <span className="min-w-0 flex-1 truncate font-mono text-xs text-white/65" title={endpoint}>
            {endpoint.replace(/^https?:\/\//, '')}
          </span>
          <button
            type="button"
            className="text-white/45 transition hover:text-white/86"
            onClick={() => onCopy(endpoint, `${title} 接口`)}
            title="复制接口"
          >
            <Copy className="h-3.5 w-3.5" />
          </button>
          {openUrl && (
            <a
              href={openUrl}
              target="_blank"
              rel="noreferrer"
              className="text-white/45 transition hover:text-white/86"
              title="打开"
            >
              <ExternalLink className="h-3.5 w-3.5" />
            </a>
          )}
        </div>
        <div className="flex items-center gap-2 rounded-xl border border-white/[0.06] bg-black/20 px-3 py-2.5">
          <span className="shrink-0 text-xs font-medium tracking-[0.04em] text-white/42">示例</span>
          <span className="min-w-0 flex-1 truncate font-mono text-xs text-white/48" title={example}>
            {example.replace(/^https?:\/\//, '')}
          </span>
          <button
            type="button"
            className="text-white/45 transition hover:text-white/86"
            onClick={() => onCopy(example, `${title} 示例`)}
            title="复制示例"
          >
            <Copy className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    </Panel>
  )
}

function EndpointRow({
  label,
  value,
  onCopy,
  open = false,
}: {
  label: string
  value: string
  onCopy: (value: string, label: string) => Promise<void>
  open?: boolean
}) {
  return (
    <div className="flex items-center gap-2 rounded-xl border border-white/[0.06] bg-black/20 px-3 py-2.5">
      <span className="shrink-0 text-xs font-medium tracking-[0.04em] text-white/42">{label}</span>
      <span className="min-w-0 flex-1 truncate font-mono text-xs text-white/58" title={value}>
        {value.replace(/^https?:\/\//, '')}
      </span>
      <button
        type="button"
        className="text-white/45 transition hover:text-white/86"
        onClick={() => onCopy(value, label)}
        title="复制地址"
      >
        <Copy className="h-3.5 w-3.5" />
      </button>
      {open && (
        <a
          href={value}
          target="_blank"
          rel="noreferrer"
          className="text-white/45 transition hover:text-white/86"
          title="打开"
        >
          <ExternalLink className="h-3.5 w-3.5" />
        </a>
      )}
    </div>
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
