import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ChevronLeft, ChevronRight, ChevronUp, FolderCog, GripVertical, Pencil, Plus, Search, Trash2, Tv } from 'lucide-react'
import { useDeferredValue, useEffect, useRef, useState, type FormEvent } from 'react'
import { toast } from 'sonner'
import { clsx } from 'clsx'
import { allowDragOver, readDragId, writeDragId } from '../lib/drag'
import { LogoPicker } from '../components/LogoPicker'
import { ConfirmDialog, EmptyState, Modal, PageHeader, Panel, Skeleton, Spinner } from '../components/ui'
import { api, CatalogChannelNameConflict } from '../lib/api'
import type { CatalogChannel, CatalogGroup } from '../lib/types'

const PAGE_SIZE = 24
const libraryQueries = ['channel-library', 'channel-library-groups', 'live-channels', 'live-groups', 'channels', 'programs', 'dashboard']

export function ChannelLibraryPage() {
  const client = useQueryClient()
  const [search, setSearch] = useState('')
  const [group, setGroup] = useState('')
  const [page, setPage] = useState(1)
  const [editor, setEditor] = useState<CatalogChannel | null | undefined>()
  const [groupManager, setGroupManager] = useState(false)
  const [remove, setRemove] = useState<CatalogChannel | null>(null)
  const query = useDeferredValue(search.trim())
  const dragId = useRef<number | null>(null)
  const [drop, setDrop] = useState<{ id: number; placement: 'before' | 'after' } | null>(null)
  const sorting = group !== ''
  const pageSize = sorting ? 5000 : PAGE_SIZE
  const groupId = sorting && group !== 'ungrouped' ? Number(group) : null
  const catalogueKey = ['channel-library', query, group, page] as const

  const catalogue = useQuery({
    queryKey: catalogueKey,
    queryFn: () => api.channelLibrary({
      q: query || undefined,
      group_id: group && group !== 'ungrouped' ? Number(group) : undefined,
      ungrouped: group === 'ungrouped',
      limit: pageSize,
      offset: (page - 1) * pageSize,
    }),
  })
  const groups = useQuery({ queryKey: ['channel-library-groups'], queryFn: api.channelLibraryGroups })
  const items = catalogue.data?.items ?? []
  const total = catalogue.data?.total ?? 0
  const lastPage = Math.max(1, Math.ceil(total / pageSize))

  useEffect(() => {
    if (catalogue.data && page > lastPage) setPage(lastPage)
  }, [catalogue.data, lastPage, page])

  function refresh() {
    return Promise.all(libraryQueries.map((key) => client.invalidateQueries({ queryKey: [key] })))
  }

  async function channelSaved(item?: CatalogChannel) {
    if (!editor || !item) {
      setEditor(undefined)
      setPage(1)
      void refresh()
      return
    }

    const membershipChanged = editor.id !== item.id || editor.group_id !== item.group_id
    const mayLeaveSearch = query && editor.name !== item.name && !item.name.toLowerCase().includes(query.toLowerCase())
    const refreshPage = membershipChanged || mayLeaveSearch
    if (!refreshPage) await client.cancelQueries({ queryKey: catalogueKey, exact: true })
    for (const key of libraryQueries) {
      const refetchType = membershipChanged && key === 'channel-library-groups' ? 'active' : 'none'
      void client.invalidateQueries({ queryKey: [key], refetchType })
    }
    if (refreshPage) {
      // The membership or pagination can change after a move, merge, or a rename out of the search results.
      void catalogue.refetch()
    } else {
      client.setQueryData<Awaited<ReturnType<typeof api.channelLibrary>>>(catalogueKey, (current) => current && ({
        ...current,
        items: current.items.map((row) => row.id === item.id ? item : row),
      }))
    }
    setEditor(undefined)
  }

  const reorder = useMutation({
    mutationFn: api.reorderCatalogChannel,
    onSuccess: refresh,
    onError: (error: Error) => toast.error(error.message),
  })

  function move(channel: number, anchor: number, placement: 'before' | 'after') {
    if (sorting && !reorder.isPending && channel !== anchor) {
      reorder.mutate({ group_id: groupId, channel_id: channel, anchor_id: anchor, placement })
    }
  }

  function finishDrag() {
    dragId.current = null
    setDrop(null)
  }

  const removeChannel = useMutation({
    mutationFn: api.deleteCatalogChannel,
    onSuccess: () => { setRemove(null); refresh(); toast.success('频道已删除') },
    onError: (error: Error) => toast.error(error.message),
  })

  return (
    <div>
      <PageHeader title="频道库"
        actions={<>
          <button type="button" className="btn-ghost" onClick={() => setGroupManager(true)}><FolderCog size={15} />分组管理</button>
          <button type="button" className="btn-signal" onClick={() => setEditor(null)}><Plus size={15} />新建频道</button>
        </>}
      />
      <Panel className="overflow-hidden">
        <div className="flex flex-col gap-3 border-b border-white/10 p-4 sm:flex-row">
          <label className="relative sm:w-80">
            <Search size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-white/45" />
            <input className="field pl-9" type="search" aria-label="搜索频道" placeholder="搜索频道名称"
              value={search} onChange={(event) => { setSearch(event.target.value); setPage(1) }} />
          </label>
          <select className="field sm:w-48" aria-label="频道分组" value={group}
            onChange={(event) => { setGroup(event.target.value); setPage(1) }}>
            <option value="">全部分组</option>
            <option value="ungrouped">未分组</option>
            {(groups.data?.items ?? []).map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
        </div>
        {catalogue.isLoading ? <Skeleton className="m-4 h-48" /> : catalogue.isError ? (
          <EmptyState icon={<Tv size={18} />} title="频道库加载失败" action={<button type="button" className="btn-ghost" onClick={() => catalogue.refetch()}>重试</button>} />
        ) : !items.length ? (
          <EmptyState icon={<Tv size={18} />} title="没有匹配的频道" />
        ) : (
          <ul className="divide-y divide-white/[0.06]">
            {items.map((item, index) => (
              <li key={item.id}
                onDragOver={(event) => {
                  if (!sorting || reorder.isPending || dragId.current === null || dragId.current === item.id) return
                  allowDragOver(event)
                  const row = event.currentTarget.getBoundingClientRect()
                  setDrop({ id: item.id, placement: event.clientY < row.top + row.height / 2 ? 'before' : 'after' })
                }}
                onDrop={(event) => {
                  if (dragId.current === null) return
                  event.preventDefault()
                  const source = readDragId(event, dragId.current)
                  const row = event.currentTarget.getBoundingClientRect()
                  if (source !== null) move(source, item.id, event.clientY < row.top + row.height / 2 ? 'before' : 'after')
                  finishDrag()
                }}
                className={clsx('relative flex flex-wrap items-center justify-between gap-2 px-4 py-3',
                  drop?.id === item.id && (drop.placement === 'before'
                    ? 'before:absolute before:inset-x-4 before:top-0 before:h-0.5 before:bg-signal-cyan'
                    : 'after:absolute after:inset-x-4 after:bottom-0 after:h-0.5 after:bg-signal-cyan'))}>
                {sorting && <span className="inline-flex shrink-0 cursor-grab touch-none p-2 text-white/55 active:cursor-grabbing"
                  draggable={!reorder.isPending} title="拖动调整分发顺序"
                  onDragStart={(event) => {
                    dragId.current = item.id
                    writeDragId(event, item.id)
                  }}
                  onDragEnd={finishDrag}>
                  <GripVertical size={16} aria-hidden="true" />
                </span>}
                <div className="flex min-w-0 flex-1 items-center gap-3">
                  <span className="grid h-9 w-9 shrink-0 place-items-center overflow-hidden rounded-lg border border-white/10 bg-white/5 text-white/60">
                    {item.logo_id ? <img className="h-full w-full object-contain p-1" src={item.logo_image_url ?? '/api/logo/id/' + item.logo_id} alt="" loading="lazy" /> : <Tv size={16} aria-hidden="true" />}
                  </span>
                  <div className="min-w-0">
                    <div className="truncate text-sm font-semibold" title={item.name}>{item.name}</div>
                    <div className="truncate text-xs text-white/55">{item.group_name || '未分组'}</div>
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-1">
                  {sorting && <>
                    <button className="icon-btn" type="button" aria-label={'上移频道 ' + item.name} disabled={!index || reorder.isPending}
                      onClick={() => move(item.id, items[index - 1].id, 'before')}><ChevronUp size={15} /></button>
                    <button className="icon-btn" type="button" aria-label={'下移频道 ' + item.name} disabled={index >= items.length - 1 || reorder.isPending}
                      onClick={() => move(item.id, items[index + 1].id, 'after')}><ChevronDown size={15} /></button>
                  </>}
                  <button className="btn-ghost" type="button" aria-label={'编辑频道 ' + item.name} onClick={() => setEditor(item)}><Pencil size={14} />编辑</button>
                  <button className="icon-btn hover:text-rose-200" type="button" aria-label={'删除频道 ' + item.name} onClick={() => setRemove(item)}><Trash2 size={14} /></button>
                </div>
              </li>
            ))}
          </ul>
        )}
        {total > 0 && <div className="flex flex-wrap items-center gap-3 border-t border-white/10 p-4 text-xs text-white/60">
          <div className="flex items-center gap-2">
            <button type="button" className="icon-btn" aria-label="上一页" disabled={page <= 1} onClick={() => setPage(page - 1)}><ChevronLeft size={15} /></button>
            <span>{page} / {lastPage}</span>
            <button type="button" className="icon-btn" aria-label="下一页" disabled={page >= lastPage} onClick={() => setPage(page + 1)}><ChevronRight size={15} /></button>
          </div>
          <span>共 {total} 个频道</span>
          {sorting && <span>拖动频道可调整分发顺序</span>}
        </div>}
      </Panel>
      {editor !== undefined && <ChannelForm channel={editor} groups={groups.data?.items ?? []} onClose={() => setEditor(undefined)}
        onSaved={channelSaved} />}
      {groupManager && <GroupForm groups={groups.data?.items ?? []} onClose={() => setGroupManager(false)}
        onReorder={refresh} onChange={() => { setGroup(''); setPage(1); return refresh() }} />}
      <ConfirmDialog open={Boolean(remove)} title="删除频道" description={'确认删除「' + (remove?.name ?? '') + '」？'}
        confirmLabel="删除" loading={removeChannel.isPending} onCancel={() => setRemove(null)}
        onConfirm={() => { if (remove) removeChannel.mutate(remove.id) }} />
    </div>
  )
}

function ChannelForm({ channel, groups, onClose, onSaved }: {
  channel: CatalogChannel | null
  groups: CatalogGroup[]
  onClose: () => void
  onSaved: (item?: CatalogChannel) => Promise<void>
}) {
  const [name, setName] = useState(channel?.name ?? '')
  const [groupId, setGroupId] = useState(channel?.group_id ?? null)
  const [logo, setLogo] = useState(channel?.logo_id ?? null)
  const [mergeTarget, setMergeTarget] = useState<CatalogChannelNameConflict['target'] | null>(null)
  const save = useMutation({
    mutationFn: async (targetId?: number) => {
      const payload = { name: name.trim(), group_id: groupId, ...(channel && logo === channel.logo_id ? {} : { logo_id: logo }) }
      if (channel) {
        const result = await api.updateCatalogChannel(channel.id, { ...payload, merge_target_id: targetId })
        return result.item
      }
      await api.createCatalogChannel(payload)
    },
    onSuccess: (item, targetId) => {
      toast.success(targetId === undefined ? '频道已保存' : '频道已合并')
      return onSaved(item)
    },
    onError: (error: Error) => {
      if (error instanceof CatalogChannelNameConflict) setMergeTarget(error.target)
      else { setMergeTarget(null); toast.error(error.message) }
    },
  })
  if (mergeTarget) {
    return (
      <ConfirmDialog open title="合并频道" tone="primary" confirmLabel="确认合并" loading={save.isPending}
        description={`「${mergeTarget.group_name ?? '未分组'}」已有「${mergeTarget.name}」。合并后保留原分组，并将「${channel?.name}」的线路和节目单归入「${mergeTarget.name}」。`}
        onCancel={() => { if (!save.isPending) setMergeTarget(null) }}
        onConfirm={() => save.mutate(mergeTarget.id)} />
    )
  }
  return (
    <Modal open onClose={onClose} title={channel ? '编辑频道' : '新建频道'} width="max-w-lg">
      <form className="space-y-4" onSubmit={(event) => { event.preventDefault(); if (name.trim()) save.mutate() }}>
        <label className="block"><span className="field-label">频道名称</span>
          <input className="field" required maxLength={200} value={name} onChange={(event) => setName(event.target.value)} />
        </label>
        <label className="block"><span className="field-label">所属分组</span>
          <select className="field" value={groupId ?? ''} onChange={(event) => setGroupId(event.target.value ? Number(event.target.value) : null)}>
            <option value="">未分组</option>
            {groups.map((group) => <option key={group.id} value={group.id}>{group.name}</option>)}
          </select>
        </label>
        <div><span className="field-label">频道台标</span><LogoPicker value={logo} onChange={setLogo} /></div>
        <div className="flex justify-end gap-2">
          <button type="button" className="btn-ghost" onClick={onClose}>取消</button>
          <button type="submit" className="btn-signal" disabled={!name.trim() || save.isPending}>
            {save.isPending && <Spinner />}保存
          </button>
        </div>
      </form>
    </Modal>
  )
}

function GroupForm({ groups, onClose, onChange, onReorder }: {
  groups: CatalogGroup[]
  onClose: () => void
  onChange: () => Promise<unknown>
  onReorder: () => Promise<unknown>
}) {
  const [name, setName] = useState('')
  const [editing, setEditing] = useState<number | null>(null)
  const [target, setTarget] = useState<CatalogGroup | null>(null)
  const draggedId = useRef<number | null>(null)
  const [drop, setDrop] = useState<{ id: number; placement: 'before' | 'after' } | null>(null)
  const action = useMutation({
    mutationFn: async (operation: 'save' | 'delete' | number[]) => {
      if (Array.isArray(operation)) return api.reorderLiveGroups(operation)
      if (operation === 'delete' && target) return api.deleteCatalogGroup(target.id)
      if (editing !== null) return api.updateLiveGroup(editing, { name: name.trim() })
      return api.createLiveGroup({ name: name.trim() })
    },
    onSuccess: (_result, operation) => {
      if (Array.isArray(operation)) return onReorder()
      setName('')
      setEditing(null)
      setTarget(null)
      return onChange()
    },
    onError: (error: Error) => toast.error(error.message),
  })

  function move(source: number, anchor: number, placement: 'before' | 'after') {
    if (source === anchor || action.isPending) return
    const ids = groups.map((item) => item.id)
    const index = ids.indexOf(source)
    if (index < 0 || !ids.includes(anchor)) return
    ids.splice(index, 1)
    const next = ids.indexOf(anchor) + (placement === 'after' ? 1 : 0)
    if (next === index) return
    ids.splice(next, 0, source)
    action.mutate(ids)
  }

  function finishDrag() {
    draggedId.current = null
    setDrop(null)
  }

  return (
    <Modal open closeButtonOnly onClose={onClose} title="分组管理" width="max-w-xl" description="拖动分组可调整直播分发顺序。">
      <form className="mb-3 flex gap-2" onSubmit={(event: FormEvent) => { event.preventDefault(); if (name.trim()) action.mutate('save') }}>
        <input className="field" aria-label="分组名称" maxLength={160} placeholder="分组名称" value={name} onChange={(event) => setName(event.target.value)} required />
        <button className="btn-signal shrink-0" type="submit" disabled={!name.trim() || action.isPending}>{editing === null ? '新增分组' : '保存名称'}</button>
      </form>
      <ul className="max-h-80 divide-y divide-white/10 overflow-y-auto">
        {groups.map((item, index) => <li key={item.id}
          onDragOver={(event) => {
            if (draggedId.current === null || draggedId.current === item.id || action.isPending) return
            allowDragOver(event)
            const row = event.currentTarget.getBoundingClientRect()
            const placement = event.clientY < row.top + row.height / 2 ? 'before' : 'after'
            setDrop((previous) => previous?.id === item.id && previous.placement === placement ? previous : { id: item.id, placement })
          }}
          onDrop={(event) => {
            if (draggedId.current === null) return
            event.preventDefault()
            const source = readDragId(event, draggedId.current)
            const row = event.currentTarget.getBoundingClientRect()
            if (source !== null) move(source, item.id, event.clientY < row.top + row.height / 2 ? 'before' : 'after')
            finishDrag()
          }}
          className={clsx('relative flex items-center justify-between gap-2 py-2',
            drop?.id === item.id && (drop.placement === 'before'
              ? 'before:absolute before:inset-x-0 before:top-0 before:h-0.5 before:bg-signal-cyan'
              : 'after:absolute after:inset-x-0 after:bottom-0 after:h-0.5 after:bg-signal-cyan'))}>
          <div className="flex min-w-0 flex-1 items-center gap-2">
            {groups.length > 1 && <span className="inline-flex shrink-0 cursor-grab touch-none p-2 text-white/55 active:cursor-grabbing"
              draggable={!action.isPending} title="拖动调整分组顺序"
              onDragStart={(event) => {
                draggedId.current = item.id
                writeDragId(event, item.id)
              }}
              onDragEnd={finishDrag}>
              <GripVertical size={16} aria-hidden="true" />
            </span>}
            <div className="min-w-0"><p className="truncate text-sm">{item.name}</p><p className="text-xs text-white/55">{item.channel_count} 个频道</p></div>
          </div>
          <div className="flex shrink-0 gap-1">
            <button className="icon-btn" type="button" aria-label={'上移分组 ' + item.name} onClick={() => move(item.id, groups[index - 1].id, 'before')} disabled={index === 0 || action.isPending}><ChevronUp size={14} /></button>
            <button className="icon-btn" type="button" aria-label={'下移分组 ' + item.name} onClick={() => move(item.id, groups[index + 1].id, 'after')} disabled={index === groups.length - 1 || action.isPending}><ChevronDown size={14} /></button>
            <button className="icon-btn" type="button" aria-label={'重命名分组 ' + item.name} onClick={() => { setEditing(item.id); setName(item.name) }}><Pencil size={14} /></button>
            <button className="icon-btn hover:text-rose-200" type="button" aria-label={'删除分组 ' + item.name} onClick={() => setTarget(item)}><Trash2 size={14} /></button>
          </div>
        </li>)}
      </ul>
      <ConfirmDialog open={Boolean(target)} title="删除分组"
        description={'删除「' + (target?.name ?? '') + '」后，组内频道将归为未分组。'}
        confirmLabel="删除分组" loading={action.isPending} onCancel={() => setTarget(null)} onConfirm={() => action.mutate('delete')} />
    </Modal>
  )
}
