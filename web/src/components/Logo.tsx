import { TvMinimalPlay } from 'lucide-react'

export function LogoMark({ size = 38 }: { size?: number }) {
  return (
    <span className="brand-mark" style={{ width: size, height: size }} aria-hidden="true">
      <TvMinimalPlay size={Math.round(size * 0.58)} strokeWidth={1.75} />
    </span>
  )
}

export function Logo({ compact = false }: { compact?: boolean }) {
  return (
    <span className="flex items-center gap-2.5">
      <LogoMark size={compact ? 34 : 38} />
      <span className="leading-none">
        <span className="block text-[15px] font-semibold text-white">频道管家</span>
        <span className="mt-1 block text-[10px] text-white/55">ChannelButler</span>
      </span>
    </span>
  )
}
