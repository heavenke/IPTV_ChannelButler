import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Clock3, RadioTower, Save } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'
import { Badge, Panel, Skeleton, Spinner, Toggle } from '../components/ui'
import { api } from '../lib/api'
import { dateTime } from '../lib/format'
import type { IptvSchedule, IptvSettings } from '../lib/types'

export function IptvSchedulePanel() {
  const settings = useQuery({ queryKey: ['settings'], queryFn: api.settings })
  const enabled = settings.data?.iptv_collection_enabled === true
  const config = useQuery({ queryKey: ['iptv'], queryFn: api.iptvSettings, enabled })
  if (!enabled) return null
  return (
    <Panel className="mt-5 p-5 sm:p-6">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <h2 className="flex items-center gap-2 font-display text-[21px] font-semibold tracking-tight">
          <RadioTower size={17} className="text-cyan-200" aria-hidden="true" />
          IPTV定时采集
        </h2>
        {config.data?.options.schedule_enabled && <Badge tone="mint">每 {config.data.options.interval_hours} 小时</Badge>}
      </div>
      {config.data ? <ScheduleForm settings={config.data} />
        : config.isError ? <button type="button" className="btn-ghost" onClick={() => config.refetch()}>重试读取采集配置</button>
          : <Skeleton className="h-24" />}
    </Panel>
  )
}

function ScheduleForm({ settings }: { settings: IptvSettings }) {
  const client = useQueryClient()
  const [draft, setDraft] = useState<IptvSchedule | null>(null)
  const plan = draft ?? settings.options
  const save = useMutation({
    mutationFn: api.updateIptvSchedule,
    onSuccess: (result) => {
      client.setQueryData(['iptv'], result)
      void client.invalidateQueries({ queryKey: ['dashboard'] })
      setDraft(null)
      toast.success('IPTV 定时采集设置已保存')
    },
    onError: (error: Error) => toast.error(error.message),
  })
  if (!settings.configured) return <div className="flex flex-wrap items-center gap-3 text-sm text-white/65">
    <span>请先保存 IPTV 鉴权配置。</span><Link to="/iptv" className="btn-ghost">打开 IPTV 采集</Link>
  </div>

  return <form onSubmit={(event) => { event.preventDefault(); if (draft) save.mutate(draft) }}>
    <fieldset disabled={save.isPending} className="grid gap-3 lg:grid-cols-3">
      <div className="flex items-center justify-between gap-3 rounded-xl border border-white/10 bg-white/[0.025] p-4">
        <span className="text-sm">定时采集</span>
        <Toggle title="IPTV 定时采集" checked={plan.schedule_enabled}
          onChange={(value) => setDraft({ schedule_enabled: value, interval_hours: plan.interval_hours })} />
      </div>
      <label className="block rounded-xl border border-white/10 bg-white/[0.025] p-4">
        <span className="field-label">采集间隔（小时）</span>
        <input type="number" min={1} max={168} step={1} required className="field" value={plan.interval_hours || ''}
          onChange={(event) => setDraft({ schedule_enabled: plan.schedule_enabled, interval_hours: Number(event.target.value) })} />
      </label>
      <div className="flex flex-col justify-center gap-1.5 rounded-xl border border-white/10 bg-white/[0.025] p-4">
        <div className="flex items-center gap-2 text-sm"><Clock3 size={15} aria-hidden="true" />下次采集</div>
        <span className="text-xs text-white/65">{settings.next_run_at ? dateTime(settings.next_run_at) : '尚未安排'}</span>
      </div>
    </fieldset>
    <div className="mt-4 flex justify-end">
      <button type="submit" className="btn-signal" disabled={!draft || save.isPending}>{save.isPending ? <Spinner /> : <Save size={15} />}保存定时设置</button>
    </div>
  </form>
}
