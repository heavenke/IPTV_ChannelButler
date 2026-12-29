import { NavLink } from 'react-router-dom'
import { X } from 'lucide-react'
import { clsx } from 'clsx'
import { useEffect, useId, useRef, type HTMLAttributes, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { LoaderCircle } from 'lucide-react'

export function Toggle({
  checked,
  onChange,
  disabled = false,
  title,
}: {
  checked: boolean
  onChange: (next: boolean) => void
  disabled?: boolean
  title?: string
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={title}
      title={title}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={clsx(
        'relative h-[22px] w-[38px] shrink-0 rounded-full border transition focus-visible:ring-2 focus-visible:ring-signal-mint/50 disabled:cursor-not-allowed disabled:opacity-40',
        checked
          ? 'border-signal-mint/55 bg-[#248d70] shadow-[0_0_12px_-4px_#34d39975]'
          : 'border-white/10 bg-white/[0.06]',
      )}
    >
      <span
        className={clsx(
          'absolute left-[2px] top-[2px] h-4 w-4 rounded-full bg-white shadow-sm transition',
          checked ? 'translate-x-4' : 'bg-white/55',
        )}
      />
    </button>
  )
}

export function Badge({
  children,
  tone = 'neutral',
  className,
}: {
  children: ReactNode
  tone?: 'neutral' | 'violet' | 'cyan' | 'mint' | 'amber' | 'rose'
  className?: string
}) {
  const tones = {
    neutral: 'border-white/10 bg-white/[0.045] text-white/78',
    violet: 'border-signal-violet/25 bg-signal-violet/10 text-violet-200',
    cyan: 'border-signal-cyan/25 bg-signal-cyan/10 text-cyan-200',
    mint: 'border-signal-mint/25 bg-signal-mint/10 text-emerald-200',
    amber: 'border-signal-amber/25 bg-signal-amber/10 text-amber-200',
    rose: 'border-signal-rose/25 bg-signal-rose/10 text-rose-200',
  }
  return <span className={clsx('badge', tones[tone], className)}>{children}</span>
}

export function StatusDot({ tone = 'mint', pulse = false }: { tone?: string; pulse?: boolean }) {
  const colors: Record<string, string> = {
    mint: 'bg-signal-mint shadow-[0_0_8px_rgba(52,211,153,.8)]',
    cyan: 'bg-signal-cyan shadow-[0_0_8px_rgba(34,211,238,.8)]',
    amber: 'bg-signal-amber shadow-[0_0_8px_rgba(251,191,36,.7)]',
    rose: 'bg-signal-rose shadow-[0_0_8px_rgba(251,113,133,.7)]',
    muted: 'bg-white/25',
  }
  return (
    <span
      className={clsx(
        'inline-block h-1.5 w-1.5 rounded-full',
        colors[tone] || colors.muted,
        pulse && 'animate-pulse-soft',
      )}
    />
  )
}

export function PageHeader({
  title,
  actions,
  headingLevel = 1,
  tabs,
  tabsLabel = '页面分页',
}: {
  title: string
  actions?: ReactNode
  headingLevel?: 1 | 2
  tabs?: readonly { to: string; label: string }[]
  tabsLabel?: string
}) {
  const Heading = headingLevel === 1 ? 'h1' : 'h2'
  const compact = headingLevel === 2 && !tabs
  return (
    <div className={compact ? 'mb-2.5 flex flex-wrap items-center justify-between gap-2' : 'mb-5'}>
      <div className="min-w-0 max-w-3xl lg:flex-1">
        <Heading className={clsx(
          'font-display font-semibold leading-tight text-white',
          headingLevel === 1 ? 'text-[25px] sm:text-[30px]' : 'text-xl sm:text-[23px]',
        )}>
          {title}
        </Heading>
      </div>
      {(tabs || actions) && (
        <div className={compact ? "ml-auto" : "mt-4 flex flex-wrap items-center gap-3"}>
          {tabs && <SectionTabs label={tabsLabel} tabs={tabs} />}
          {actions && <div className="ml-auto flex flex-wrap items-center justify-end gap-2">{actions}</div>}
        </div>
      )}
    </div>
  )
}

export function SectionTabs({ label, tabs }: {
  label: string
  tabs: readonly { to: string; label: string }[]
}) {
  return (
    <nav
      aria-label={label}
      className="grid auto-cols-fr grid-flow-col gap-1 rounded-xl border border-white/10 bg-ink-850/80 p-1 sm:w-fit"
    >
      {tabs.map(({ to, label }) => (
        <NavLink
          key={to}
          to={to}
          end
          className="flex min-h-10 items-center justify-center whitespace-nowrap rounded-lg px-2 text-[13px] font-medium text-white/65 transition hover:bg-white/5 hover:text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-signal-violet aria-[current=page]:bg-signal-violet/[0.16] aria-[current=page]:text-violet-200 sm:px-5"
        >
          {label}
        </NavLink>
      ))}
    </nav>
  )
}

export function Panel({
  children,
  className,
  ...props
}: { children: ReactNode; className?: string } & HTMLAttributes<HTMLDivElement>) {
  return (
    <div className={clsx('panel', className)} {...props}>
      {children}
    </div>
  )
}

export function Spinner({ className }: { className?: string }) {
  return <LoaderCircle className={clsx('h-4 w-4 animate-spin', className)} />
}

export function EmptyState({
  icon,
  title,
  description,
  action,
}: {
  icon?: ReactNode
  title: string
  description?: string
  action?: ReactNode
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-white/10 px-6 py-14 text-center">
      {icon && (
        <div className="mb-4 flex h-11 w-11 items-center justify-center rounded-2xl border border-white/10 bg-white/[0.03] text-white/65">
          {icon}
        </div>
      )}
      <div className="font-display text-lg font-medium text-white/80">{title}</div>
      {description && <p className="mt-2 max-w-md text-sm leading-6 text-white/58">{description}</p>}
      {action && <div className="mt-5">{action}</div>}
    </div>
  )
}

export function Skeleton({ className }: { className?: string }) {
  return <div className={clsx('animate-pulse rounded-xl bg-white/[0.045]', className)} />
}

export function Modal({
  open,
  onClose,
  title,
  description,
  children,
  width = 'max-w-lg',
  closeButtonOnly = false,
}: {
  open: boolean
  onClose: () => void
  title: string
  description?: string
  children: ReactNode
  width?: string
  closeButtonOnly?: boolean
}) {
  const titleId = useId()
  const descriptionId = useId()
  const panelRef = useRef<HTMLDivElement>(null)
  const closeRef = useRef(onClose)
  closeRef.current = onClose

  useEffect(() => {
    const panel = panelRef.current
    if (!open || !panel) return
    const previousFocus = document.activeElement
    if (!panel.contains(previousFocus)) panel.focus()
    const onKeyDown = (event: KeyboardEvent) => {
      const dialogs = document.querySelectorAll('[data-modal-panel]')
      if (event.defaultPrevented || dialogs[dialogs.length - 1] !== panel) return
      if (event.key === 'Escape') {
        event.preventDefault()
        if (!closeButtonOnly) closeRef.current()
      } else if (event.key === 'Tab') {
        const controls = Array.from(panel.querySelectorAll<HTMLElement>(
          'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), a[href], [tabindex="0"]',
        )).filter((element) => element.getClientRects().length)
        const first = controls[0]
        const last = controls[controls.length - 1]
        if (!first || !last) {
          event.preventDefault()
        } else if (
          !panel.contains(document.activeElement)
          || (event.shiftKey && (document.activeElement === first || document.activeElement === panel))
          || (!event.shiftKey && document.activeElement === last)
        ) {
          event.preventDefault()
          const target = event.shiftKey ? last : first
          target.focus()
        }
      }
    }
    document.body.classList.add('modal-open')
    window.addEventListener('keydown', onKeyDown)
    return () => {
      window.removeEventListener('keydown', onKeyDown)
      queueMicrotask(() => {
        if (panel.isConnected) return
        const dialogs = document.querySelectorAll<HTMLElement>('[data-modal-panel]')
        const remainingDialog = dialogs[dialogs.length - 1]
        if (!remainingDialog) document.body.classList.remove('modal-open')
        if (previousFocus instanceof HTMLElement && previousFocus.isConnected
          && (!remainingDialog || remainingDialog.contains(previousFocus))) {
          previousFocus.focus()
        } else {
          remainingDialog?.focus()
        }
      })
    }
  }, [open, closeButtonOnly])

  if (!open) return null
  return createPortal(
    <div className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-black/70 p-4 backdrop-blur-md">
      <div className="absolute inset-0" onClick={closeButtonOnly ? undefined : onClose} aria-hidden="true" />
      <div
        ref={panelRef}
        data-modal-panel
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={description ? descriptionId : undefined}
        tabIndex={-1}
        className={clsx(
          'relative z-10 my-auto w-full animate-fade-up rounded-2xl border border-white/10 bg-ink-850 p-6 shadow-2xl outline-none',
          width,
        )}
      >
        <div className="mb-5 flex items-start justify-between gap-4">
          <div>
            <h2 id={titleId} className="font-display text-xl font-semibold text-white">{title}</h2>
            {description && <p id={descriptionId} className="mt-1.5 text-sm leading-5 text-white/65">{description}</p>}
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="关闭">
            <X className="h-4 w-4" />
          </button>
        </div>
        {children}
      </div>
    </div>,
    document.body,
  )
}

export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel = '确认删除',
  tone = 'danger',
  loading = false,
  onCancel,
  onConfirm,
}: {
  open: boolean
  title: string
  description?: string
  confirmLabel?: string
  tone?: 'danger' | 'primary'
  loading?: boolean
  onCancel: () => void
  onConfirm: () => void
}) {
  return (
    <Modal
      open={open}
      onClose={onCancel}
      title={title}
      description={description}
      width="max-w-md"
    >
      <div className="flex justify-end gap-2.5">
        <button type="button" className="btn-ghost" onClick={onCancel} disabled={loading}>
          取消
        </button>
        <button
          type="button"
          className={tone === 'danger' ? 'btn-danger' : 'btn-signal'}
          onClick={onConfirm}
          disabled={loading}
        >
          {loading && <Spinner />}
          {confirmLabel}
        </button>
      </div>
    </Modal>
  )
}
