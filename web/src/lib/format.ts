import type { TaskStatus } from './types'

export function relativeTime(value: string | null | undefined): string {
  if (!value) return '还没有执行'
  const time = new Date(value).getTime()
  if (Number.isNaN(time)) return '—'
  const diff = Date.now() - time
  const abs = Math.abs(diff)
  const future = diff < 0
  const suffix = future ? '后' : '前'
  if (abs < 45_000) return future ? '马上' : '刚刚'
  const minutes = Math.round(abs / 60_000)
  if (minutes < 60) return `${minutes} 分钟${suffix}`
  const hours = Math.round(minutes / 60)
  if (hours < 24) return `${hours} 小时${suffix}`
  const days = Math.round(hours / 24)
  if (days < 30) return `${days} 天${suffix}`
  return new Intl.DateTimeFormat('zh-CN', { month: 'short', day: 'numeric' }).format(new Date(value))
}

export function dateTime(value: string | null | undefined): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '—'
  return new Intl.DateTimeFormat('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
    timeZone: 'Asia/Shanghai',
  }).format(date)
}

export function clockTime(value: string | null | undefined): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '—'
  return new Intl.DateTimeFormat('zh-CN', {
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
    timeZone: 'Asia/Shanghai',
  }).format(date)
}

export function localDateInput(date = new Date()): string {
  const year = date.getFullYear()
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}

export function shiftDate(value: string, days: number): string {
  const date = new Date(`${value}T12:00:00`)
  date.setDate(date.getDate() + days)
  return localDateInput(date)
}

export const statusLabel: Record<TaskStatus, string> = {
  queued: '排队中',
  running: '运行中',
  success: '已完成',
  failed: '失败',
  skipped: '已跳过',
}

export function statusTone(status: string): string {
  switch (status) {
    case 'success':
      return 'border-signal-mint/25 bg-signal-mint/10 text-emerald-200'
    case 'running':
      return 'border-signal-cyan/25 bg-signal-cyan/10 text-cyan-200'
    case 'failed':
      return 'border-signal-rose/25 bg-signal-rose/10 text-rose-200'
    case 'queued':
      return 'border-signal-amber/25 bg-signal-amber/10 text-amber-200'
    default:
      return 'border-white/10 bg-white/5 text-white/72'
  }
}

const taskTypeLabels: Record<string, string> = {
  collect: '节目单采集',
  iptv_collect: 'IPTV采集',
  all: '批量节目单采集',
  cleanup: '数据清理',
  live_check: '直播线路检测',
}

export function taskTypeLabel(type: string): string {
  return taskTypeLabels[type] || type
}

export function intervalLabel(minutes: number): string {
  if (minutes % 1440 === 0) return `每 ${minutes / 1440} 天`
  if (minutes % 60 === 0) return `每 ${minutes / 60} 小时`
  return `每 ${minutes} 分钟`
}

export function triggerLabel(trigger: string): string {
  if (trigger === 'schedule') return '定时'
  if (trigger === 'manual') return '手动'
  return '系统'
}

export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    const area = document.createElement('textarea')
    area.value = text
    area.style.position = 'fixed'
    area.style.opacity = '0'
    document.body.appendChild(area)
    try {
      area.select()
      return document.execCommand('copy')
    } catch {
      return false
    } finally {
      area.remove()
    }
  }
}
