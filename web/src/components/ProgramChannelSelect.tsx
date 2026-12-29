import { useQuery } from '@tanstack/react-query'
import { clsx } from 'clsx'
import { Check, ChevronDown } from 'lucide-react'
import { useDeferredValue, useEffect, useId, useRef, useState, type KeyboardEvent } from 'react'
import { api } from '../lib/api'
import type { Channel } from '../lib/types'

type ChannelOption = Pick<Channel, 'id' | 'name'>

export function ProgramChannelSelect({ channels, total, loading, failed, value, label, onChange }: {
  channels: ChannelOption[]
  total: number
  loading: boolean
  failed: boolean
  value: string
  label: string
  onChange: (channel: ChannelOption | null) => void
}) {
  const listId = useId()
  const input = useRef<HTMLInputElement>(null)
  const [open, setOpen] = useState(false)
  const [search, setSearch] = useState('')
  const [highlighted, setHighlighted] = useState(-1)
  const needle = search.trim().toLowerCase()
  const deferredNeedle = useDeferredValue(needle)
  const lookupNeeded = total > channels.length && Boolean(needle)
  const lookup = useQuery({
    queryKey: ['channels', 'programme-options', deferredNeedle],
    queryFn: () => api.channels({ q: deferredNeedle, limit: 100, with_programmes: true }),
    enabled: open && lookupNeeded && Boolean(deferredNeedle),
  })
  const usingLookup = lookupNeeded && needle === deferredNeedle
  const channelOptions = usingLookup ? lookup.data?.items ?? channels : channels
  const matches = needle ? channelOptions.filter((channel) => channel.name.toLowerCase().includes(needle)) : channelOptions
  const options = needle ? matches : [null, ...matches]
  const activeIndex = Math.min(highlighted, options.length - 1)
  const activeId = open && activeIndex >= 0 ? `${listId}-${activeIndex}` : undefined
  const searching = loading || (lookupNeeded && (!usingLookup || lookup.isFetching))

  useEffect(() => {
    if (activeId) document.getElementById(activeId)?.scrollIntoView({ block: 'nearest' })
  }, [activeId])

  function close() {
    setOpen(false)
    setSearch('')
    setHighlighted(-1)
  }

  function select(channel: ChannelOption | null) {
    onChange(channel)
    close()
  }

  function handleKey(event: KeyboardEvent<HTMLInputElement>) {
    if (event.nativeEvent.isComposing) return
    if (event.key === 'Escape' && open) {
      event.preventDefault()
      close()
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      setOpen(true)
      setHighlighted(event.key === 'ArrowDown'
        ? Math.min(activeIndex + 1, options.length - 1)
        : activeIndex < 0 ? options.length - 1 : Math.max(0, activeIndex - 1))
    } else if (event.key === 'Enter' && open && (activeIndex >= 0 || (needle && options.length))) {
      event.preventDefault()
      select(options[Math.max(activeIndex, 0)])
    }
  }

  return (
    <div className="relative w-[180px] max-w-full" onBlur={(event) => {
      if (!event.currentTarget.contains(event.relatedTarget)) close()
    }}>
      <input
        ref={input}
        type="text"
        role="combobox"
        aria-label="搜索频道"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-autocomplete="list"
        aria-activedescendant={activeId}
        autoComplete="off"
        className={clsx('field truncate pr-8 text-xs', !open && 'placeholder:text-white/90')}
        placeholder={open ? '输入频道名' : label}
        value={search}
        onFocus={() => setOpen(true)}
        onClick={() => setOpen(true)}
        onChange={(event) => {
          setSearch(event.target.value)
          setHighlighted(-1)
          setOpen(true)
        }}
        onKeyDown={handleKey}
      />
      <button
        type="button"
        aria-label={open ? '收起频道列表' : '展开频道列表'}
        tabIndex={-1}
        className="absolute inset-y-0 right-0 flex w-8 items-center justify-center text-white/65 hover:text-white"
        onMouseDown={(event) => event.preventDefault()}
        onClick={() => {
          if (open) close()
          else {
            input.current?.focus()
            setOpen(true)
          }
        }}
      >
        <ChevronDown className={clsx('h-4 w-4', open && 'rotate-180')} aria-hidden="true" />
      </button>
      {open && (
        <div className="absolute inset-x-0 top-full z-20 mt-1.5 rounded-xl border border-white/10 bg-ink-850 p-1 shadow-panel">
          <ul id={listId} role="listbox" aria-label="频道搜索结果" className="max-h-60 overflow-y-auto">
            {options.map((channel, index) => {
              const name = channel?.name ?? '全部频道'
              const selected = value === (channel ? String(channel.id) : '')
              return (
                <li
                  key={channel?.id ?? 'all'}
                  id={`${listId}-${index}`}
                  role="option"
                  aria-selected={selected}
                  title={name}
                  className={clsx('flex cursor-pointer items-center gap-1.5 rounded-md px-2 py-2 text-xs hover:bg-white/10',
                    index === activeIndex && 'bg-white/10', selected && 'text-violet-200')}
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => select(channel)}
                >
                  <span className="min-w-0 flex-1 truncate">{name}</span>
                  {selected && <Check className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />}
                </li>
              )
            })}
          </ul>
          {matches.length === 0 && (
            <p role="status" className="px-2 py-2 text-xs text-white/60">
              {searching ? '正在搜索频道…' : failed || (usingLookup && lookup.isError) ? '频道加载失败' : '没有匹配的频道'}
            </p>
          )}
        </div>
      )}
    </div>
  )
}
