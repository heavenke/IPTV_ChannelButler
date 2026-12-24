import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Clock3, KeyRound, Play, RadioTower, Save, Terminal } from 'lucide-react'
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'
import { Badge, PageHeader, Panel, Spinner, Toggle } from '../components/ui'
import { api } from '../lib/api'
import { dateTime } from '../lib/format'
import type { IptvSettings, IptvSettingsWrite } from '../lib/types'

function Field({ label, children }: { label: string; children: ReactNode }) {
  return <label className="grid gap-1.5 text-sm text-white/75"><span>{label}</span>{children}</label>
}

function Switch({ label, value, onChange }: { label: string; value: boolean; onChange: (value: boolean) => void }) {
  return <div className="flex items-center justify-between gap-3 text-sm text-white/80">
    <span>{label}</span><Toggle title={label} checked={value} onChange={onChange} />
  </div>
}

function Heading({ icon, children }: { icon: ReactNode; children: ReactNode }) {
  return <h2 className="mb-4 flex items-center gap-2 text-base font-semibold text-white">{icon}{children}</h2>
}

export function IptvPage() {
  const data = useQuery({ queryKey: ['iptv'], queryFn: api.iptvSettings, refetchInterval: 3000 })
  if (!data.data) return <>
    <PageHeader title="IPTV 采集" />
    <Panel className="p-5">{data.isError ? <button className="btn-ghost" onClick={() => data.refetch()}>重新加载配置</button> : <Spinner />}</Panel>
  </>
  return <IptvForm settings={data.data} />
}

function IptvForm({ settings }: { settings: IptvSettings }) {
  const client = useQueryClient()
  const [form, setForm] = useState<IptvSettingsWrite>(() => ({
    ...settings.options, account: settings.account, mac: settings.mac, password: null, proxy_token: null,
  }))
  const [dirty, setDirty] = useState(false)
  const logBox = useRef<HTMLDivElement>(null)
  const task = settings.task
  const running = task?.status === 'queued' || task?.status === 'running'
  const logs = useQuery({
    queryKey: ['iptv-logs', task?.id], queryFn: () => api.taskLogs(task!.id), enabled: !!task,
    refetchInterval: running ? 1200 : 5000,
  })
  useEffect(() => {
    if (logBox.current) logBox.current.scrollTop = logBox.current.scrollHeight
  }, [logs.data?.items.length])

  const update = <K extends keyof IptvSettingsWrite>(key: K, value: IptvSettingsWrite[K]) => {
    setForm((form) => ({ ...form, [key]: value }))
    setDirty(true)
  }
  const save = useMutation({
    mutationFn: api.saveIptv,
    onSuccess: (value) => {
      client.setQueryData(['iptv'], value)
      setForm({ ...value.options, account: value.account, mac: value.mac, password: null, proxy_token: null })
      setDirty(false)
      void client.invalidateQueries({ queryKey: ['sources'] })
      void client.invalidateQueries({ queryKey: ['live-channels'] })
      void client.invalidateQueries({ queryKey: ['live-groups'] })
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
    <PageHeader title="IPTV 采集" description="从 IPTV 专网采集组播地址、RTSP 单播地址和节目单。(仅测试广东电信)" actions={<>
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
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="鉴权方式"><select className="field" value={form.auth_method} onChange={() => update('auth_method', 'pppoe')}><option value="pppoe">PPPoE</option></select></Field>
          <Field label="业务账号"><input className="field" value={form.account} autoComplete="off" onChange={(event) => update('account', event.target.value)} /></Field>
          <Field label="业务密码"><input className="field" type="password" value={form.password ?? ''} autoComplete="new-password" placeholder={settings.password_configured ? '已保存，留空保留' : ''} onChange={(event) => update('password', event.target.value || null)} /></Field>
          <Field label="机顶盒 MAC"><input className="field" value={form.mac} autoComplete="off" placeholder="00:11:22:33:44:55" onChange={(event) => update('mac', event.target.value)} /></Field>
        </div>
        {settings.credentials_unreadable && <p className="mt-3 text-sm text-amber-200" role="alert">已保存的鉴权配置无法读取，请重新填写业务凭据。</p>}
      </Panel>

      <Panel className="p-5">
        <Heading icon={<RadioTower size={16} />}>频道分发</Heading>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="分发域名"><input className="field" placeholder="http://iptv.example.com" value={form.domain} onChange={(event) => update('domain', event.target.value)} /></Field>
          <Field label="分发端口"><input className="field" type="number" min={1} max={65535} step={1} required placeholder="32051" value={form.port || ''} onChange={(event) => update('port', Number(event.target.value))} /></Field>
          <Field label="FCC 快速换台服务器（仅组播）"><input className="field" placeholder="fcc.example.net:8027" value={form.fcc} onChange={(event) => update('fcc', event.target.value)} /></Field>
          <div>
            <Field label="rtp2httpd 鉴权"><input className="field" type="password" autoComplete="new-password" value={form.proxy_token ?? ''} placeholder={settings.proxy_token_configured && form.proxy_token === null ? '已保存，留空保留' : '可选'} onChange={(event) => update('proxy_token', event.target.value)} /></Field>
            {settings.proxy_token_configured && form.proxy_token === null && <button className="mt-1 text-xs text-white/65 underline" type="button" onClick={() => update('proxy_token', '')}>清除鉴权值</button>}
          </div>
        </div>
        <div className="mt-4 border-t border-white/10 pt-3">
          <Switch label="单播转发" value={form.rtsp_forward} onChange={(value) => update('rtsp_forward', value)} />
          <p className="mt-1 text-xs leading-5 text-white/55">启用后，单播直播和回看均通过这里配置的 rtp2httpd 分发。</p>
        </div>
      </Panel>

      <Panel className="p-5">
        <Heading icon={<Clock3 size={16} />}>采集与节目单</Heading>
        <div className="grid gap-4">
          <Switch label="定时采集" value={form.schedule_enabled} onChange={(value) => update('schedule_enabled', value)} />
          <Field label="采集间隔（小时）"><input className="field" type="number" min={1} max={168} step={1} required value={form.interval_hours || ''} onChange={(event) => update('interval_hours', Number(event.target.value))} /></Field>
          <Switch label="加入 EPG 节目单" value={form.include_epg} onChange={(value) => update('include_epg', value)} />
          <p className="text-xs leading-5 text-white/55">{settings.next_run_at ? `下次采集 ${dateTime(settings.next_run_at)}` : '当前没有计划采集。'}</p>
        </div>
      </Panel>

      <Panel className="p-5">
        <Heading icon={<RadioTower size={16} />}>直播列表同步</Heading>
        <p className="mb-3 text-xs leading-5 text-white/60">合入或独立成组都会匹配已有频道名。可在直播源管理中改名，后续采集会保留。</p>
        {(['multicast', 'rtsp'] as const).map((kind) => <div key={kind} className="grid gap-3 border-t border-white/10 py-3 first:border-0 last:pb-0">
          <Switch label={kind === 'multicast' ? '启用组播分发线路' : '启用 RTSP 单播线路'} value={form[`${kind}_enabled`]} onChange={(value) => update(`${kind}_enabled`, value)} />
          {form[`${kind}_enabled`] && <>
            <Switch label={kind === 'multicast' ? '组播合入已有频道分组' : '单播合入已有频道分组'} value={form[`${kind}_merge`]} onChange={(value) => update(`${kind}_merge`, value)} />
            <Field label={form[`${kind}_merge`] ? '未匹配频道的组名' : '独立组名'}><input className="field" value={form[`${kind}_group`]} required onChange={(event) => update(`${kind}_group`, event.target.value)} /></Field>
          </>}
        </div>)}
      </Panel>
    </form>

    <Panel className="mt-4 p-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <Heading icon={<Terminal size={16} />}>采集日志</Heading>
        {task && <Link className="text-sm text-cyan-200 hover:underline" to={`/tasks?task=${task.id}`}>任务与日志 #{task.id}</Link>}
      </div>
      <div className="mb-3 flex flex-wrap gap-2">
        <Badge>业务频道 {settings.catalogue.channels}</Badge><Badge>组播 {settings.catalogue.multicast ?? 0}</Badge><Badge>RTSP {settings.catalogue.rtsp ?? 0}</Badge>
        {task && <Badge tone={task.status === 'failed' ? 'rose' : task.status === 'success' ? 'mint' : 'cyan'}>
          {task.trigger === 'schedule' ? '定时' : '手动'} · {{ queued: '排队中', running: '运行中', success: '完成', failed: '失败', skipped: '已跳过' }[task.status]}
        </Badge>}
      </div>
      <div ref={logBox} className="max-h-80 min-h-36 overflow-auto rounded-lg border border-white/10 bg-black/20 p-3 font-mono text-xs leading-6" role="log" aria-label="采集日志输出">
        {logs.data?.items.map((line) => <div key={line.id} className={line.level === 'error' ? 'text-rose-200' : line.level === 'warn' ? 'text-amber-200' : 'text-white/80'}>
          <span className="mr-2 text-white/45">{dateTime(line.ts)}</span>{line.message}
        </div>)}
        {logs.isError && <p className="text-rose-200">暂时无法读取日志。</p>}
        {!logs.data?.items.length && !logs.isError && <p className="text-white/50">{task ? '等待任务日志。' : '还没有采集记录。'}</p>}
      </div>
    </Panel>
  </div>
}
