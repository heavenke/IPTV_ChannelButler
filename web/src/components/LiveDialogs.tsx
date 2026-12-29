import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ChevronUp, GripVertical, Pencil, Plus, Trash2 } from 'lucide-react'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { toast } from 'sonner'
import { clsx } from 'clsx'
import { Modal, Spinner, Toggle } from './ui'
import { LogoPicker } from './LogoPicker'
import { api, LiveChannelNameConflict } from '../lib/api'
import { allowDragOver, readDragId, writeDragId } from '../lib/drag'
import type { LiveChannel, LiveChannelMergeTarget, LiveGroup, LiveSource } from '../lib/types'

function invalidateLive(queryClient: ReturnType<typeof useQueryClient>) {
  queryClient.invalidateQueries({ queryKey: ['live-groups'] })
  queryClient.invalidateQueries({ queryKey: ['live-channels'] })
  queryClient.invalidateQueries({ queryKey: ['channel-library'] })
  queryClient.invalidateQueries({ queryKey: ['channel-library-groups'] })
  queryClient.invalidateQueries({ queryKey: ['iptv-channel-catalogue'] })
  queryClient.invalidateQueries({ queryKey: ['dashboard'] })
  queryClient.invalidateQueries({ queryKey: ['settings'] })
  queryClient.invalidateQueries({ queryKey: ['logos', 'all'] })
}

function groupStatus(group: LiveGroup): { label: string; tone: string } {
  if (!group.enabled) return { label: '已关闭', tone: 'text-white/55' }
  if (group.auto_disabled) return { label: '自动禁用', tone: 'text-rose-200' }
  return { label: '正常', tone: 'text-emerald-200' }
}

export function GroupManagerDialog({
  open,
  groups,
  channelCount,
  onClose,
  onDelete,
  onDeleteAll,
}: {
  open: boolean
  groups: LiveGroup[]
  channelCount: number
  onClose: () => void
  onDelete: (group: LiveGroup) => void
  onDeleteAll: () => void
}) {
  const queryClient = useQueryClient()
  const [newName, setNewName] = useState('')
  const [editingId, setEditingId] = useState<number | null>(null)
  const [editingName, setEditingName] = useState('')
  const [pending, setPending] = useState<string | null>(null)
  const [draggingId, setDraggingId] = useState<number | null>(null)
  const [dragOverId, setDragOverId] = useState<number | null>(null)
  const draggingIdRef = useRef<number | null>(null)

  const create = useMutation({
    mutationFn: () => api.createLiveGroup({ name: newName.trim() }),
    onSuccess: () => {
      setNewName('')
      invalidateLive(queryClient)
      toast.success('频道分组已创建')
    },
    onError: (error: Error) => toast.error(error.message),
  })
  const update = useMutation({
    mutationFn: ({ id, payload }: { id: number; payload: { name?: string; enabled?: boolean } }) =>
      api.updateLiveGroup(id, payload),
    onSuccess: () => {
      setEditingId(null)
      invalidateLive(queryClient)
    },
    onError: (error: Error) => toast.error(error.message),
  })
  const reorder = useMutation({
    mutationFn: (ids: number[]) => api.reorderLiveGroups(ids),
    onSuccess: () => invalidateLive(queryClient),
    onError: (error: Error) => toast.error(error.message),
  })

  const submitCreate = (event: FormEvent) => {
    event.preventDefault()
    if (!newName.trim()) return toast.error('请输入分组名称')
    create.mutate()
  }

  const move = (index: number, direction: -1 | 1) => {
    const target = index + direction
    if (target < 0 || target >= groups.length) return
    const ids = groups.map((group) => group.id)
    ;[ids[index], ids[target]] = [ids[target], ids[index]]
    setPending(`group-${groups[index].id}`)
    reorder.mutate(ids, { onSettled: () => setPending(null) })
  }

  const dropOn = (sourceId: number, targetId: number) => {
    if (sourceId === targetId) return
    const ids = groups.map((group) => group.id)
    const from = ids.indexOf(sourceId)
    const to = ids.indexOf(targetId)
    if (from < 0 || to < 0) return
    const [moved] = ids.splice(from, 1)
    ids.splice(to, 0, moved)
    setPending(`group-${sourceId}`)
    reorder.mutate(ids, { onSettled: () => setPending(null) })
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="频道分组管理"
      description="分组顺序决定频道库与直播分发的分组顺序；按住分组行拖动即可排序，也可使用上下箭头。分组内全部频道失效时会自动暂时禁用。"
      width="max-w-2xl"
    >
      <form className="flex gap-2" onSubmit={submitCreate}>
        <input
          className="field"
          value={newName}
          onChange={(event) => setNewName(event.target.value)}
          placeholder="新建分组名称，例如：央视频道"
        />
        <button type="submit" className="btn-signal shrink-0" disabled={create.isPending}>
          {create.isPending ? <Spinner /> : <Plus className="h-3.5 w-3.5" />}
          添加分组
        </button>
        <button
          type="button"
          className="btn-danger shrink-0"
          onClick={onDeleteAll}
          disabled={channelCount === 0 && groups.length === 0}
          title="清空全部频道，可选择是否同时删除分组"
        >
          <Trash2 className="h-3.5 w-3.5" />
          全部删除
        </button>
      </form>

      <div className="mt-4 max-h-[52vh] space-y-2 overflow-y-auto pr-1">
        {groups.length === 0 && (
          <div className="rounded-xl border border-dashed border-white/10 px-4 py-8 text-center text-sm text-white/50">
            还没有频道分组
          </div>
        )}
        {groups.map((group, index) => {
          const editing = editingId === group.id
          const status = groupStatus(group)
          const busy = pending === `group-${group.id}`
          return (
            <div
              key={group.id}
              data-group-id={group.id}
              draggable={!editing && !reorder.isPending}
              onDragStart={(event) => {
                const target = event.target
                if (
                  target instanceof Element &&
                  target.closest('button, input, textarea, select')
                ) {
                  event.preventDefault()
                  return
                }
                draggingIdRef.current = group.id
                writeDragId(event, group.id)
                setDraggingId(group.id)
                setDragOverId(null)
              }}
              onDragEnd={() => {
                draggingIdRef.current = null
                setDraggingId(null)
                setDragOverId(null)
              }}
              onDragEnter={(event) => {
                if (
                  draggingIdRef.current === null ||
                  draggingIdRef.current === group.id
                ) {
                  return
                }
                allowDragOver(event)
              }}
              onDragOver={(event) => {
                if (
                  draggingIdRef.current === null ||
                  draggingIdRef.current === group.id
                ) {
                  return
                }
                allowDragOver(event)
                setDragOverId(group.id)
              }}
              onDrop={(event) => {
                event.preventDefault()
                const sourceId = readDragId(event, draggingIdRef.current)
                draggingIdRef.current = null
                setDraggingId(null)
                setDragOverId(null)
                if (sourceId !== null && sourceId !== group.id) {
                  dropOn(sourceId, group.id)
                }
              }}
              className={clsx(
                'flex select-none items-center gap-2 rounded-xl border border-white/[0.06] bg-white/[0.02] px-3 py-2.5 transition',
                draggingId === group.id && 'opacity-45',
                dragOverId === group.id &&
                  draggingId !== group.id &&
                  'border-signal-violet/45 bg-signal-violet/[0.06]',
              )}
            >
              <span
                title="拖动排序"
                className="flex h-8 w-6 shrink-0 cursor-grab items-center justify-center text-white/40 transition hover:text-white/80 active:cursor-grabbing"
              >
                <GripVertical className="h-4 w-4" />
              </span>
              <div className="flex flex-col">
                <button
                  type="button"
                  className="text-white/35 transition hover:text-white/80 disabled:opacity-20"
                  onClick={() => move(index, -1)}
                  disabled={index === 0 || reorder.isPending || busy}
                  title="上移分组"
                >
                  <ChevronUp className="h-4 w-4" />
                </button>
                <button
                  type="button"
                  className="text-white/35 transition hover:text-white/80 disabled:opacity-20"
                  onClick={() => move(index, 1)}
                  disabled={index === groups.length - 1 || reorder.isPending || busy}
                  title="下移分组"
                >
                  <ChevronDown className="h-4 w-4" />
                </button>
              </div>

              {editing ? (
                <div className="flex min-w-0 flex-1 items-center gap-2">
                  <input
                    className="field py-2"
                    value={editingName}
                    onChange={(event) => setEditingName(event.target.value)}
                    autoFocus
                  />
                  <button
                    type="button"
                    className="btn-signal shrink-0 px-3 py-2"
                    disabled={update.isPending}
                    onClick={() =>
                      update.mutate({
                        id: group.id,
                        payload: { name: editingName.trim() },
                      })
                    }
                  >
                    保存
                  </button>
                  <button
                    type="button"
                    className="btn-ghost shrink-0 px-3 py-2"
                    onClick={() => setEditingId(null)}
                  >
                    取消
                  </button>
                </div>
              ) : (
                <>
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-sm font-medium text-white/88">{group.name}</div>
                    <div className="mt-0.5 flex items-center gap-2 text-xs">
                      <span className={status.tone}>{status.label}</span>
                      <span className="text-white/30">·</span>
                      <span className="text-white/45">
                        {group.channel_count ?? 0} 个频道 / {group.alive_channel_count ?? 0} 个正常
                      </span>
                    </div>
                  </div>
                  <Toggle
                    checked={group.enabled}
                    onChange={(value) =>
                      update.mutate({ id: group.id, payload: { enabled: value } })
                    }
                    disabled={update.isPending}
                    title={group.enabled ? '关闭分组' : '启用分组'}
                  />
                  <button
                    type="button"
                    className="icon-btn h-8 w-8"
                    title="重命名"
                    onClick={() => {
                      setEditingId(group.id)
                      setEditingName(group.name)
                    }}
                  >
                    <Pencil className="h-3.5 w-3.5" />
                  </button>
                  <button
                    type="button"
                    className="icon-btn h-8 w-8 hover:border-signal-rose/30 hover:text-rose-200"
                    title="删除分组"
                    onClick={() => onDelete(group)}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </>
              )}
            </div>
          )
        })}
      </div>
    </Modal>
  )
}

export function DeleteAllLiveDialog({
  open,
  channelCount,
  sourceCount,
  groupCount,
  loading,
  onClose,
  onConfirm,
}: {
  open: boolean
  channelCount: number
  sourceCount: number
  groupCount: number
  loading: boolean
  onClose: () => void
  onConfirm: (includeGroups: boolean) => void
}) {
  const [includeGroups, setIncludeGroups] = useState(
    channelCount === 0 && groupCount > 0,
  )

  useEffect(() => {
    if (open) setIncludeGroups(channelCount === 0 && groupCount > 0)
  }, [open, channelCount, groupCount])

  const nothingToDelete = channelCount === 0 && (!includeGroups || groupCount === 0)

  return (
    <Modal
      open={open}
      onClose={() => {
        if (!loading) onClose()
      }}
      title="全部删除"
      description="清空当前直播库；此操作不可恢复。"
      width="max-w-md"
    >
      <div className="space-y-4">
        <div className="rounded-xl border border-signal-rose/20 bg-signal-rose/[0.05] px-3.5 py-3 text-sm leading-6 text-rose-100/85">
          将删除 <span className="font-semibold text-white/90">{channelCount}</span>{' '}
          个频道和{' '}
          <span className="font-semibold text-white/90">{sourceCount}</span>{' '}
          条直播线路。请选择是否同时删除分组。
        </div>

        <label className="flex cursor-pointer items-start gap-2.5 rounded-xl border border-white/[0.07] bg-white/[0.02] px-3.5 py-3">
          <input
            type="checkbox"
            className="mt-0.5 h-4 w-4 accent-rose-500"
            checked={includeGroups}
            onChange={(event) => setIncludeGroups(event.target.checked)}
            disabled={loading}
          />
          <span className="min-w-0">
            <span className="block text-sm font-medium text-white/85">
              同时删除所有分组（{groupCount} 个）
            </span>
            <span className="mt-0.5 block text-xs leading-5 text-white/45">
              勾选后会清空分组与频道，适合彻底重置直播库；不勾选则仅清空频道，保留已有分组。
            </span>
          </span>
        </label>

        <div className="flex flex-wrap items-center justify-end gap-2.5 border-t border-white/[0.06] pt-4">
          <button
            type="button"
            className="btn-ghost"
            onClick={onClose}
            disabled={loading}
          >
            取消
          </button>
          <button
            type="button"
            className="btn-danger"
            onClick={() => onConfirm(includeGroups)}
            disabled={loading || nothingToDelete}
          >
            {loading && <Spinner />}
            确认全部删除
          </button>
        </div>
      </div>
    </Modal>
  )
}


export function ChannelEditorDialog({
  open,
  channel,
  groups,
  onClose,
  onMerged,
}: {
  open: boolean
  channel: LiveChannel | null
  groups: LiveGroup[]
  onClose: () => void
  onMerged: (channel: LiveChannel) => void
}) {
  const queryClient = useQueryClient()
  const [name, setName] = useState('')
  const [groupId, setGroupId] = useState<number | null>(null)
  const [logoId, setLogoId] = useState<number | null>(null)
  const [enabled, setEnabled] = useState(true)
  const [sourceUrl, setSourceUrl] = useState('')
  const [mergeTarget, setMergeTarget] = useState<LiveChannelMergeTarget | null>(null)

  useEffect(() => {
    if (!open) return
    setName(channel?.name || '')
    setSourceUrl('')
    setMergeTarget(null)
    setGroupId(channel?.group_id ?? null)
    setLogoId(channel?.logo_id ?? null)
    setEnabled(channel?.enabled ?? true)
  }, [open, channel?.id])

  const save = useMutation({
    mutationFn: async () => {
      const payload = {
        name: name.trim(),
        group_id: groupId,
        logo_id: logoId,
        enabled,
      }
      if (channel) return api.updateLiveChannel(channel.id, payload)
      return api.createLiveChannel({ ...payload, source_url: sourceUrl.trim() || undefined })
    },
    onSuccess: () => {
      invalidateLive(queryClient)
      toast.success(channel ? '频道已更新' : '频道已创建')
      onClose()
    },
    onError: (error: Error) => {
      if (channel && error instanceof LiveChannelNameConflict) {
        setMergeTarget(error.target)
      } else toast.error(error.message)
    },
  })

  const merge = useMutation({
    mutationFn: (target: LiveChannelMergeTarget) => {
      if (!channel) throw new Error('原频道不存在')
      return api.mergeLiveChannel(channel.id, { target_id: target.id, target_name: target.name })
    },
    onSuccess: ({ item, moved, duplicates }) => {
      invalidateLive(queryClient)
      toast.success(`已合并到「${item.name}」，移入 ${moved} 条线路${duplicates ? `，去重 ${duplicates} 条` : ''}`)
      onMerged(item)
      onClose()
    },
    onError: (error: Error) => toast.error(error.message),
  })
  const busy = save.isPending || merge.isPending

  const cancelMerge = () => {
    if (!busy) setMergeTarget(null)
  }

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!name.trim()) return toast.error('请输入频道名称')
    save.mutate()
  }

  return (<>
    <Modal
      open={open}
      onClose={onClose}
      title={channel ? '编辑频道' : '新建频道'}
      description="频道有可用线路时才能进入分发。"
    >
      <form className="space-y-4" onSubmit={submit}>
        <div>
          <label className="field-label">频道名称</label>
          <input
            className="field"
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="例如：CCTV-1 综合"
            autoFocus
          />
        </div>
        <div>
          <label className="field-label">所属分组</label>
          <select
            className="field"
            value={groupId === null ? '' : String(groupId)}
            onChange={(event) =>
              setGroupId(event.target.value ? Number(event.target.value) : null)
            }
          >
            <option value="" className="bg-ink-850">
              未分组
            </option>
            {groups.map((group) => (
              <option key={group.id} value={group.id} className="bg-ink-850">
                {group.name}
              </option>
            ))}
          </select>
        </div>
        {!channel && (
          <label className="block">
            <span className="field-label">首条直播线路（可选）</span>
            <input
              className="field"
              value={sourceUrl}
              maxLength={4000}
              onChange={(event) => setSourceUrl(event.target.value)}
              placeholder="可填写 HTTP、HTTPS 或 RTSP 地址"
            />
            <span className="mt-1 block text-xs text-white/50">填写后，检测通过才会创建频道和线路。</span>
          </label>
        )}
        <div>
          <label className="field-label">频道台标（可选）</label>
          <LogoPicker value={logoId} onChange={setLogoId} />
        </div>
        <div className="flex items-center justify-between rounded-xl border border-white/[0.06] bg-white/[0.02] px-3.5 py-3">
          <div>
            <div className="text-sm text-white/85">启用手动分发</div>
            <div className="mt-0.5 text-xs text-white/45">关闭后该频道不会出现在 TXT / M3U 中</div>
          </div>
          <Toggle checked={enabled} onChange={setEnabled} />
        </div>
        <div className="flex justify-end gap-2.5 pt-1">
          <button type="button" className="btn-ghost" onClick={onClose} disabled={save.isPending}>
            取消
          </button>
          <button type="submit" className="btn-signal" disabled={save.isPending}>
            {save.isPending && <Spinner />}
            {channel ? '保存修改' : '创建频道'}
          </button>
        </div>
      </form>
    </Modal>
    <Modal open={Boolean(mergeTarget)} onClose={cancelMerge} title="合并频道" width="max-w-md"
      description={mergeTarget ? `当前分组「${mergeTarget.group_name || '未分组'}」已存在「${mergeTarget.name}」。是否将「${channel?.name}」的线路合并到该频道？` : undefined}>
      <div className="flex flex-wrap justify-end gap-2.5">
        <button type="button" className="btn-ghost" onClick={cancelMerge} disabled={busy}>取消</button>
        <button type="button" className="btn-signal" disabled={!mergeTarget || busy} onClick={() => mergeTarget && merge.mutate(mergeTarget)}>
          {merge.isPending && <Spinner />}确认合并
        </button>
      </div>
    </Modal>
  </>)
}

export function SourceEditorDialog({
  open,
  source,
  groupId,
  onClose,
}: {
  open: boolean
  source: LiveSource | null
  groupId: number | null
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const [label, setLabel] = useState('')
  const [url, setUrl] = useState('')
  const [enabled, setEnabled] = useState(true)
  const [group, setGroup] = useState<number | null>(groupId)
  const groupOptions = useQuery({ queryKey: ['channel-library-groups'], queryFn: api.channelLibraryGroups, enabled: open })
  const groupChanged = group !== groupId

  useEffect(() => {
    if (!open || !source) return
    setLabel(source.label || '')
    setUrl(source.url || '')
    setEnabled(source.enabled)
    setGroup(groupId)
  }, [open, source?.id, groupId])

  const save = useMutation({
    mutationFn: async () => {
      if (!source) throw new Error('直播线路不存在')
      return api.updateLiveSource(source.id, {
        label: label.trim(),
        url: url.trim(),
        enabled,
        ...(groupChanged ? { group_id: group } : {}),
      })
    },
    onSuccess: () => {
      invalidateLive(queryClient)
      toast.success('直播线路已更新')
      onClose()
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!url.trim()) return toast.error('请输入直播源地址')
    save.mutate()
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="编辑直播线路"
    >
      <form className="space-y-4" onSubmit={submit}>
        <div>
          <label className="field-label">线路名称（可选）</label>
          <input
            className="field"
            value={label}
            onChange={(event) => setLabel(event.target.value)}
            placeholder="例如：主线、备用"
          />
        </div>
        <div>
          <label className="field-label">直播源地址</label>
          <input
            className="field font-mono text-xs"
            value={url}
            onChange={(event) => setUrl(event.target.value)}
            placeholder="可填写 HTTP、HTTPS 或 RTSP 地址"
          />
        </div>
        <label className="block">
          <span className="field-label">线路分组</span>
          <select className="field" value={group ?? ''} disabled={groupOptions.isPending || groupOptions.isError}
            onChange={(event) => setGroup(event.target.value ? Number(event.target.value) : null)}>
            <option value="">未分组</option>
            {(groupOptions.data?.items ?? []).map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
          {groupOptions.isError && <span className="mt-1 block text-xs text-rose-200">分组加载失败</span>}
          {groupChanged && <span className="mt-1 block text-xs text-white/60">将这条线路移到目标分组的同名频道。</span>}
        </label>
        <div className="flex items-center justify-between rounded-xl border border-white/[0.06] bg-white/[0.02] px-3.5 py-3">
          <div>
            <div className="text-sm text-white/85">启用线路</div>
            <div className="mt-0.5 text-xs text-white/45">关闭后不参与存活检测与分发</div>
          </div>
          <Toggle checked={enabled} onChange={setEnabled} />
        </div>
        <div className="flex justify-end gap-2.5 pt-1">
          <button type="button" className="btn-ghost" onClick={onClose} disabled={save.isPending}>
            取消
          </button>
          <button type="submit" className="btn-signal" disabled={save.isPending}>
            {save.isPending && <Spinner />}
            {url.trim() === source?.url ? '保存' : '检测并保存'}
          </button>
        </div>
      </form>
    </Modal>
  )
}
