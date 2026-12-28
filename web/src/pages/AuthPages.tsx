import { useMutation, useQueryClient } from '@tanstack/react-query'
import {
  ArrowRight,
  Eye,
  EyeOff,
  LockKeyhole,
  RadioTower,
  ShieldCheck,
  Sparkles,
  UserRound,
} from 'lucide-react'
import { useState, type FormEvent, type ReactNode } from 'react'
import { toast } from 'sonner'
import { api } from '../lib/api'
import { LogoMark } from '../components/Logo'
import { SiteFooter } from '../components/SiteFooter'
import { Spinner } from '../components/ui'

function AuthShell({
  title,
  children,
}: {
  title: string
  children: ReactNode
}) {
  return (
    <main className="relative flex min-h-svh flex-col overflow-hidden bg-ink-950">
      <div className="pointer-events-none absolute inset-0 grid-overlay opacity-70" />
      <div className="pointer-events-none absolute -left-40 -top-40 h-[560px] w-[560px] rounded-full bg-signal-violet/20 blur-[150px]" />
      <div className="pointer-events-none absolute -bottom-52 right-[-160px] h-[620px] w-[620px] rounded-full bg-signal-cyan/10 blur-[160px]" />
      <div className="relative mx-auto flex w-full max-w-[1400px] flex-1 flex-col px-4 pb-5 pt-6 sm:justify-center sm:px-6 sm:py-10 lg:grid lg:grid-cols-[1.05fr_0.95fr] lg:p-0">
        <div className="mx-auto w-full max-w-[430px] lg:flex lg:max-w-none lg:flex-col lg:justify-between lg:gap-10 lg:px-12 lg:py-12 xl:px-16">
          <div className="flex items-center gap-3">
            <LogoMark size={40} />
            <div>
              <div className="font-display text-[20px] font-semibold tracking-[-0.04em] text-white">频道管家</div>
              <div className="mt-0.5 text-xs font-medium tracking-[0.08em] text-white/55">ChannelButler</div>
            </div>
          </div>

          <div className="hidden max-w-2xl lg:block">
            <div className="mb-7 inline-flex items-center gap-2 rounded-full border border-white/[0.08] bg-white/[0.025] px-3 py-1.5 text-xs font-medium tracking-wide text-white/72">
              <Sparkles className="h-3 w-3 text-signal-violet" />
              直播源 · 节目单 · 台标
            </div>
            <p className="font-display text-[clamp(2.5rem,4.4vw,4rem)] font-semibold leading-[1.1] tracking-[-0.06em] text-white">
              直播、节目单与台标，
              <span className="mt-2 block bg-gradient-to-r from-violet-200 via-white to-cyan-200 bg-clip-text text-transparent">
                一个控制台管好。
              </span>
            </p>
            <p className="mt-6 max-w-md text-[15px] leading-7 text-white/65">
              频道管家集中管理 IPTV 直播源、EPG 节目单和频道台标，支持线路检测、定时采集与订阅分发。
            </p>
          </div>

          <div className="hidden items-center gap-3 text-xs tracking-[0.08em] text-white/52 lg:flex">
            <RadioTower className="h-3.5 w-3.5" />
            本地部署 · IPTV 管理
          </div>
        </div>

        <section className="relative mt-5 flex justify-center lg:mt-0 lg:items-center lg:px-8 lg:py-10">
          <div className="pointer-events-none absolute inset-y-10 left-0 hidden w-px bg-gradient-to-b from-transparent via-white/10 to-transparent lg:block" />
          <div className="w-full max-w-[430px] rounded-[22px] border border-white/10 bg-ink-850/90 p-5 shadow-[0_32px_90px_-42px_rgba(0,0,0,1)] backdrop-blur-2xl sm:rounded-[28px] sm:p-8">
            <h1 className="font-display text-[26px] font-semibold leading-tight tracking-[-0.035em] text-white sm:text-[30px]">{title}</h1>
            <div className="mt-5 sm:mt-7">{children}</div>
          </div>
        </section>
      </div>
      <SiteFooter />
    </main>
  )
}

function PasswordInput({
  id,
  value,
  onChange,
  placeholder,
  autoComplete,
}: {
  id: string
  value: string
  onChange: (value: string) => void
  placeholder: string
  autoComplete: 'current-password' | 'new-password'
}) {
  const [visible, setVisible] = useState(false)
  return (
    <div className="relative">
      <LockKeyhole className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-white/45" />
      <input
        id={id}
        className="field min-h-11 pl-10 pr-12 text-base"
        type={visible ? 'text' : 'password'}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={placeholder}
        autoComplete={autoComplete}
      />
      <button
        type="button"
        className="absolute right-0 top-1/2 grid h-11 w-11 -translate-y-1/2 place-items-center rounded-lg text-white/55 transition hover:text-white/85 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-signal-violet/60"
        onClick={() => setVisible((current) => !current)}
        aria-label={visible ? '隐藏密码' : '显示密码'}
      >
        {visible ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
      </button>
    </div>
  )
}

export function SetupPage() {
  const queryClient = useQueryClient()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const mutation = useMutation({
    mutationFn: () => api.setup(username, password),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['auth'] })
      toast.success('管理员已创建，控制台就绪')
    },
    onError: (error: Error) => toast.error(error.message),
  })
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (username.trim().length < 3) return toast.error('用户名至少 3 个字符')
    if (password.length < 8) return toast.error('密码至少 8 个字符')
    if (password !== confirm) return toast.error('两次输入的密码不一致')
    mutation.mutate()
  }
  return (
    <AuthShell
      title="创建管理员账号"
    >
      <form className="space-y-4 sm:space-y-5" onSubmit={submit}>
        <div>
          <label htmlFor="setup-username" className="field-label">管理员账号</label>
          <div className="relative">
            <UserRound className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-white/45" />
            <input
              id="setup-username"
              className="field min-h-11 pl-10 text-base"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              placeholder="例如 admin"
              autoCapitalize="none"
              spellCheck={false}
              autoComplete="username"
            />
          </div>
        </div>
        <div>
          <label htmlFor="setup-password" className="field-label">管理员密码</label>
          <PasswordInput id="setup-password" value={password} onChange={setPassword} placeholder="至少 8 个字符" autoComplete="new-password" />
        </div>
        <div>
          <label htmlFor="setup-confirm" className="field-label">确认密码</label>
          <PasswordInput id="setup-confirm" value={confirm} onChange={setConfirm} placeholder="再次输入确认密码" autoComplete="new-password" />
        </div>
        <button className="btn-primary min-h-11 w-full py-3" disabled={mutation.isPending} type="submit">
          {mutation.isPending ? <Spinner /> : <ShieldCheck className="h-4 w-4" />}
          创建管理员并进入控制台
          {!mutation.isPending && <ArrowRight className="h-4 w-4" />}
        </button>
      </form>
    </AuthShell>
  )
}

export function LoginPage() {
  const queryClient = useQueryClient()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const mutation = useMutation({
    mutationFn: () => api.login(username, password),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['auth'] })
    },
    onError: (error: Error) => toast.error(error.message),
  })
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!username.trim() || !password) return toast.error('请输入账号和密码')
    mutation.mutate()
  }
  return (
    <AuthShell
      title="登录控制台"
    >
      <form className="space-y-4 sm:space-y-5" onSubmit={submit}>
        <div>
          <label htmlFor="login-username" className="field-label">账号</label>
          <div className="relative">
            <UserRound className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-white/45" />
            <input
              id="login-username"
              className="field min-h-11 pl-10 text-base"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              placeholder="管理员账号"
              autoCapitalize="none"
              spellCheck={false}
              autoComplete="username"
            />
          </div>
        </div>
        <div>
          <label htmlFor="login-password" className="field-label">密码</label>
          <PasswordInput id="login-password" value={password} onChange={setPassword} placeholder="输入密码" autoComplete="current-password" />
        </div>
        <button className="btn-primary min-h-11 w-full py-3" disabled={mutation.isPending} type="submit">
          {mutation.isPending ? <Spinner /> : <LockKeyhole className="h-4 w-4" />}
          登录控制台
          {!mutation.isPending && <ArrowRight className="h-4 w-4" />}
        </button>
      </form>
    </AuthShell>
  )
}
