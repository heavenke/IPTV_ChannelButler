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
import { Spinner } from '../components/ui'

function AuthShell({
  eyebrow,
  title,
  description,
  children,
  footer,
}: {
  eyebrow: string
  title: string
  description: string
  children: ReactNode
  footer?: ReactNode
}) {
  return (
    <div className="relative min-h-screen overflow-hidden bg-ink-950">
      <div className="pointer-events-none absolute inset-0 grid-overlay opacity-70" />
      <div className="pointer-events-none absolute -left-40 -top-40 h-[560px] w-[560px] rounded-full bg-signal-violet/20 blur-[150px]" />
      <div className="pointer-events-none absolute -bottom-52 right-[-160px] h-[620px] w-[620px] rounded-full bg-signal-cyan/10 blur-[160px]" />
      <div className="relative mx-auto grid min-h-screen max-w-[1400px] grid-cols-1 lg:grid-cols-[1.05fr_0.95fr]">
        <section className="relative flex flex-col justify-between px-8 py-8 sm:px-14 sm:py-12 lg:px-16">
          <div className="flex items-center gap-3">
            <LogoMark size={40} />
            <div>
              <div className="font-display text-[20px] font-semibold tracking-[-0.04em] text-white">频道管家</div>
              <div className="mt-1 text-xs font-medium tracking-[0.12em] text-white/52">
                ChannelButler
              </div>
            </div>
          </div>

          <div className="my-16 max-w-2xl lg:my-0">
            <div className="mb-8 inline-flex items-center gap-2 rounded-full border border-white/[0.08] bg-white/[0.025] px-3 py-1.5 text-xs font-medium tracking-wide text-white/72">
              <Sparkles className="h-3 w-3 text-signal-violet" />
              直播源 · 节目单 · 台标
            </div>
            <h1 className="font-display text-[52px] font-semibold leading-[0.98] tracking-[-0.065em] text-white sm:text-[64px]">
              直播、节目单与台标，
              <span className="mt-2 block bg-gradient-to-r from-violet-200 via-white to-cyan-200 bg-clip-text text-transparent">
                一个控制台管好。
              </span>
            </h1>
            <p className="mt-7 max-w-md text-[15px] leading-7 text-white/65">
              频道管家（ChannelButler）是本地部署的 IPTV 直播源、EPG 节目单与频道台标管理分发平台。采集、聚合、探测、调度与分发，都在控制台内完成。
            </p>
            <div className="mt-10 grid max-w-lg grid-cols-1 gap-3 sm:grid-cols-3">
              {[
                ['3', '核心模块'],
                ['40', '官方节目源'],
                ['3000+', '预置台标'],
              ].map(([value, label]) => (
                <div key={label} className="rounded-2xl border border-white/[0.07] bg-white/[0.025] px-4 py-4">
                  <div className="font-display text-2xl tracking-tight text-white/90">{value}</div>
                  <div className="mt-1 text-xs text-white/58">{label}</div>
                </div>
              ))}
            </div>
          </div>

          <div className="flex items-center gap-3 text-xs tracking-[0.08em] text-white/36">
            <RadioTower className="h-3.5 w-3.5" />
            本地部署 · Docker · PostgreSQL
          </div>
        </section>

        <section className="relative flex items-center justify-center px-5 py-10 sm:px-10">
          <div className="pointer-events-none absolute inset-y-10 left-0 hidden w-px bg-gradient-to-b from-transparent via-white/10 to-transparent lg:block" />
          <div className="w-full max-w-[430px] animate-fade-up">
            <div className="rounded-[28px] border border-white/[0.09] bg-ink-850/85 p-7 shadow-[0_40px_120px_-45px_rgba(0,0,0,1)] backdrop-blur-2xl sm:p-9">
              <div className="eyebrow mb-3">{eyebrow}</div>
              <h2 className="font-display text-[30px] font-semibold tracking-[-0.045em] text-white">{title}</h2>
              <p className="mt-3 text-sm leading-6 text-white/62">{description}</p>
              <div className="mt-8">{children}</div>
            </div>
            {footer && <div className="mt-5 text-center text-xs text-white/45">{footer}</div>}
          </div>
        </section>
      </div>
    </div>
  )
}

function PasswordInput({
  value,
  onChange,
  placeholder,
  autoFocus,
}: {
  value: string
  onChange: (value: string) => void
  placeholder: string
  autoFocus?: boolean
}) {
  const [visible, setVisible] = useState(false)
  return (
    <div className="relative">
      <LockKeyhole className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-white/45" />
      <input
        className="field pl-10 pr-11"
        type={visible ? 'text' : 'password'}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={placeholder}
        autoFocus={autoFocus}
        autoComplete={placeholder.includes('确认') ? 'new-password' : 'current-password'}
      />
      <button
        type="button"
        className="absolute right-3 top-1/2 -translate-y-1/2 text-white/45 transition hover:text-white/80"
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
      eyebrow="首次设置"
      title="创建管理员账号"
      description="首次访问需要创建管理员账号。账号仅保存在本机数据库中，不设默认密码。"
      footer="部署完成后，所有管理操作都需要这个账号登录。"
    >
      <form className="space-y-5" onSubmit={submit}>
        <div>
          <label className="field-label">管理员账号</label>
          <div className="relative">
            <UserRound className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-white/45" />
            <input
              className="field pl-10"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              placeholder="例如 admin"
              autoFocus
              autoComplete="username"
            />
          </div>
        </div>
        <div>
          <label className="field-label">管理员密码</label>
          <PasswordInput value={password} onChange={setPassword} placeholder="至少 8 个字符" />
        </div>
        <div>
          <label className="field-label">确认密码</label>
          <PasswordInput value={confirm} onChange={setConfirm} placeholder="再次输入确认密码" />
        </div>
        <button className="btn-primary mt-2 w-full py-3" disabled={mutation.isPending} type="submit">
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
      eyebrow="控制台登录"
      title="欢迎回来"
      description="登录后管理直播源、节目单、台标与采集任务。"
      footer="登录状态使用安全 Cookie 保存，默认 7 天有效。"
    >
      <form className="space-y-5" onSubmit={submit}>
        <div>
          <label className="field-label">账号</label>
          <div className="relative">
            <UserRound className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-white/45" />
            <input
              className="field pl-10"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              placeholder="管理员账号"
              autoFocus
              autoComplete="username"
            />
          </div>
        </div>
        <div>
          <label className="field-label">密码</label>
          <PasswordInput value={password} onChange={setPassword} placeholder="输入密码" />
        </div>
        <button className="btn-primary mt-2 w-full py-3" disabled={mutation.isPending} type="submit">
          {mutation.isPending ? <Spinner /> : <LockKeyhole className="h-4 w-4" />}
          登录控制台
          {!mutation.isPending && <ArrowRight className="h-4 w-4" />}
        </button>
      </form>
    </AuthShell>
  )
}
