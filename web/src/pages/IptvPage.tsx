import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { KeyRound, Play, RadioTower, Save } from 'lucide-react'
import { useState, type FormEvent, type ReactNode } from 'react'
import { Link, Navigate } from 'react-router-dom'
import { toast } from 'sonner'
import { PageHeader, Panel, Spinner, Toggle } from '../components/ui'
import { api } from '../lib/api'
import { IptvSyncPanel } from '../components/IptvSyncPanel'
import { channelLibraryPath } from '../lib/channelLibraryRoutes'
import type { IptvSettings, IptvSettingsWrite } from '../lib/types'

function Field({ label, children }: { label: string; children: ReactNode }) {
  return <label className="flex min-w-0 flex-col gap-1.5 text-sm text-white/75"><span>{label}</span>{children}</label>
}

function Heading({ icon, children }: { icon: ReactNode; children: ReactNode }) {
  return <h2 className="mb-4 flex items-center gap-2 text-base font-semibold text-white">{icon}{children}</h2>
}

export function IptvPage() {
  const settings = useQuery({ queryKey: ['settings'], queryFn: api.settings })
  const enabled = settings.data?.iptv_collection_enabled
  const data = useQuery({ queryKey: ['iptv'], queryFn: api.iptvSettings, enabled: enabled === true, refetchInterval: 3000 })
  if (enabled === false) return <Navigate to="/settings#iptv-collection" replace />
  if (!data.data) return <>
    <PageHeader title="IPTV 采集" />
    <Panel className="p-5">
      {settings.isError || data.isError
        ? <button type="button" className="btn-ghost" onClick={() => settings.isError ? settings.refetch() : data.refetch()}>重新加载配置</button>
        : <Spinner />}
    </Panel>
  </>
  return <IptvForm settings={data.data} />
}

function connectionForm(settings: IptvSettings): IptvSettingsWrite {
  const { auth_method, domain, port, fcc, address_transform } = settings.options
  return {
    auth_method, domain, port, fcc, address_transform,
    account: settings.account, mac: settings.mac, password: null, proxy_token: null,
  }
}

function IptvForm({ settings }: { settings: IptvSettings }) {
  const client = useQueryClient()
  const [form, setForm] = useState<IptvSettingsWrite>(() => connectionForm(settings))
  const [dirty, setDirty] = useState(false)
  const task = settings.task
  const running = task?.status === 'queued' || task?.status === 'running'

  const update = <K extends keyof IptvSettingsWrite>(key: K, value: IptvSettingsWrite[K]) => {
    setForm((form) => ({ ...form, [key]: value }))
    setDirty(true)
  }
  const save = useMutation({
    mutationFn: api.saveIptv,
    onSuccess: (value) => {
      client.setQueryData(['iptv'], value)
      setForm(connectionForm(value))
      setDirty(false)
      void client.invalidateQueries({ queryKey: ['sources'] })
      void client.invalidateQueries({ queryKey: ['live-channels'] })
      void client.invalidateQueries({ queryKey: ['live-groups'] })
      void client.invalidateQueries({ queryKey: ['iptv-channel-catalogue'] })
      toast.success('采集配置已保存')
    },
    onError: (error: Error) => toast.error(error.message),
  })
  const run = useMutation({
    mutationFn: api.runIptv,
    onSuccess: ({ item, reused }) => {
      client.setQueryData<IptvSettings>(['iptv'], (previous) => previous && ({ ...previous, task: item }))
      void client.invalidateQueries({ queryKey: ['tasks'] })
      toast.success(reused ? '已有采集任务在运行' : '采集任务已排队')
    },
    onError: (error: Error) => toast.error(error.message),
  })
  const submit = (event: FormEvent) => {
    event.preventDefault()
    save.mutate(form)
  }

  return <div>
    <PageHeader title="IPTV 采集" actions={<>
      {task && <Link to={'/tasks?task=' + task.id} className="btn-ghost">查看最近任务</Link>}
      <Link to={channelLibraryPath} className="btn-ghost">IPTV 频道库</Link>
      <button className="btn-ghost" type="button" disabled={!settings.configured || dirty || running || run.isPending || save.isPending} onClick={() => run.mutate()}>
        {running || run.isPending ? <Spinner /> : <Play size={15} />} {running ? '采集中' : '立即采集'}
      </button>
      <button className="btn-signal" type="submit" form="iptv-settings" disabled={!dirty || save.isPending}>
        {save.isPending ? <Spinner /> : <Save size={15} />} 保存配置
      </button>
    </>} />

    <form id="iptv-settings" onSubmit={submit} className="grid gap-4 xl:grid-cols-2">
      <Panel className="p-5">
        <Heading icon={<KeyRound size={16} />}>IPTV鉴权</Heading>
        <div className="grid items-start gap-3 sm:grid-cols-2">
          <Field label="鉴权方式"><select className="field h-11" value={form.auth_method} onChange={() => update('auth_method', 'pppoe')}><option value="pppoe">PPPoE</option></select></Field>
          <Field label="业务账号"><input className="field h-11" value={form.account} autoComplete="off" onChange={(event) => update('account', event.target.value)} /></Field>
          <Field label="业务密码"><input className="field h-11" type="password" value={form.password ?? ''} autoComplete="new-password" placeholder={settings.password_configured ? '已保存，留空保留' : ''} onChange={(event) => update('password', event.target.value || null)} /></Field>
          <Field label="机顶盒 MAC"><input className="field h-11" value={form.mac} autoComplete="off" placeholder="00:11:22:33:44:55" onChange={(event) => update('mac', event.target.value)} /></Field>
        </div>
        {settings.credentials_unreadable && <p className="mt-3 text-sm text-amber-200" role="alert">已保存的鉴权配置无法读取，请重新填写业务凭据。</p>}
      </Panel>

      <Panel className="p-5">
        <Heading icon={<RadioTower size={16} />}>频道分发</Heading>
        <div className="grid items-start gap-3 sm:grid-cols-2">
          <Field label="分发域名/IP"><input className="field h-11" placeholder="iptv.example.com 或 192.168.1.1" spellCheck={false} autoCapitalize="none" value={form.domain} onChange={(event) => update('domain', event.target.value)} /></Field>
          <Field label="分发端口"><input className="field h-11" type="number" min={1} max={65535} step={1} required placeholder="32051" value={form.port || ''} onChange={(event) => update('port', Number(event.target.value))} /></Field>
          <Field label="FCC 快速换台服务器（仅组播）"><input className="field h-11" placeholder="fcc.example.net:8027" value={form.fcc} onChange={(event) => update('fcc', event.target.value)} /></Field>
          <div>
            <Field label="rtp2httpd 鉴权"><input className="field h-11" type="password" autoComplete="new-password" value={form.proxy_token ?? ''} placeholder={settings.proxy_token_configured && form.proxy_token === null ? '已保存，留空保留' : '可选'} onChange={(event) => update('proxy_token', event.target.value)} /></Field>
            {settings.proxy_token_configured && form.proxy_token === null && <button className="mt-1 text-xs text-white/65 underline" type="button" onClick={() => update('proxy_token', '')}>清除鉴权值</button>}
          </div>
        </div>
        <div className="mt-4 flex items-start justify-between gap-4 border-t border-white/10 pt-4">
          <div className="min-w-0">
            <div className="text-sm font-medium text-white/90">地址转换</div>
            <p className="mt-1 text-xs leading-5 text-white/60">
              启用后，组播与单播线路通过 rtp2httpd 转为 HTTP，使用上方的分发域名/IP 和端口。将网关端口映射到公网后，外网播放器可访问。关闭后，使用 IPTV 专网的原始组播和单播地址。
            </p>
          </div>
          <Toggle title="地址转换" checked={form.address_transform} onChange={(checked) => update('address_transform', checked)} />
        </div>
      </Panel>

    </form>
    <IptvSyncPanel settings={settings} />
  </div>
}
