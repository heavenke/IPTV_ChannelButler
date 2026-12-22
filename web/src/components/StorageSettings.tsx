import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Database, Download, HardDrive, Upload } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { toast } from 'sonner'
import { api } from '../lib/api'
import type { DatabaseBackend, SiteStorage } from '../lib/types'
import { Badge, ConfirmDialog, Modal, Panel, Spinner } from './ui'

export function StorageSettings({
  storage,
  failed,
  retry,
}: {
  storage: SiteStorage | undefined
  failed: boolean
  retry: () => void
}) {
  const queryClient = useQueryClient()
  const [databaseOpen, setDatabaseOpen] = useState(false)
  const [backend, setBackend] = useState<DatabaseBackend>('postgresql')
  const [url, setUrl] = useState('')
  const [archive, setArchive] = useState<File | null>(null)
  const [error, setError] = useState('')

  const change = useMutation({
    mutationFn: () => api.changeDatabase(backend, backend === 'postgresql' ? url.trim() : undefined),
    onSuccess: (result) => {
      queryClient.setQueryData(['site-storage'], result)
      setDatabaseOpen(false)
      setUrl('')
      toast.success('数据库已切换，站点数据已迁移')
    },
    onError: (failure: Error) => setError(failure.message),
  })
  const download = useMutation({
    mutationFn: api.exportBackup,
    onSuccess: ({ blob, filename }) => {
      const objectUrl = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = objectUrl
      link.download = filename
      link.click()
      window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000)
      toast.success('整站备份已生成')
    },
    onError: (failure: Error) => toast.error(failure.message),
  })
  const restore = useMutation({
    mutationFn: api.importBackup,
    onSuccess: () => {
      window.location.reload()
    },
    onError: (failure: Error) => toast.error(failure.message),
  })
  const busy = change.isPending || download.isPending || restore.isPending
  const current = storage?.backend === 'postgresql' ? 'PostgreSQL' : 'SQLite'

  return (
    <>
      <div className="grid gap-4 lg:grid-cols-2">
        <Panel className="flex min-w-0 flex-col gap-4 p-5 sm:p-6">
          <div className="flex items-center gap-3">
            <Database className="h-5 w-5 shrink-0 text-cyan-200" aria-hidden="true" />
            <h2 className="font-semibold text-white">数据库</h2>
            {storage && <Badge tone="cyan">{current}</Badge>}
          </div>
          <p className="text-sm leading-6 text-white/65">
            SQLite 使用本机数据卷。切换到 PostgreSQL 时，现有站点数据会迁移到你指定的专用空库。
          </p>
          <div className="mt-auto">
            {failed ? (
              <button type="button" className="btn-ghost" onClick={retry}>重试读取数据库状态</button>
            ) : (
              <button
                type="button"
                className="btn-ghost"
                disabled={busy || !storage}
                onClick={() => {
                  setBackend(storage?.backend === 'postgresql' ? 'sqlite' : 'postgresql')
                  setUrl('')
                  setError('')
                  setDatabaseOpen(true)
                }}
              >
                切换数据库
              </button>
            )}
          </div>
        </Panel>
        <Panel className="flex min-w-0 flex-col gap-4 p-5 sm:p-6">
          <div className="flex items-center gap-3">
            <HardDrive className="h-5 w-5 shrink-0 text-violet-200" aria-hidden="true" />
            <h2 className="font-semibold text-white">整站备份</h2>
          </div>
          <p className="text-sm leading-6 text-white/65">
            ZIP 备份包含账号、设置、节目单、直播线路、台标图片和任务记录，可在 SQLite 与 PostgreSQL 间恢复。
          </p>
          <div className="mt-auto flex flex-wrap gap-2">
            <button type="button" className="btn-ghost" disabled={busy} onClick={() => download.mutate()}>
              {download.isPending ? <Spinner /> : <Download size={15} />}
              导出备份
            </button>
            <label className="btn-ghost cursor-pointer focus-within:ring-2 focus-within:ring-signal-violet/60">
              {restore.isPending ? <Spinner /> : <Upload size={15} />}
              导入备份
              <input
                type="file"
                aria-label="选择站点备份"
                className="sr-only"
                accept=".zip,application/zip"
                disabled={busy}
                onChange={(event) => {
                  const file = event.currentTarget.files?.[0]
                  event.currentTarget.value = ''
                  if (!file) return
                  if (storage && file.size > storage.max_backup_bytes) {
                    toast.error('备份文件最大为 512 MB')
                    return
                  }
                  setArchive(file)
                }}
              />
            </label>
          </div>
        </Panel>
      </div>

      <Modal
        open={databaseOpen}
        onClose={() => { if (!change.isPending) setDatabaseOpen(false) }}
        title="切换数据库"
        description="系统将在切换前复制站点数据。请在没有采集或导入任务运行时操作。"
      >
        <form className="space-y-4" onSubmit={(event: FormEvent<HTMLFormElement>) => {
          event.preventDefault()
          setError('')
          change.mutate()
        }}>
          <label className="block">
            <span className="field-label">目标数据库</span>
            <select
              value={backend}
              className="field"
              disabled={change.isPending}
              onChange={(event) => {
                setBackend(event.target.value === 'sqlite' ? 'sqlite' : 'postgresql')
                setError('')
              }}
            >
              <option value="sqlite">SQLite</option>
              <option value="postgresql">PostgreSQL</option>
            </select>
          </label>
          {backend === 'postgresql' && (
            <label className="block">
              <span className="field-label">PostgreSQL 连接地址</span>
              <input
                type="password"
                className="field font-mono"
                value={url}
                autoComplete="new-password"
                placeholder="postgresql://用户:密码@主机:5432/数据库"
                disabled={change.isPending}
                onChange={(event) => setUrl(event.target.value)}
                required
              />
              <span className="mt-2 block text-xs text-white/65">请使用可从容器访问的专用空库。账号需要建表和写入权限。</span>
            </label>
          )}
          {error && <p role="alert" className="text-sm text-rose-200">{error}</p>}
          <div className="flex justify-end gap-2">
            <button type="button" className="btn-ghost" disabled={change.isPending} onClick={() => setDatabaseOpen(false)}>取消</button>
            <button
              className="btn-signal"
              type="submit"
              disabled={change.isPending || (backend === 'postgresql' ? !url.trim() : storage?.backend === 'sqlite')}
            >
              {change.isPending && <Spinner />}
              迁移并切换
            </button>
          </div>
        </form>
      </Modal>

      <ConfirmDialog
        open={Boolean(archive)}
        title="恢复整站备份"
        description={archive ? `将使用「${archive.name}」替换当前站点的数据和账号。恢复完成后，请使用备份中的管理员账号登录。` : undefined}
        confirmLabel="替换并恢复"
        loading={restore.isPending}
        onCancel={() => { if (!restore.isPending) setArchive(null) }}
        onConfirm={() => { if (archive) restore.mutate(archive) }}
      />
    </>
  )
}
