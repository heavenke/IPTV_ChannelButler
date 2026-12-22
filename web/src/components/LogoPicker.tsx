import { useQuery } from '@tanstack/react-query'
import { Check, ChevronDown, Image as ImageIcon, Search } from 'lucide-react'
import { useMemo, useState } from 'react'
import { clsx } from 'clsx'
import { Modal, Spinner } from './ui'
import { api } from '../lib/api'

export function LogoPicker({
  value,
  onChange,
  allowNone = true,
  placeholder = '未选择台标',
}: {
  value: number | null
  onChange: (value: number | null) => void
  allowNone?: boolean
  placeholder?: string
}) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const logos = useQuery({
    queryKey: ['logos', 'all'],
    queryFn: () => api.logos({ limit: 5000 }),
    staleTime: 5 * 60 * 1000,
  })
  const items = logos.data?.items || []
  const selected = items.find((logo) => logo.id === value) || null
  const filtered = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase()
    if (!needle) return items
    return items.filter((logo) => logo.name.toLocaleLowerCase().includes(needle))
  }, [items, query])

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="flex w-full items-center gap-3 rounded-xl border border-white/[0.09] bg-black/25 px-3.5 py-2.5 text-left outline-none transition hover:border-white/20 focus:border-signal-violet/60 focus:ring-2 focus:ring-signal-violet/15"
      >
        <span className="flex h-9 w-9 shrink-0 items-center justify-center overflow-hidden rounded-lg border border-white/[0.07] bg-white/[0.03]">
          {selected ? (
            <img src={selected.image_url} alt="" className="h-full w-full object-contain p-1" />
          ) : (
            <ImageIcon className="h-4 w-4 text-white/35" />
          )}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm text-white/90">
            {selected ? selected.name : placeholder}
          </span>
          <span className="mt-0.5 block text-xs text-white/45">
            {selected ? (selected.is_preset ? '预置台标' : '自定义台标') : '点击从台标库中选择'}
          </span>
        </span>
        <ChevronDown className="h-4 w-4 shrink-0 text-white/40" />
      </button>

      <Modal
        open={open}
        onClose={() => setOpen(false)}
        title="选择台标"
        description="按频道名或文件名搜索；也可以先不设置台标。"
        width="max-w-3xl"
      >
        <div className="relative">
          <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-white/40" />
          <input
            className="field pl-10"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="搜索台标名称或文件名"
            autoFocus
          />
        </div>
        {allowNone && (
          <button
            type="button"
            className={clsx(
              'mt-3 flex w-full items-center justify-between rounded-xl border px-3.5 py-2.5 text-sm transition',
              value === null
                ? 'border-signal-violet/40 bg-signal-violet/10 text-white'
                : 'border-white/[0.07] bg-white/[0.02] text-white/65 hover:bg-white/[0.05]',
            )}
            onClick={() => {
              onChange(null)
              setOpen(false)
            }}
          >
            不使用台标
            {value === null && <Check className="h-4 w-4 text-violet-200" />}
          </button>
        )}
        <div className="mt-3 flex items-center justify-between text-xs text-white/45">
          <span>
            {logos.isLoading ? '正在加载台标库…' : `匹配 ${filtered.length} / ${items.length} 个台标`}
          </span>
          {items.length > 0 && <span>最多显示前 160 个结果</span>}
        </div>
        <div className="mt-3 grid max-h-[52vh] grid-cols-3 gap-2 overflow-y-auto pr-1 sm:grid-cols-4 md:grid-cols-5">
          {logos.isLoading && (
            <div className="col-span-full flex items-center justify-center gap-2 py-12 text-sm text-white/55">
              <Spinner /> 加载台标库
            </div>
          )}
          {!logos.isLoading &&
            filtered.slice(0, 160).map((logo) => {
              const active = logo.id === value
              return (
                <button
                  key={logo.id}
                  type="button"
                  onClick={() => {
                    onChange(logo.id)
                    setOpen(false)
                  }}
                  className={clsx(
                    'group relative flex flex-col items-center gap-2 rounded-xl border p-2.5 text-center transition',
                    active
                      ? 'border-signal-violet/50 bg-signal-violet/10'
                      : 'border-white/[0.06] bg-white/[0.02] hover:border-white/15 hover:bg-white/[0.05]',
                  )}
                >
                  <span className="flex h-16 w-full items-center justify-center overflow-hidden rounded-lg bg-black/25">
                    <img
                      src={logo.image_url}
                      alt={logo.name}
                      loading="lazy"
                      className="max-h-full max-w-full object-contain p-1"
                    />
                  </span>
                  <span className="line-clamp-2 w-full text-xs leading-4 text-white/75">
                    {logo.name}
                  </span>
                  {active && (
                    <span className="absolute right-1.5 top-1.5 flex h-5 w-5 items-center justify-center rounded-full bg-signal-violet text-white">
                      <Check className="h-3 w-3" />
                    </span>
                  )}
                </button>
              )
            })}
          {!logos.isLoading && filtered.length === 0 && (
            <div className="col-span-full rounded-xl border border-dashed border-white/10 px-4 py-10 text-center text-sm text-white/50">
              没有找到匹配的台标
            </div>
          )}
        </div>
      </Modal>
    </>
  )
}
