import { Copy } from 'lucide-react'
import { toast } from 'sonner'
import { copyText } from '../lib/format'

export function LiveSourceAddress({ url }: { url: string }) {
  async function copy() {
    if (await copyText(url)) toast.success('已复制线路地址')
    else toast.error('复制失败，请选中地址手动复制')
  }

  return (
    <div className="mt-2 flex min-w-0 items-center gap-2">
      <code className="line-address" title={url} tabIndex={0}>{url}</code>
      <button type="button" className="icon-btn shrink-0" title="复制线路地址" aria-label="复制线路地址" onClick={copy}>
        <Copy size={14} />
      </button>
    </div>
  )
}
