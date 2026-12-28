import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ExternalLink,
  Info,
  KeyRound,
  RadioTower,
  ShieldCheck,
} from 'lucide-react'
import { useState, type FormEvent, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'
import { Badge, PageHeader, Panel, Spinner, Toggle } from '../components/ui'
import { StorageSettings } from '../components/StorageSettings'
import { api } from '../lib/api'

export function SettingsPage() {
  const queryClient = useQueryClient()
  const settings = useQuery({ queryKey: ['settings'], queryFn: api.settings })
  const toggleIptv = useMutation({
    mutationFn: (enabled: boolean) => api.updateSettings({ iptv_collection_enabled: enabled }),
    onSuccess: (value) => queryClient.setQueryData(['settings'], value),
    onError: (error: Error) => toast.error(error.message),
  })
  const iptvEnabled = settings.data?.iptv_collection_enabled ?? false
  const storage = useQuery({ queryKey: ['site-storage'], queryFn: api.siteStorage })
  const auth = useQuery({ queryKey: ['auth'], queryFn: api.authStatus })
  const [currentPassword, setCurrentPassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')

  const password = useMutation({
    mutationFn: () => api.changePassword(currentPassword, newPassword),
    onSuccess: () => {
      setCurrentPassword('')
      setNewPassword('')
      setConfirmPassword('')
      toast.success('管理员密码已更新')
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const submitPassword = (event: FormEvent) => {
    event.preventDefault()
    if (!currentPassword) return toast.error('请输入当前密码')
    if (newPassword.length < 8) return toast.error('新密码至少 8 个字符')
    if (newPassword !== confirmPassword) return toast.error('两次输入的新密码不一致')
    password.mutate()
  }

  return (
    <div>
      <PageHeader
        title="系统设置"
      />

      <StorageSettings storage={storage.data} failed={storage.isError} retry={() => storage.refetch()} />

      <Panel id="iptv-collection" className="mt-5 scroll-mt-5 p-5 sm:p-6">
        <div className="flex items-start justify-between gap-3">
          <div className="flex min-w-0 items-start gap-3">
            <div className="grid h-10 w-10 shrink-0 place-items-center rounded-xl border border-signal-cyan/20 bg-signal-cyan/10 text-cyan-200">
              <RadioTower size={17} aria-hidden="true" />
            </div>
            <div>
              <h2 className="text-base font-semibold text-white">IPTV 采集</h2>
              <p className="mt-1 text-sm leading-6 text-white/65">从 IPTV 专网采集组播地址、RTSP 单播地址和节目单。仅测试过广东电信。</p>
            </div>
          </div>
          <Toggle title="IPTV 采集总开关" checked={iptvEnabled} disabled={!settings.data || toggleIptv.isPending}
            onChange={(enabled) => toggleIptv.mutate(enabled)} />
        </div>
        <div className="mt-3 flex flex-wrap items-center gap-3 text-xs text-white/60">
          {settings.isError ? <button type="button" className="btn-ghost" onClick={() => settings.refetch()}>重试读取状态</button>
            : settings.data && <Badge tone={iptvEnabled ? 'mint' : 'neutral'}>{iptvEnabled ? '已开启' : '已关闭'}</Badge>}
          {iptvEnabled && <Link to="/iptv" className="btn-ghost">打开 IPTV 采集</Link>}
        </div>
      </Panel>

      <div className="mt-5 grid gap-5 xl:grid-cols-2 xl:items-stretch">
        <Panel className="flex h-full flex-col p-5 sm:p-6">
          <div className="flex items-start gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-2xl border border-signal-mint/20 bg-signal-mint/10 text-emerald-200">
              <ShieldCheck className="h-4 w-4" />
            </div>
            <div>
              <div className="eyebrow">账户安全</div>
              <h2 className="mt-1.5 font-display text-[21px] font-semibold tracking-[-0.04em] text-white">
                管理员账号
              </h2>
              <p className="mt-1 text-sm leading-6 text-white/58">
                当前登录：<span className="text-white/86">{auth.data?.username || '—'}</span>
              </p>
            </div>
          </div>

          <form className="mt-6 flex flex-1 flex-col gap-4" onSubmit={submitPassword}>
            <div>
              <label className="field-label">当前密码</label>
              <input
                type="password"
                className="field"
                value={currentPassword}
                onChange={(event) => setCurrentPassword(event.target.value)}
                autoComplete="current-password"
                placeholder="输入当前管理员密码"
              />
            </div>
            <div>
              <label className="field-label">新密码</label>
              <input
                type="password"
                className="field"
                value={newPassword}
                onChange={(event) => setNewPassword(event.target.value)}
                autoComplete="new-password"
                placeholder="至少 8 个字符"
              />
            </div>
            <div>
              <label className="field-label">确认新密码</label>
              <input
                type="password"
                className="field"
                value={confirmPassword}
                onChange={(event) => setConfirmPassword(event.target.value)}
                autoComplete="new-password"
                placeholder="再次输入新密码"
              />
            </div>
            <button type="submit" className="btn-primary mt-auto w-full" disabled={password.isPending}>
              {password.isPending ? <Spinner /> : <KeyRound className="h-3.5 w-3.5" />}
              更新管理员密码
            </button>
          </form>
          <p className="mt-3 text-xs leading-5 text-white/58">
            密码使用 Argon2 哈希保存。登录会话默认有效 7 天。
          </p>
        </Panel>

        <Panel className="flex h-full flex-col p-5 sm:p-6">
          <div className="flex items-start gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-2xl border border-white/[0.08] bg-white/[0.03] text-white/65">
              <Info className="h-4 w-4" />
            </div>
            <div>
              <div className="eyebrow">系统信息</div>
              <h2 className="mt-1.5 font-display text-[21px] font-semibold tracking-[-0.04em] text-white">
                系统信息
              </h2>
            </div>
          </div>
          <div className="mt-5 space-y-3">
            <InfoRow label="应用版本" value={storage.data?.version || '—'} />
            <InfoRow label="数据库" value={storage.data?.backend === 'postgresql' ? 'PostgreSQL' : storage.data ? 'SQLite' : '—'} />
            <InfoRow label="时区" value="北京时间（UTC+8）" />
          </div>
          <a
            href="/api/docs"
            target="_blank"
            rel="noreferrer"
            className="btn-ghost mt-auto w-full pt-2"
          >
            <ExternalLink className="h-3.5 w-3.5" />
            查看接口文档
          </a>
        </Panel>
      </div>

    </div>
  )
}

function InfoRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-center justify-between gap-3 border-b border-white/[0.05] pb-3 last:border-0 last:pb-0">
      <span className="text-sm text-white/58">{label}</span>
      <span className="font-mono text-xs text-white/72">{value}</span>
    </div>
  )
}
