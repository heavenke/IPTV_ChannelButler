import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Copy,
  Image as ImageIcon,
  ImagePlus,
  Images,
  Pencil,
  Plus,
  RefreshCw,
  Search,
  Trash2,
  Upload,
} from 'lucide-react'
import { useDeferredValue, useEffect, useMemo, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'
import { clsx } from 'clsx'
import {
  Badge,
  ConfirmDialog,
  EmptyState,
  Modal,
  PageHeader,
  Panel,
  Skeleton,
  Spinner,
} from '../components/ui'
import { api } from '../lib/api'
import { distributionRoutes } from '../lib/distributionRoutes'
import { copyText } from '../lib/format'
import type { ChannelLogo } from '../lib/types'

const PAGE_SIZE = 120

export function LogosPage() {
  const queryClient = useQueryClient()
  const origin = typeof window !== 'undefined' ? window.location.origin : ''
  const [kind, setKind] = useState<'all' | 'preset' | 'custom'>('all')
  const [search, setSearch] = useState('')
  const deferredSearch = useDeferredValue(search)
  const [page, setPage] = useState(0)
  const [uploadOpen, setUploadOpen] = useState(false)
  const [uploadName, setUploadName] = useState('')
  const [uploadFile, setUploadFile] = useState<File | null>(null)
  const [editingLogo, setEditingLogo] = useState<ChannelLogo | null>(null)
  const [editName, setEditName] = useState('')
  const [editFile, setEditFile] = useState<File | null>(null)
  const [editPreview, setEditPreview] = useState('')
  const [deleteTarget, setDeleteTarget] = useState<ChannelLogo | null>(null)

  const logos = useQuery({
    queryKey: ['logos', 'page', kind, deferredSearch, page],
    queryFn: () =>
      api.logos({
        q: deferredSearch.trim() || undefined,
        kind,
        limit: PAGE_SIZE,
        offset: page * PAGE_SIZE,
      }),
  })

  const data = logos.data
  const total = data?.total ?? 0
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE))
  const allTotal = (data?.preset_total ?? 0) + (data?.custom_total ?? 0)

  useEffect(() => {
    setPage(0)
  }, [kind, deferredSearch])

  useEffect(() => {
    if (page > pageCount - 1) setPage(Math.max(0, pageCount - 1))
  }, [page, pageCount])

  useEffect(() => {
    if (!editFile) {
      setEditPreview('')
      return
    }
    const url = URL.createObjectURL(editFile)
    setEditPreview(url)
    return () => URL.revokeObjectURL(url)
  }, [editFile])

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ['logos'] })
    queryClient.invalidateQueries({ queryKey: ['live-channels'] })
    queryClient.invalidateQueries({ queryKey: ['channel-library'] })
    queryClient.invalidateQueries({ queryKey: ['dashboard'] })
  }

  const syncPresets = useMutation({
    mutationFn: api.syncLogos,
    onSuccess: (result) => {
      refresh()
      if (!result.directory) {
        toast.error('未找到 channel_icon 预置台标目录')
        return
      }
      toast.success(
        `预置台标同步完成 · 新增 ${result.added} 个 · 移除 ${result.removed} 个 · 跳过 ${result.skipped} 个`,
      )
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const upload = useMutation({
    mutationFn: async () => {
      if (!uploadFile) throw new Error('请选择台标图片')
      return api.createLogo(uploadName.trim(), uploadFile)
    },
    onSuccess: () => {
      refresh()
      setUploadOpen(false)
      setUploadName('')
      setUploadFile(null)
      toast.success('台标已新增')
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const rename = useMutation({
    mutationFn: async () => {
      if (!editingLogo) throw new Error('台标不存在')
      return editFile ? api.replaceLogo(editingLogo.id, editName.trim(), editFile)
        : api.renameLogo(editingLogo.id, editName.trim())
    },
    onSuccess: () => {
      refresh()
      setEditingLogo(null)
      setEditFile(null)
      toast.success('台标已更新')
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const remove = useMutation({
    mutationFn: async () => {
      if (!deleteTarget) throw new Error('台标不存在')
      return api.deleteLogo(deleteTarget.id)
    },
    onSuccess: () => {
      refresh()
      setDeleteTarget(null)
      toast.success('台标已删除')
    },
    onError: (error: Error) => toast.error(error.message),
  })

  const copyUrl = async (logo: ChannelLogo) => {
    await copyText(`${origin}${logo.direct_url}`)
    toast.success('台标直链已复制')
  }

  const submitUpload = (event: FormEvent) => {
    event.preventDefault()
    if (!uploadName.trim()) return toast.error('请输入台标名称')
    if (!uploadFile) return toast.error('请选择台标图片')
    upload.mutate()
  }

  const submitRename = (event: FormEvent) => {
    event.preventDefault()
    if (!editName.trim()) return toast.error('请输入台标名称')
    rename.mutate()
  }

  return (
    <div>
      <PageHeader
        title="台标库"
        actions={
          <>
            <Link to={distributionRoutes.logos} className="btn-ghost">
              <Images className="h-3.5 w-3.5" />
              台标分发
            </Link>
            <button
              type="button"
              className="btn-ghost"
              disabled={syncPresets.isPending}
              onClick={() => syncPresets.mutate()}
            >
              {syncPresets.isPending ? <Spinner /> : <RefreshCw className="h-3.5 w-3.5" />}
              同步预置台标
            </button>
            <button
              type="button"
              className="btn-signal"
              onClick={() => setUploadOpen(true)}
            >
              <Plus className="h-3.5 w-3.5" />
              新增台标
            </button>
          </>
        }
      />

      <div className="grid gap-4 md:grid-cols-3">
        <Panel className="p-5">
          <div className="flex items-start justify-between gap-3">
            <div>
              <div className="eyebrow">台标总数</div>
              <div className="mt-2 flex items-baseline gap-2">
                <span className="font-display text-3xl font-semibold tracking-[-0.04em] text-white">
                  {allTotal}
                </span>
                <span className="text-sm text-white/50">个</span>
              </div>
            </div>
            <div className="flex h-10 w-10 items-center justify-center rounded-2xl border border-signal-violet/20 bg-signal-violet/10 text-violet-200">
              <Images className="h-4 w-4" />
            </div>
          </div>
          <p className="mt-4 text-xs leading-5 text-white/55">
            统一管理预置台标与自定义台标，按频道名直链或映射 JSON 分发。
          </p>
        </Panel>
        <Panel className="p-5">
          <div className="flex items-start justify-between gap-3">
            <div>
              <div className="eyebrow">预置台标</div>
              <div className="mt-2 flex items-baseline gap-2">
                <span className="font-display text-3xl font-semibold tracking-[-0.04em] text-white">
                  {data?.preset_total ?? 0}
                </span>
                <span className="text-sm text-white/50">个</span>
              </div>
            </div>
            <div className="flex h-10 w-10 items-center justify-center rounded-2xl border border-signal-cyan/20 bg-signal-cyan/10 text-cyan-200">
              <ImageIcon className="h-4 w-4" />
            </div>
          </div>
          <p className="mt-4 text-xs leading-5 text-white/55">
            来自 channel_icon 目录，按文件名导入；新增文件后可再次同步。
          </p>
        </Panel>
        <Panel className="p-5">
          <div className="flex items-start justify-between gap-3">
            <div>
              <div className="eyebrow">自定义台标</div>
              <div className="mt-2 flex items-baseline gap-2">
                <span className="font-display text-3xl font-semibold tracking-[-0.04em] text-white">
                  {data?.custom_total ?? 0}
                </span>
                <span className="text-sm text-white/50">个</span>
              </div>
            </div>
            <div className="flex h-10 w-10 items-center justify-center rounded-2xl border border-signal-amber/20 bg-signal-amber/10 text-amber-200">
              <ImagePlus className="h-4 w-4" />
            </div>
          </div>
          <p className="mt-4 text-xs leading-5 text-white/55">
            手动上传 PNG / JPEG / WebP / GIF，最大 5 MB。
          </p>
        </Panel>
      </div>

      <Panel className="mt-5 overflow-hidden">
        <div className="flex flex-col gap-4 border-b border-white/[0.06] p-5 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex flex-1 flex-col gap-3 sm:flex-row sm:items-center">
            <div className="relative max-w-md flex-1">
              <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-white/38" />
              <input
                className="field pl-10"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder="搜索台标名称或文件名"
              />
            </div>
            <div className="flex rounded-xl border border-white/[0.07] bg-black/20 p-1">
              {(
                [
                  ['all', '全部', allTotal],
                  ['preset', '预置', data?.preset_total ?? 0],
                  ['custom', '自定义', data?.custom_total ?? 0],
                ] as const
              ).map(([value, label, count]) => (
                <button
                  key={value}
                  type="button"
                  onClick={() => setKind(value)}
                  className={clsx(
                    'inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition',
                    kind === value ? 'bg-white/[0.1] text-white' : 'text-white/52 hover:text-white/80',
                  )}
                >
                  {label}
                  <span className="text-white/35">{count}</span>
                </button>
              ))}
            </div>
          </div>
          <div className="flex items-center gap-2 text-xs text-white/45">
            <span>
              共 {total} 个 · 第 {page + 1} / {pageCount} 页
            </span>
            <button
              type="button"
              className="icon-btn h-8 w-8"
              title="刷新"
              onClick={() => logos.refetch()}
            >
              <RefreshCw className={clsx('h-3.5 w-3.5', logos.isFetching && 'animate-spin')} />
            </button>
          </div>
        </div>

        <div className="p-5">
          {logos.isLoading && (
            <div className="grid gap-3 sm:grid-cols-2 md:grid-cols-3 xl:grid-cols-4 2xl:grid-cols-5">
              {Array.from({ length: 15 }).map((_, index) => (
                <Skeleton key={index} className="h-[190px]" />
              ))}
            </div>
          )}
          {!logos.isLoading && (data?.items.length ?? 0) === 0 && (
            <EmptyState
              icon={<Images className="h-5 w-5" />}
              title="没有匹配的台标"
              description={search ? '换一个关键词，或切换到全部台标。' : '点击右上角新增台标，或先同步预置台标。'}
            />
          )}
          {!logos.isLoading && (data?.items.length ?? 0) > 0 && (
            <div className="grid gap-3 sm:grid-cols-2 md:grid-cols-3 xl:grid-cols-4 2xl:grid-cols-5">
              {data?.items.map((logo) => (
                <div
                  key={logo.id}
                  className="group flex flex-col rounded-2xl border border-white/[0.06] bg-white/[0.018] p-3 transition hover:border-white/[0.14] hover:bg-white/[0.035]"
                >
                  <div className="flex h-24 items-center justify-center overflow-hidden rounded-xl border border-white/[0.05] bg-black/25">
                    <img
                      src={logo.image_url}
                      alt={logo.name}
                      loading="lazy"
                      className="max-h-full max-w-full object-contain p-2 transition duration-300 group-hover:scale-[1.03]"
                    />
                  </div>
                  <div className="mt-2.5 min-w-0 flex-1">
                    <div className="flex items-start justify-between gap-2">
                      <div className="line-clamp-2 min-w-0 text-sm font-medium leading-5 text-white/88" title={logo.name}>
                        {logo.name}
                      </div>
                    </div>
                    <div className="mt-1.5 flex items-center gap-2 text-xs text-white/42">
                      <Badge tone={logo.is_preset ? 'cyan' : 'violet'} className="shrink-0">
                        {logo.is_preset ? '预置' : '自定义'}
                      </Badge>
                      <span className="truncate" title={logo.filename}>
                        {logo.filename}
                      </span>
                    </div>
                  </div>
                  <div className="mt-3 flex items-center justify-between border-t border-white/[0.05] pt-2.5">
                    <span className="text-xs text-white/35">
                      {Math.max(1, Math.round(logo.size_bytes / 1024))} KB
                    </span>
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        className="icon-btn h-7 w-7"
                        title="复制频道名直链"
                        onClick={() => copyUrl(logo)}
                      >
                        <Copy className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        className="icon-btn h-7 w-7"
                        title="编辑台标"
                        aria-label={'编辑台标 ' + logo.name}
                        onClick={() => {
                          setEditFile(null)
                          setEditingLogo(logo)
                          setEditName(logo.name)
                        }}
                      >
                        <Pencil className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        className="icon-btn h-7 w-7 hover:border-signal-rose/30 hover:text-rose-200"
                        title="删除台标"
                        onClick={() => setDeleteTarget(logo)}
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {pageCount > 1 && (
          <div className="flex items-center justify-between border-t border-white/[0.06] px-5 py-4">
            <span className="text-xs text-white/45">
              每页 {PAGE_SIZE} 个 · 共 {total} 个
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                className="btn-ghost px-3 py-2"
                disabled={page === 0}
                onClick={() => setPage((current) => Math.max(0, current - 1))}
              >
                上一页
              </button>
              <span className="min-w-[78px] text-center text-xs text-white/58">
                {page + 1} / {pageCount}
              </span>
              <button
                type="button"
                className="btn-ghost px-3 py-2"
                disabled={page >= pageCount - 1}
                onClick={() => setPage((current) => Math.min(pageCount - 1, current + 1))}
              >
                下一页
              </button>
            </div>
          </div>
        )}
      </Panel>

      <Modal
        open={uploadOpen}
        onClose={() => {
          setUploadOpen(false)
          setUploadFile(null)
        }}
        title="新增台标"
        description="上传新的频道台标。图片会保存到数据目录，可在直播频道中直接选择。"
      >
        <form className="space-y-4" onSubmit={submitUpload}>
          <div>
            <label className="field-label">台标名称</label>
            <input
              className="field"
              value={uploadName}
              onChange={(event) => setUploadName(event.target.value)}
              placeholder="例如：CCTV-1 综合"
              autoFocus
            />
          </div>
          <div>
            <label className="field-label">图片文件</label>
            <label className="flex cursor-pointer items-center gap-3 rounded-xl border border-dashed border-white/15 bg-white/[0.02] px-4 py-5 transition hover:border-signal-violet/40 hover:bg-white/[0.04]">
              <Upload className="h-5 w-5 shrink-0 text-white/45" />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm text-white/80">
                  {uploadFile ? uploadFile.name : '点击选择 PNG / JPEG / WebP / GIF'}
                </span>
                <span className="mt-0.5 block text-xs text-white/42">最大 5 MB</span>
              </span>
              <input
                type="file"
                accept="image/png,image/jpeg,image/webp,image/gif"
                className="hidden"
                onChange={(event) => setUploadFile(event.target.files?.[0] || null)}
              />
            </label>
          </div>
          <div className="flex justify-end gap-2.5 pt-1">
            <button
              type="button"
              className="btn-ghost"
              onClick={() => setUploadOpen(false)}
              disabled={upload.isPending}
            >
              取消
            </button>
            <button type="submit" className="btn-signal" disabled={upload.isPending}>
              {upload.isPending && <Spinner />}
              上传台标
            </button>
          </div>
        </form>
      </Modal>

      <Modal
        open={Boolean(editingLogo)}
        onClose={() => { if (!rename.isPending) { setEditFile(null); setEditingLogo(null) } }}
        title="编辑台标"
        description="可修改名称或上传新图片替换当前台标。"
      >
        <form className="space-y-4" onSubmit={submitRename}>
          <div>
            <label className="field-label">台标名称</label>
            <input
              className="field"
              value={editName}
              onChange={(event) => setEditName(event.target.value)}
              autoFocus
            />
          </div>
          {editingLogo && (
            <img className="h-24 w-full rounded-lg border border-white/10 bg-ink-950/50 object-contain p-2"
              src={editPreview || editingLogo.image_url} alt={editPreview ? '替换图片预览' : '当前台标预览'} />
          )}
          <label className="block">
            <span className="field-label">上传替换图片（可选）</span>
            <input className="field" type="file" accept="image/png,image/jpeg,image/webp,image/gif"
              disabled={rename.isPending} onChange={(event) => setEditFile(event.target.files?.[0] ?? null)} />
            <span className="mt-1 block text-xs text-white/55">PNG、JPEG、WebP 或 GIF，最大 5 MB。</span>
          </label>
          <div className="flex justify-end gap-2.5 pt-1">
            <button
              type="button"
              className="btn-ghost"
              onClick={() => { setEditFile(null); setEditingLogo(null) }}
              disabled={rename.isPending}
            >
              取消
            </button>
            <button type="submit" className="btn-signal" disabled={rename.isPending}>
              {rename.isPending && <Spinner />}
              保存修改
            </button>
          </div>
        </form>
      </Modal>

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        title="删除台标"
        description={
          deleteTarget
            ? `确认删除台标「${deleteTarget.name}」？已使用该台标的频道会自动解除关联。${deleteTarget.is_preset ? '预置台标可通过“同步预置台标”重新导入。' : ''}`
            : ''
        }
        loading={remove.isPending}
        onCancel={() => setDeleteTarget(null)}
        onConfirm={() => remove.mutate()}
      />
    </div>
  )
}
