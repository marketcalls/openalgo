import { ChevronLeft, ChevronRight, type LucideIcon } from 'lucide-react'
import type { ComponentProps, ReactNode } from 'react'
import { Switch } from '@/components/ui/switch'
import { isCustomColor, mascotFill } from '@/lib/agent/mascot/palette'
import { cn } from '@/lib/utils'

export const ROW = 'flex min-h-[46px] items-center gap-2.5 px-3.5 py-[11px]'
export const ROUND_BUTTON =
  'flex size-[34px] shrink-0 items-center justify-center rounded-full bg-card text-foreground shadow-[0_1px_3px_rgb(28_28_28/0.12)] ring-1 ring-inset ring-foreground/[0.06] transition-colors hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none'
export const PANEL_ACTION =
  'flex h-9 min-w-0 items-center gap-2.5 rounded-lg px-3.5 text-[14px] font-medium transition-colors hover:bg-foreground/[0.04]'
const TITLE = 'text-[14px] font-medium'
const HINT = 'mt-px line-clamp-2 text-[13px] leading-[1.35] text-muted-foreground'
const GREY = new Set(['silver', 'steel'])

export function SectionLabel({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <div className="mx-3.5 mt-5 mb-2 flex min-h-5 items-center justify-between gap-3 text-[13px] font-semibold text-muted-foreground">
      <h3 className="min-w-0 truncate">{children}</h3>
      {action}
    </div>
  )
}

export function Card({ label, children }: { label?: ReactNode; children: ReactNode }) {
  return (
    <section>
      {label ? <SectionLabel>{label}</SectionLabel> : <div className="h-3.5" />}
      <div className="divide-y divide-foreground/[0.05] overflow-hidden rounded-xl bg-card ring-1 ring-inset ring-foreground/[0.06]">
        {children}
      </div>
    </section>
  )
}

export function RowIcon({ icon: Icon }: { icon: LucideIcon }) {
  return (
    <span
      className="flex size-4 shrink-0 items-center justify-center text-muted-foreground"
      aria-hidden
    >
      <Icon size={16} />
    </span>
  )
}

export function RowText({ title, hint }: { title: ReactNode; hint?: ReactNode }) {
  return (
    <span className="min-w-0 flex-1">
      <span className={cn('block', TITLE)}>{title}</span>
      {hint ? <span className={cn('block', HINT)}>{hint}</span> : null}
    </span>
  )
}

interface NavRowProps {
  icon?: LucideIcon
  title: ReactNode
  hint?: ReactNode
  value?: ReactNode
  onClick: () => void
  danger?: boolean
  disabled?: boolean
  flat?: boolean
}

/** A row that opens something: its icon, title, a quiet value and a chevron. */
export function NavRow({ icon, title, hint, value, onClick, danger, disabled, flat }: NavRowProps) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className={cn(
        ROW,
        'w-full text-left enabled:hover:bg-foreground/[0.03] disabled:cursor-default disabled:opacity-45',
        flat && 'rounded-lg'
      )}
    >
      {icon ? <RowIcon icon={icon} /> : null}
      <span className="min-w-[45%] flex-1">
        <span className={cn('block', TITLE, danger && 'text-destructive')}>{title}</span>
        {hint ? <span className={cn('block', HINT)}>{hint}</span> : null}
      </span>
      {value ? (
        <span className="inline-flex max-w-[45%] min-w-0 items-center text-[13px] text-muted-foreground">
          <span className="truncate">{value}</span>
        </span>
      ) : null}
      <ChevronRight size={15} className="shrink-0 text-muted-foreground/70" aria-hidden />
    </button>
  )
}

/** A switch that, when on, wears the bot's colour; grey bots keep the theme's. */
export function BotSwitch({
  tint,
  checked,
  ...props
}: ComponentProps<typeof Switch> & { tint: string | null }) {
  const tinted = checked === true && tint !== null && !GREY.has(tint)
  return (
    <Switch
      {...props}
      checked={checked}
      style={
        tinted ? { backgroundColor: isCustomColor(tint) ? tint : mascotFill(tint) } : undefined
      }
    />
  )
}

interface SwitchRowProps {
  icon?: LucideIcon
  title: string
  hint?: string
  checked: boolean
  onChange: (checked: boolean) => void
  color: string | null
  disabled?: boolean
  flat?: boolean
}

export function SwitchRow({
  icon,
  title,
  hint,
  checked,
  onChange,
  color,
  disabled,
  flat,
}: SwitchRowProps) {
  return (
    <div className={cn(ROW, flat && 'rounded-lg')}>
      {icon ? <RowIcon icon={icon} /> : null}
      <RowText title={title} hint={hint} />
      <BotSwitch
        tint={color}
        checked={checked}
        disabled={disabled}
        aria-label={title}
        onCheckedChange={onChange}
        className="disabled:cursor-not-allowed"
      />
    </div>
  )
}

interface PageHeaderProps {
  back: string
  title: string
  intro?: string
  onBack: () => void
}

export function PageHeader({ back, title, intro, onBack }: PageHeaderProps) {
  return (
    <div className="mt-1 mb-1">
      <button
        type="button"
        onClick={onBack}
        className="-ml-1 flex items-center gap-0.5 rounded-md px-1 py-0.5 text-[13px] text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft size={15} aria-hidden />
        {back}
      </button>
      <h3 className="mx-1 mt-1.5 text-[18px] font-semibold">{title}</h3>
      {intro ? <p className="mx-1 mt-1 text-[13px] text-muted-foreground">{intro}</p> : null}
    </div>
  )
}
