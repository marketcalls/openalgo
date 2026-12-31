import type { Money } from '@/lib/sandboxCharges'
import { cn } from '@/lib/utils'
import { getPnLColor } from './pnlTypes'
import { WrappingFigure } from './SandboxParts'
import { FIGURE, INSET, MICRO, RULE } from './sandboxLook'

export interface Figure {
  label: string
  value: number | null | undefined
  /** P&L takes the profit or loss tone; charges stay ink. */
  pnl?: boolean
  caption?: string
  size?: FigureSize
}

const FIGURE_SIZE = {
  md: 'text-lg leading-7',
  lg: 'text-xl leading-7',
  xl: 'text-2xl leading-8 xl:text-3xl xl:leading-9',
}

type FigureSize = keyof typeof FIGURE_SIZE

/**
 * One cell of a summary strip: a micro label over the figure, and a caption
 * under it when there is one. A figure too wide for its cell wraps rather than
 * hiding digits behind an ellipsis.
 */
export function FigureCell({
  label,
  text,
  size = 'md',
  tone,
  caption,
  className,
}: {
  label: string
  /** The figure as it reads. */
  text: string
  size?: FigureSize
  /** The figure's colour class, when it is not ink. */
  tone?: string | false
  caption?: string
  /** The cell's span on the strip's grid. */
  className?: string
}) {
  return (
    <div
      className={cn(
        'flex min-w-0 flex-col gap-1 border-r border-b px-3 py-3 xl:px-4',
        RULE,
        className
      )}
    >
      <div className={MICRO}>{label}</div>
      <div className={cn(FIGURE, 'font-medium [overflow-wrap:anywhere]', FIGURE_SIZE[size], tone)}>
        <WrappingFigure text={text} />
      </div>
      {caption ? <div className="text-text-3 text-xs leading-4">{caption}</div> : null}
    </div>
  )
}

/** A figure of a summary strip from the server's value, in the strip's money. */
function StatCell({ figure, money }: { figure: Figure; money: Money }) {
  const missing = figure.value === undefined || figure.value === null
  return (
    <FigureCell
      label={figure.label}
      text={money(figure.value)}
      size={figure.size}
      tone={missing ? 'text-text-3' : figure.pnl && getPnLColor(figure.value as number)}
      caption={figure.caption}
    />
  )
}

/** A group of figures under its micro label, on hairlines. */
export function StatStrip({
  title,
  figures,
  money,
  columns,
}: {
  title: string
  figures: Figure[]
  money: Money
  columns: string
}) {
  return (
    <div className={cn('border-b', RULE)}>
      <div className={cn(MICRO, 'flex h-7 items-end', INSET)}>{title}</div>
      {/* The last column's right rule and the last row's bottom rule are clipped. */}
      <div className="overflow-hidden">
        <div className={cn('-mr-px -mb-px grid', columns)}>
          {figures.map((figure) => (
            <StatCell key={figure.label} figure={figure} money={money} />
          ))}
        </div>
      </div>
    </div>
  )
}

/** The phone's label and figure on one line, the label's caption quiet beside it. */
export function FigureLine({ figure, money }: { figure: Figure; money: Money }) {
  const missing = figure.value === undefined || figure.value === null
  return (
    <div className={cn('border-grid flex h-11 items-center justify-between gap-4 border-b', INSET)}>
      <span className="text-text-2 min-w-0 truncate text-sm">
        {figure.label}
        {figure.caption ? <span className="text-text-3 pl-2 text-xs">{figure.caption}</span> : null}
      </span>
      <span
        className={cn(
          FIGURE,
          'shrink-0 text-sm',
          missing ? 'text-text-3' : figure.pnl && getPnLColor(figure.value as number)
        )}
      >
        {money(figure.value)}
      </span>
    </div>
  )
}
