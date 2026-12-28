import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, Globe2, Plus, Search, ShieldCheck } from 'lucide-react'
import { useRef, useState } from 'react'
import { toast } from 'sonner'
import { Badge, EmptyState, Modal, Skeleton, Spinner } from './ui'
import { api } from '../lib/api'

export function AddSourceMenu({ addOfficial, addCustom }: { addOfficial: () => void; addCustom: () => void }) {
  const menu = useRef<HTMLDetailsElement>(null)
  const close = () => { if (menu.current) menu.current.open = false }

  return (
    <details ref={menu} className="relative inline-block text-left"
      onBlur={(event) => { if (!event.currentTarget.contains(event.relatedTarget)) close() }}
      onKeyDown={(event) => { if (event.key === 'Escape') { close(); menu.current?.querySelector('summary')?.focus() } }}>
      <summary className="btn-signal cursor-pointer list-none [&::-webkit-details-marker]:hidden">
        <Plus size={15} aria-hidden="true" />添加节目源<ChevronDown size={14} aria-hidden="true" />
      </summary>
      <div className="absolute right-0 top-full z-20 mt-1.5 w-36 rounded-xl border border-white/10 bg-ink-800 p-1.5 shadow-panel">
        <button type="button" className="flex w-full items-center gap-2 rounded-md px-2 py-2 text-sm hover:bg-white/10"
          onClick={() => { close(); addOfficial() }}><ShieldCheck size={15} aria-hidden="true" />官方节目源</button>
        <button type="button" className="flex w-full items-center gap-2 rounded-md px-2 py-2 text-sm hover:bg-white/10"
          onClick={() => { close(); addCustom() }}><Globe2 size={15} aria-hidden="true" />第三方节目源</button>
      </div>
    </details>
  )
}

export function OfficialSourcesDialog({ onClose }: { onClose: () => void }) {
  const client = useQueryClient()
  const catalogue = useQuery({ queryKey: ['official-sources'], queryFn: api.officialSources })
  const [query, setQuery] = useState('')
  const [selected, setSelected] = useState<string[]>([])
  const save = useMutation({
    mutationFn: api.addOfficialSources,
    onSuccess: async ({ added }) => {
      await Promise.all(['sources', 'official-sources', 'dashboard', 'channels', 'channel-library', 'channel-library-groups']
        .map((key) => client.invalidateQueries({ queryKey: [key] })))
      toast.success(added.length ? '已添加 ' + added.length + ' 个官方节目源' : '选中的节目源已添加')
      onClose()
    },
    onError: (error: Error) => toast.error(error.message),
  })
  const needle = query.trim().toLocaleLowerCase()
  const options = (catalogue.data?.items ?? []).filter((item) => !needle ||
    (item.name + ' ' + item.description).toLocaleLowerCase().includes(needle))

  return (
    <Modal open onClose={() => { if (!save.isPending) onClose() }} title="添加官方节目源" width="max-w-2xl">
      <label className="relative mb-3 block">
        <Search size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-white/45" />
        <input type="search" className="field pl-9" aria-label="搜索官方节目源" placeholder="搜索官方节目源" value={query} onChange={(event) => setQuery(event.target.value)} />
      </label>
      {catalogue.isLoading ? <Skeleton className="h-40" /> : catalogue.isError ? (
        <EmptyState icon={<ShieldCheck size={18} />} title="官方目录加载失败" action={<button type="button" className="btn-ghost" onClick={() => catalogue.refetch()}>重试</button>} />
      ) : options.length ? (
        <ul className="max-h-[48vh] divide-y divide-white/10 overflow-auto rounded-xl border border-white/10">
          {options.map((item) => (
            <li key={item.key}>
              <label className="flex items-start gap-3 px-3 py-3 hover:bg-white/5">
                <input type="checkbox" className="mt-0.5 h-4 w-4 shrink-0 accent-[#638ffa]" aria-label={'选择 ' + item.name}
                  disabled={item.added || save.isPending} checked={item.added || selected.includes(item.key)}
                  onChange={(event) => setSelected((current) => event.target.checked
                    ? [...current, item.key] : current.filter((key) => key !== item.key))} />
                <span className="min-w-0 flex-1">
                  <span className="block text-sm font-medium text-white/90">{item.name}</span>
                  <span className="mt-1 block text-xs leading-5 text-white/60">{item.description}</span>
                </span>
                {item.added && <Badge>已添加</Badge>}
              </label>
            </li>
          ))}
        </ul>
      ) : <EmptyState icon={<ShieldCheck size={18} />} title="没有匹配的官方节目源" />}
      <div className="mt-4 flex flex-wrap items-center justify-between gap-2">
        <span className="text-xs text-white/60">已选 {selected.length} 个</span>
        <div className="flex items-center gap-2">
          <button type="button" className="btn-ghost" disabled={save.isPending} onClick={onClose}>取消</button>
          <button type="button" className="btn-signal" disabled={!selected.length || save.isPending} onClick={() => save.mutate(selected)}>
            {save.isPending ? <Spinner /> : <Plus size={15} />}添加所选节目源
          </button>
        </div>
      </div>
    </Modal>
  )
}
