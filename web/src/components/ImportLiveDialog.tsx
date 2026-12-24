import { useMutation, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  CheckCircle2,
  FileCode2,
  FileText,
  Info,
  ListChecks,
  RefreshCw,
  Terminal,
  Upload,
  XCircle,
} from 'lucide-react'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { toast } from 'sonner'
import { clsx } from 'clsx'
import { Badge, Modal, Spinner } from './ui'
import { api } from '../lib/api'
import type { LiveImportEvent, LiveImportResult } from '../lib/types'

const MAX_FILE_BYTES = 5 * 1024 * 1024

type Phase = 'form' | 'running' | 'result' | 'error'
type LogTone = 'info' | 'warning' | 'success' | 'error'

interface ImportLogLine {
  id: number
  tone: LogTone
  group?: string | null
  name: string
  action?: string
  detail: string
  url?: string
}

const KIND_LABELS: Record<string, string> = {
  direct: '直连',
  hls: 'HLS',
  http_error: 'HTTP 错误',
  timeout: '超时',
  network: '网络错误',
  invalid: '内容无效',
  unsupported: '不支持',
  error: '检测异常',
}

export function ImportLiveDialog({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient()
  const [mode, setMode] = useState<'file' | 'text'>('file')
  const [file, setFile] = useState<File | null>(null)
  const [text, setText] = useState('')
  const [defaultGroup, setDefaultGroup] = useState('')
  const [phase, setPhase] = useState<Phase>('form')
  const [logs, setLogs] = useState<ImportLogLine[]>([])
  const [format, setFormat] = useState('')
  const [progress, setProgress] = useState(0)
  const [total, setTotal] = useState(0)
  const [result, setResult] = useState<LiveImportResult | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [pollWarning, setPollWarning] = useState(false)
  const nextLogId = useRef(0)
  const pendingLogs = useRef<ImportLogLine[]>([])
  const pendingProgress = useRef<number | null>(null)
  const flushTimer = useRef<number | null>(null)

  const flushPending = () => {
    if (flushTimer.current !== null) {
      window.clearTimeout(flushTimer.current)
      flushTimer.current = null
    }
    if (pendingLogs.current.length > 0) {
      const batch = pendingLogs.current
      pendingLogs.current = []
      setLogs((prev) => [...prev, ...batch])
    }
    if (pendingProgress.current !== null) {
      setProgress(pendingProgress.current)
      pendingProgress.current = null
    }
  }

  const scheduleFlush = () => {
    if (flushTimer.current !== null) return
    flushTimer.current = window.setTimeout(flushPending, 80)
  }

  const appendLog = (line: Omit<ImportLogLine, 'id'>) => {
    const id = nextLogId.current++
    pendingLogs.current.push({ id, ...line })
    scheduleFlush()
  }

  useEffect(
    () => () => {
      if (flushTimer.current !== null) window.clearTimeout(flushTimer.current)
    },
    [],
  )

  const handleEvent = (event: LiveImportEvent) => {
    if (event.type === 'start') {
      setFormat(event.format)
      setTotal(event.unique_entries)
      setProgress(0)
      appendLog({
        tone: 'info',
        name: '解析完成',
        detail: `${event.format.toUpperCase()} · ${event.entries} 条线路 · 去重后 ${event.unique_entries} 条 · ${event.unique_urls} 个唯一地址`,
      })
      for (const warning of event.warnings) {
        appendLog({ tone: 'warning', name: '解析提示', detail: warning })
      }
      return
    }
    if (event.type === 'line') {
      pendingProgress.current = event.progress
      const kind = KIND_LABELS[event.kind || ''] || event.kind || '未知类型'
      if (event.action === 'failed') {
        appendLog({
          tone: 'error',
          group: event.group,
          name: event.name,
          action: '失败',
          detail: event.error || '直播源不可用',
          url: event.url,
        })
      } else if (event.action === 'duplicate') {
        appendLog({
          tone: 'warning',
          group: event.group,
          name: event.name,
          action: '重复线路',
          detail: `存活 · ${kind} · ${event.latency_ms}ms · 已跳过`,
          url: event.url,
        })
      } else {
        appendLog({
          tone: 'success',
          group: event.group,
          name: event.name,
          action: event.action === 'created' ? '新建频道' : '合入频道',
          detail: `存活 · ${kind} · ${event.latency_ms}ms`,
          url: event.url,
        })
      }
    }
  }

  const buildPayload = () => {
    if (mode === 'file') {
      if (!file) throw new Error('请选择 TXT 或 M3U 文件')
      if (file.size > MAX_FILE_BYTES) throw new Error('导入文件不能超过 5 MB')
      return { file, defaultGroup }
    }
    if (!text.trim()) throw new Error('请粘贴 TXT 或 M3U 内容')
    if (new TextEncoder().encode(text).length > MAX_FILE_BYTES) {
      throw new Error('粘贴内容不能超过 5 MB')
    }
    return { text, defaultGroup }
  }

  const importMutation = useMutation({
    mutationFn: async () => {
      const payload = buildPayload()
      const started = await api.startLiveImport(payload)
      let after = 0
      let failures = 0
      while (true) {
        await new Promise((resolve) => window.setTimeout(resolve, 350))
        let snapshot
        try {
          snapshot = await api.liveImportJob(started.id, after)
        } catch {
          failures += 1
          setPollWarning(true)
          if (failures >= 20) {
            throw new Error(
              '无法获取导入进度，后台任务可能仍在运行；请稍后刷新频道列表查看结果',
            )
          }
          await new Promise((resolve) =>
            window.setTimeout(resolve, Math.min(2000, failures * 400)),
          )
          continue
        }
        failures = 0
        setPollWarning(false)
        for (const event of snapshot.events) handleEvent(event)
        after = snapshot.next
        if (snapshot.status === 'done') {
          if (!snapshot.result) throw new Error('导入结束但未返回结果')
          return snapshot.result
        }
        if (snapshot.status === 'error') {
          throw new Error(snapshot.error || '导入失败')
        }
      }
    },
    onSuccess: (data) => {
      flushPending()
      setPollWarning(false)
      setResult(data)
      setPhase('result')
      queryClient.invalidateQueries({ queryKey: ['live-groups'] })
      queryClient.invalidateQueries({ queryKey: ['live-channels'] })
      queryClient.invalidateQueries({ queryKey: ['dashboard'] })
      queryClient.invalidateQueries({ queryKey: ['settings'] })
      queryClient.invalidateQueries({ queryKey: ['tasks'] })
      toast.success(
        `导入完成 · 新增 ${data.channels_created} 个频道 · 合入 ${data.channels_merged} 个频道`,
      )
    },
    onError: (err: Error) => {
      setPollWarning(false)
      setError(err.message)
      setPhase('error')
      appendLog({ tone: 'error', name: '导入中断', detail: err.message })
      flushPending()
      toast.error(err.message)
    },
  })

  const close = () => {
    if (phase !== 'running') onClose()
  }

  const submit = (event: FormEvent) => {
    event.preventDefault()
    try {
      buildPayload()
    } catch (err) {
      toast.error((err as Error).message)
      return
    }
    setLogs([])
    pendingLogs.current = []
    pendingProgress.current = null
    if (flushTimer.current !== null) {
      window.clearTimeout(flushTimer.current)
      flushTimer.current = null
    }
    setResult(null)
    setError(null)
    setPollWarning(false)
    setProgress(0)
    setTotal(0)
    setFormat('')
    nextLogId.current = 0
    setPhase('running')
    importMutation.mutate()
  }

  const resetAll = () => {
    flushPending()
    setPhase('form')
    setLogs([])
    setResult(null)
    setError(null)
    setProgress(0)
    setTotal(0)
    setFormat('')
    setFile(null)
    setText('')
    setMode('file')
    nextLogId.current = 0
  }

  const backToForm = () => {
    flushPending()
    setPhase('form')
    setLogs([])
    setResult(null)
    setError(null)
    setProgress(0)
    setTotal(0)
    setFormat('')
    nextLogId.current = 0
  }

  const title =
    phase === 'result'
      ? '导入结果'
      : phase === 'running'
        ? '正在导入直播源'
        : phase === 'error'
          ? '导入未完成'
          : '导入直播源'
  const description =
    phase === 'result'
      ? '已存在频道会自动合入新线路；未通过检测的线路不会保存。'
      : phase === 'running'
        ? '后台逐条检测线路，检测结果会显示在下方日志中。'
        : phase === 'error'
          ? '可以查看下方日志，或返回修改后重试。'
          : '支持 TXT 和 M3U，线路可使用 HTTP、HTTPS 或 RTSP。已有频道会追加新线路，重复地址会跳过。'

  return (
    <Modal open onClose={close} title={title} description={description} width="max-w-2xl">
      {phase === 'running' && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <span className="grid h-9 w-9 place-items-center rounded-xl border border-signal-violet/20 bg-signal-violet/[0.08] text-violet-200">
                <Spinner />
              </span>
              <div>
                <div className="text-sm font-medium text-white/85">正在逐条检测线路</div>
                <div className="mt-0.5 text-xs text-white/45">
                  {total > 0
                    ? `已完成 ${progress} / ${total} 条`
                    : '正在解析导入内容…'}
                </div>
              </div>
            </div>
            {format && <Badge tone="violet">{format.toUpperCase()}</Badge>}
          </div>
          {total > 0 && (
            <div className="h-1.5 overflow-hidden rounded-full bg-white/[0.06]">
              <div
                className="h-full rounded-full bg-gradient-to-r from-signal-violet to-signal-cyan transition-all duration-300"
                style={{ width: `${Math.min(100, (progress / total) * 100)}%` }}
              />
            </div>
          )}
          {pollWarning && (
            <div className="flex items-start gap-2 rounded-xl border border-signal-amber/20 bg-signal-amber/[0.06] px-3.5 py-2.5 text-xs leading-5 text-amber-100/80">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              网络波动，正在重新获取导入进度；后台任务仍在运行，请不要重复提交。
            </div>
          )}
          <ImportLogConsole
            logs={logs}
            autoScroll
            maxHeight="h-[20rem]"
            emptyText="正在解析文件，等待第一条线路检测结果…"
          />
          <div className="text-xs leading-5 text-white/40">
            检测按并发进行，日志会按实际完成顺序追加。失败线路不会写入；成功线路会实时创建或合入频道。
          </div>
        </div>
      )}

      {phase === 'result' && result && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone="violet">{result.format === 'm3u' ? 'M3U' : 'TXT'}</Badge>
            <Badge tone="mint">
              <CheckCircle2 className="h-3 w-3" /> 导入完成
            </Badge>
            <span className="text-xs text-white/45">
              解析 {result.entries} 条 · 唯一 {result.unique_entries} 条 · 重复{' '}
              {result.duplicate_entries} 条 · 耗时 {result.duration_ms} ms
            </span>
          </div>

          {result.sources_added === 0 && (
            <div className="flex items-start gap-2 rounded-xl border border-signal-amber/20 bg-signal-amber/[0.06] px-3.5 py-3 text-xs leading-5 text-amber-100/80">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              没有新增任何可用线路。请查看下方日志中的失败原因和解析提示。
            </div>
          )}

          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3">
            <ResultStat label="新建分组" value={result.groups_created} />
            <ResultStat label="新建频道" value={result.channels_created} />
            <ResultStat label="合入已有频道" value={result.channels_merged} />
            <ResultStat label="新增线路" value={result.sources_added} tone="mint" />
            <ResultStat label="重复线路" value={result.sources_duplicate} />
            <ResultStat
              label="检测失败"
              value={result.sources_failed}
              tone={result.sources_failed ? 'rose' : 'neutral'}
            />
          </div>

          <ImportLogConsole logs={logs} maxHeight="max-h-64" />

          <div className="flex flex-wrap items-center justify-end gap-2.5 border-t border-white/[0.06] pt-4">
            <button type="button" className="btn-ghost" onClick={resetAll}>
              <RefreshCw className="h-3.5 w-3.5" />
              继续导入
            </button>
            <button type="button" className="btn-signal" onClick={onClose}>
              完成
            </button>
          </div>
        </div>
      )}

      {phase === 'error' && (
        <div className="space-y-4">
          <div className="flex items-start gap-2.5 rounded-xl border border-signal-rose/20 bg-signal-rose/[0.06] px-3.5 py-3 text-sm leading-6 text-rose-100/85">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
            <div>
              <div className="font-medium">导入没有完成</div>
              <div className="mt-0.5 text-xs leading-5 text-rose-100/70">
                {error || '请检查导入内容或网络后重试。'}
              </div>
            </div>
          </div>
          {logs.length > 0 && <ImportLogConsole logs={logs} maxHeight="max-h-64" />}
          <div className="flex flex-wrap items-center justify-end gap-2.5 border-t border-white/[0.06] pt-4">
            <button type="button" className="btn-ghost" onClick={onClose}>
              关闭
            </button>
            <button type="button" className="btn-signal" onClick={backToForm}>
              <RefreshCw className="h-3.5 w-3.5" />
              返回修改
            </button>
          </div>
        </div>
      )}

      {phase === 'form' && (
        <form className="space-y-4" onSubmit={submit}>
          <div className="flex rounded-xl border border-white/[0.07] bg-black/20 p-1">
            {(
              [
                ['file', '上传文件', <Upload key="file" className="h-3.5 w-3.5" />],
                ['text', '粘贴内容', <FileText key="text" className="h-3.5 w-3.5" />],
              ] as const
            ).map(([value, label, icon]) => (
              <button
                key={value}
                type="button"
                onClick={() => setMode(value)}
                className={clsx(
                  'inline-flex flex-1 items-center justify-center gap-2 rounded-lg px-3 py-2 text-xs font-medium transition',
                  mode === value
                    ? 'bg-white/[0.1] text-white'
                    : 'text-white/52 hover:text-white/80',
                )}
              >
                {icon}
                {label}
              </button>
            ))}
          </div>

          {mode === 'file' ? (
            <label className="flex cursor-pointer items-center gap-3 rounded-xl border border-dashed border-white/15 bg-white/[0.02] px-4 py-5 transition hover:border-signal-violet/40 hover:bg-white/[0.04]">
              <Upload className="h-5 w-5 shrink-0 text-white/45" />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm text-white/80">
                  {file ? file.name : '选择 TXT / M3U 文件'}
                </span>
                <span className="mt-0.5 block text-xs text-white/42">
                  支持 UTF-8、GBK 编码，最大 5 MB；单次最多 5000 条
                </span>
              </span>
              <input
                type="file"
                accept=".txt,.m3u,.m3u8,text/plain,audio/x-mpegurl,application/vnd.apple.mpegurl"
                className="hidden"
                onChange={(event) => setFile(event.target.files?.[0] || null)}
              />
            </label>
          ) : (
            <div>
              <label className="field-label">TXT / M3U 内容</label>
              <textarea
                className="field min-h-[190px] resize-y font-mono text-xs leading-5"
                value={text}
                onChange={(event) => setText(event.target.value)}
                placeholder={`示例：\n央视频道,#genre#\nCCTV-1,rtsp://iptv.example.net:554/live\n\n或 M3U：\n#EXTM3U\n#EXTINF:-1 group-title="央视频道",CCTV-1\nhttps://example.com/cctv1.m3u8`}
              />
            </div>
          )}

          <div>
            <label className="field-label">未分组条目的默认分组（可选）</label>
            <input
              className="field"
              value={defaultGroup}
              onChange={(event) => setDefaultGroup(event.target.value)}
              maxLength={160}
              placeholder="留空则放入“未分组”，例如：导入频道"
            />
          </div>

          <div className="space-y-2 rounded-xl border border-white/[0.06] bg-white/[0.02] p-3.5 text-xs leading-5 text-white/55">
            <div className="flex items-start gap-2">
              <ListChecks className="mt-0.5 h-3.5 w-3.5 shrink-0 text-violet-200/70" />
              按文件中的 `分组名,#genre#` 或 M3U `group-title` 自动创建分组；没有分组信息时使用上方默认分组或保持未分组。
            </div>
            <div className="flex items-start gap-2">
              <FileCode2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-cyan-200/70" />
              同分组同名或常见别名（如 CCTV-1 / CCTV1）频道会自动合入；重复 URL 会跳过。
            </div>
            <div className="flex items-start gap-2">
              <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-200/70" />
              导入时会逐条检测线路并只保存可用线路，日志区域会实时显示每条线路的情况；单次最多 5000 条。
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-end gap-2.5 border-t border-white/[0.06] pt-4">
            <button type="button" className="btn-ghost" onClick={close}>
              取消
            </button>
            <button type="submit" className="btn-signal">
              <Upload className="h-3.5 w-3.5" />
              开始导入
            </button>
          </div>
        </form>
      )}
    </Modal>
  )
}

function ImportLogConsole({
  logs,
  maxHeight = 'max-h-64',
  autoScroll = false,
  emptyText = '暂无日志',
}: {
  logs: ImportLogLine[]
  maxHeight?: string
  autoScroll?: boolean
  emptyText?: string
}) {
  const containerRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (autoScroll && containerRef.current) {
      containerRef.current.scrollTop = containerRef.current.scrollHeight
    }
  }, [logs, autoScroll])

  return (
    <div>
      <div className="mb-2 flex items-center justify-between">
        <div className="flex items-center gap-2 text-sm font-medium text-white/85">
          <Terminal className="h-3.5 w-3.5 text-white/45" />
          导入日志
        </div>
        <span className="text-xs text-white/35">{logs.length} 条</span>
      </div>
      <div
        ref={containerRef}
        className={clsx(
          'space-y-1 overflow-y-auto rounded-xl border border-white/[0.07] bg-[#070912] p-3 font-mono',
          maxHeight,
        )}
      >
        {logs.length === 0 ? (
          <div className="flex min-h-[8rem] items-center justify-center text-xs text-white/35">
            {emptyText}
          </div>
        ) : (
          logs.map((log) => <LogRow key={log.id} log={log} />)
        )}
      </div>
    </div>
  )
}

function LogRow({ log }: { log: ImportLogLine }) {
  const iconClass =
    log.tone === 'success'
      ? 'text-signal-mint'
      : log.tone === 'error'
        ? 'text-signal-rose'
        : log.tone === 'warning'
          ? 'text-signal-amber'
          : 'text-violet-200/70'
  const actionClass =
    log.tone === 'success'
      ? 'text-emerald-200/80'
      : log.tone === 'error'
        ? 'text-rose-200/85'
        : log.tone === 'warning'
          ? 'text-amber-200/80'
          : 'text-violet-200/80'
  const Icon =
    log.tone === 'success'
      ? CheckCircle2
      : log.tone === 'error'
        ? XCircle
        : log.tone === 'warning'
          ? AlertTriangle
          : Info

  return (
    <div className="flex items-start gap-2 text-[11.5px] leading-5">
      <Icon className={clsx('mt-0.5 h-3.5 w-3.5 shrink-0', iconClass)} />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
          {log.group && (
            <span className="rounded bg-white/[0.06] px-1.5 py-0.5 text-[10px] leading-4 text-white/45">
              {log.group}
            </span>
          )}
          <span className="font-medium text-white/80">{log.name}</span>
          {log.action && (
            <span className={clsx('text-[10.5px] font-medium', actionClass)}>
              {log.action}
            </span>
          )}
          <span className="text-white/40">{log.detail}</span>
        </div>
        {log.url && (
          <div className="truncate text-[10.5px] text-white/25" title={log.url}>
            {log.url}
          </div>
        )}
      </div>
    </div>
  )
}

function ResultStat({
  label,
  value,
  tone = 'neutral',
}: {
  label: string
  value: number
  tone?: 'neutral' | 'mint' | 'rose'
}) {
  return (
    <div
      className={clsx(
        'rounded-xl border px-3.5 py-3',
        tone === 'mint'
          ? 'border-signal-mint/20 bg-signal-mint/[0.04]'
          : tone === 'rose'
            ? 'border-signal-rose/20 bg-signal-rose/[0.04]'
            : 'border-white/[0.06] bg-white/[0.02]',
      )}
    >
      <div className="text-xs font-medium tracking-[0.06em] text-white/45">{label}</div>
      <div className="mt-1.5 font-display text-xl font-semibold tracking-tight text-white/90">
        {value.toLocaleString('zh-CN')}
      </div>
    </div>
  )
}
