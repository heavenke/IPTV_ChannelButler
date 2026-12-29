import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Trash2, Unplug } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { api } from '../lib/api'
import { LiveSourceAddress } from './LiveSourceAddress'
import { Badge, ConfirmDialog, EmptyState, Modal, Skeleton } from './ui'

export function DisabledLiveSourcesDialog({ onClose, onRemoved }: { onClose: () => void; onRemoved: () => void }) {
  const client = useQueryClient()
  const [confirmation, setConfirmation] = useState<{ ids: number[]; description: string } | null>(null)
  const sources = useQuery({ queryKey: ['disabled-live-sources'], queryFn: api.disabledLiveSources })
  const items = sources.data?.items ?? []
  const remove = useMutation({
    mutationFn: api.deleteDisabledLiveSources,
    onSuccess: async ({ deleted, skipped }) => {
      setConfirmation(null)
      onRemoved()
      void client.invalidateQueries({ queryKey: ['iptv-channel-catalogue'] })
      await client.invalidateQueries({ queryKey: ['disabled-live-sources'] })
      if (skipped) toast.info(`已删除 ${deleted} 条，${skipped} 条状态已变化或已移除`)
      else toast.success(`已删除 ${deleted} 条线路`)
    },
    onError: (error: Error) => toast.error(error.message),
  })

  return (
    <>
      <Modal open closeButtonOnly onClose={onClose} title="已禁用线路" width="max-w-3xl"
        description="包括手动停用的线路，以及自动禁用频道中检测失效的线路。">
        {sources.isPending ? <Skeleton className="h-32" /> : sources.isError ? (
          <EmptyState icon={<Unplug size={20} />} title="加载失败"
            action={<button type="button" className="btn-ghost" onClick={() => sources.refetch()}>重试</button>} />
        ) : !items.length ? (
          <EmptyState icon={<Unplug size={20} />} title="没有可清理的线路" />
        ) : (
          <>
            <ul className="max-h-[52vh] divide-y divide-white/10 overflow-y-auto pr-2">
              {items.map((item) => {
                const name = item.label || item.channel_name
                return (
                  <li key={item.id} className="py-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex min-w-0 flex-wrap items-center gap-2">
                        <span className="text-sm font-semibold">{item.channel_name}</span>
                        <span className="text-xs text-white/55">{item.group_name || '未分组'}</span>
                        {item.label && <span className="text-xs text-white/75">{item.label}</span>}
                        <Badge tone={item.reason === 'manual' ? 'neutral' : 'rose'}>
                          {item.reason === 'manual' ? '手动停用' : '检测失效'}
                        </Badge>
                        {item.iptv_managed && <Badge tone="cyan">IPTV 采集</Badge>}
                      </div>
                      <button type="button" className="icon-btn hover:text-rose-200" aria-label={`删除 ${name}`}
                        title="删除线路" disabled={remove.isPending}
                        onClick={() => setConfirmation({ ids: [item.id], description: `确定删除「${name}」这条线路？` })}>
                        <Trash2 size={14} />
                      </button>
                    </div>
                    <LiveSourceAddress url={item.url} />
                  </li>
                )
              })}
            </ul>
            <div className="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-white/10 pt-3">
              <span className="text-xs text-white/55">共 {items.length} 条线路</span>
              <button type="button" className="btn-danger" disabled={remove.isPending}
                onClick={() => setConfirmation({ ids: items.map((item) => item.id), description: `确定删除当前列表中的 ${items.length} 条线路？` })}>
                <Trash2 size={14} />一键删除
              </button>
            </div>
          </>
        )}
      </Modal>
      <ConfirmDialog open={Boolean(confirmation)} title="删除已禁用线路"
        description={confirmation?.description} confirmLabel="确认删除" loading={remove.isPending}
        onCancel={() => { if (!remove.isPending) setConfirmation(null) }}
        onConfirm={() => { if (confirmation) remove.mutate(confirmation.ids) }} />
    </>
  )
}
