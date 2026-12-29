import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Save } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { Badge, Panel, Spinner, Toggle } from '../components/ui'
import { api } from '../lib/api'
import type { IptvChannelOptions, IptvSettings } from '../lib/types'

export function IptvSyncPanel({ settings }: { settings: IptvSettings }) {
  const client = useQueryClient()
  const groups = useQuery({ queryKey: ['channel-library-groups'], queryFn: api.channelLibraryGroups })
  const [draft, setDraft] = useState<Partial<IptvChannelOptions>>({})
  const options = { ...settings.options, ...draft }
  const save = useMutation({
    mutationFn: api.updateIptvChannelOptions,
    onSuccess: (value) => {
      client.setQueryData(['iptv'], value)
      setDraft({})
      for (const key of ['channel-library', 'channel-library-groups', 'live-channels', 'live-groups', 'dashboard', 'sources']) {
        void client.invalidateQueries({ queryKey: [key] })
      }
      toast.success('频道同步设置已保存')
    },
    onError: (error: Error) => toast.error(error.message),
  })
  function update<K extends keyof IptvChannelOptions>(key: K, value: IptvChannelOptions[K]) {
    setDraft((previous) => ({ ...previous, [key]: value }))
  }
  const items = groups.data?.items ?? []
  const canSync = Object.keys(draft).length > 0 || settings.catalogue.channels > 0
  return (
    <Panel className="mt-5 p-4 sm:p-5">
      <div className="mb-4 flex items-center justify-between gap-2">
        <h2 className="text-base font-semibold">频道同步</h2>
        <Badge tone={settings.configured ? 'mint' : 'amber'}>{settings.configured ? '采集已配置' : '待配置 IPTV 采集'}</Badge>
      </div>
      <form onSubmit={(event) => { event.preventDefault(); if (canSync && !save.isPending) save.mutate(draft) }}>
        <fieldset disabled={save.isPending} className="grid gap-3 md:grid-cols-3">
          {(['multicast', 'rtsp'] as const).map((kind) => {
            const name = kind === 'multicast' ? '组播' : 'RTSP 单播'
            const selected = options[`${kind}_group`]
            return (
              <div key={kind} className="min-w-0 space-y-3 rounded-xl border border-white/10 p-3.5">
                <div className="flex items-center justify-between gap-2 text-sm">
                  <span>{name}线路</span>
                  <Toggle title={'同步' + name + '线路'} checked={options[`${kind}_enabled`]}
                    onChange={(value) => update(`${kind}_enabled`, value)} />
                </div>
                {options[`${kind}_enabled`] && <>
                  <label className="block">
                    <span className="field-label">{name}目标分组</span>
                    <select className="field h-11" value={items.some((group) => group.name === selected) ? selected : ''} onChange={(event) => update(`${kind}_group`, event.target.value)}>
                      <option value="">未分组</option>
                      {items.map((group) => <option key={group.id} value={group.name}>{group.name}</option>)}
                    </select>
                  </label>
                </>}
              </div>
            )
          })}
          <div className="rounded-xl border border-white/10 p-3.5">
            <div className="flex items-center justify-between gap-2 text-sm">
              <span>加入 EPG 节目单</span>
              <Toggle title="加入 EPG 节目单" checked={options.include_epg} onChange={(value) => update('include_epg', value)} />
            </div>
            <p className="mt-3 text-xs leading-5 text-white/55">开启后，采集到的 IPTV 节目将加入节目单。</p>
          </div>
        </fieldset>
        <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
          <p className="text-xs text-white/55">保存后，每类采集线路都会归入各自的目标分组。</p>
          <button type="submit" className="btn-signal" disabled={!canSync || save.isPending}>
            {save.isPending ? <Spinner /> : <Save size={15} />}保存同步设置
          </button>
        </div>
      </form>
    </Panel>
  )
}
