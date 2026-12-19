import type * as React from 'react'

import { cn } from '@/lib/utils'
import { INSET, MICRO, NOTE, RULE, TONE } from './toolClasses'

/*
 * The parts the six portfolio tools share (Paper PortfolioToolHeader, HeadlineStrip and the
 * SectionPanel they tile). Layout only: every page keeps its own data, requests and handlers.
 */
type ToolPageProps = React.ComponentProps<'div'> & {
  /** Room under the page for the phone action bar a builder pins above the bottom bar. */
  actionBar?: boolean
}

/** The page edge to edge in the app frame: bands and panels meet the rail on hairlines. */
export function ToolPage({ actionBar = false, className, ...props }: ToolPageProps) {
  return (
    <div
      data-page-flush
      className={cn('bg-surface flex min-w-0 flex-col', actionBar && 'max-md:pb-[68px]', className)}
      {...props}
    />
  )
}

type ToolHeaderProps = {
  title: React.ReactNode
  description?: React.ReactNode
  actions?: React.ReactNode
  /** Phones: the actions take their own full-width row under the sub line. */
  stackActions?: boolean
  /**
   * Phones: keep the heading on screen. A results page names more than the app bar
   * does (the report, or the symbol), so its heading stays visible there.
   */
  showTitleOnPhone?: boolean
  className?: string
}

/**
 * The page's title and sub line, with its actions at the right. On phones the frame's
 * app bar already names the page, so the heading stays for assistive technology only.
 */
export function ToolHeader({
  title,
  description,
  actions,
  stackActions = false,
  showTitleOnPhone = false,
  className,
}: ToolHeaderProps) {
  return (
    <div
      data-slot="page-header"
      className={cn(
        'bg-surface flex flex-wrap items-start gap-x-4 gap-y-3 border-b border-line p-3 xl:p-4',
        RULE,
        className
      )}
    >
      <div className="flex min-w-0 flex-1 basis-60 flex-col gap-1">
        <h1
          className={cn(
            'text-foreground text-2xl leading-8 font-semibold tracking-[-0.02em] font-stretch-[112.5%]',
            showTitleOnPhone ? 'max-md:text-lg max-md:leading-6' : 'max-md:sr-only'
          )}
        >
          {title}
        </h1>
        {description ? (
          <p className="text-text-2 max-w-[720px] text-sm leading-5">{description}</p>
        ) : null}
      </div>
      {actions ? (
        <div
          className={cn(
            'flex flex-wrap items-center gap-2',
            stackActions && 'max-md:w-full max-md:*:flex-1'
          )}
        >
          {actions}
        </div>
      ) : null}
    </div>
  )
}

type PanelProps = Omit<React.ComponentProps<'section'>, 'title'> & {
  title?: React.ReactNode
  /** A short fact beside the title, such as a count or the panel's one-line scope. */
  meta?: React.ReactNode
  actions?: React.ReactNode
  /** The sub line under the header: how to read the panel. */
  note?: React.ReactNode
  /** Phones: the actions take their own full-width row under the title. */
  stackActions?: boolean
}

/** A section on hairlines: a 40 header with its title, the sub line, then the body. */
export function Panel({
  title,
  meta,
  actions,
  note,
  stackActions = false,
  className,
  children,
  ...props
}: PanelProps) {
  return (
    <section className={cn('bg-surface flex min-w-0 flex-col', className)} {...props}>
      {title ? (
        <div
          className={cn(
            'flex min-h-10 flex-wrap items-center gap-x-3 gap-y-1 border-b border-line py-2',
            INSET,
            RULE
          )}
        >
          <div className="text-foreground text-sm leading-5 font-semibold">{title}</div>
          {meta ? <div className="text-text-2 text-xs leading-4">{meta}</div> : null}
          {actions ? (
            <div
              className={cn(
                'ml-auto flex items-center gap-2',
                stackActions && 'max-md:ml-0 max-md:w-full max-md:*:flex-1'
              )}
            >
              {actions}
            </div>
          ) : null}
        </div>
      ) : null}
      {note ? <div className={cn(NOTE, INSET, 'pt-3 pb-1')}>{note}</div> : null}
      {children}
    </section>
  )
}

export type StatTone = 'good' | 'bad' | 'warn' | 'plain'

export type StatItem = {
  label: string
  value: React.ReactNode
  sub?: React.ReactNode
  tone?: StatTone
  /** Needed only when two items share a label. */
  id?: string
}

type StatStripProps = {
  items: StatItem[]
  /** The grid columns per width, as Tailwind classes. */
  cols?: string
  /** Figures at 16 rather than 18, for a strip of eight in one row. */
  dense?: boolean
  className?: string
}

/**
 * Figures in a row of cells on hairlines (HeadlineStrip). The cells draw their own right and
 * bottom rules, and the strip clips the outer ones, so the rules hold at any column count.
 */
export function StatStrip({
  items,
  cols = 'grid-cols-2 md:grid-cols-4',
  dense = false,
  className,
}: StatStripProps) {
  return (
    <div className={cn('bg-surface overflow-hidden border-b border-line', RULE, className)}>
      <dl className={cn('-mr-px -mb-px grid', cols)}>
        {items.map((item) => (
          <div
            key={item.id ?? item.label}
            className={cn(
              'flex min-w-0 flex-col gap-1 border-r border-b border-line py-3',
              INSET,
              RULE
            )}
          >
            <dt className={MICRO}>{item.label}</dt>
            {/* A figure too wide for its cell wraps rather than losing digits to an ellipsis. */}
            <dd
              className={cn(
                'text-foreground font-mono leading-6 font-medium tabular-nums [overflow-wrap:anywhere]',
                dense ? 'text-base' : 'text-lg',
                item.tone && item.tone !== 'plain' && TONE[item.tone]
              )}
            >
              {item.value}
            </dd>
            {item.sub ? <dd className="text-text-3 text-xs leading-4">{item.sub}</dd> : null}
          </div>
        ))}
      </dl>
    </div>
  )
}

/** A line of text where a panel has nothing to draw, such as too little history. */
export function PanelEmpty({ className, ...props }: React.ComponentProps<'p'>) {
  return <p className={cn('text-text-2 py-4 text-sm leading-5', INSET, className)} {...props} />
}

/** A score bar: the track in raised, the fill in the tone the score earns. */
export function ScoreBar({ score, className }: { score: number; className?: string }) {
  const fill = score >= 70 ? 'bg-profit' : score >= 40 ? 'bg-warning' : 'bg-loss'
  return (
    <div className={cn('bg-raised h-1 w-full overflow-hidden rounded-full', className)}>
      <div className={cn('h-full rounded-full', fill)} style={{ width: `${score}%` }} />
    </div>
  )
}

const NOTICE_TONE = {
  loss: 'bg-loss-soft border-loss/40 [&>svg]:text-loss',
  warning: 'bg-warning-soft border-warning/40 [&>svg]:text-warning',
  neutral: 'bg-raised border-line [&>svg]:text-text-2',
} as const

type NoticeProps = React.ComponentProps<'div'> & { tone: keyof typeof NOTICE_TONE }

/**
 * A boxed message in the look of the app's Alert, without Alert's live-region role:
 * these messages were plain boxes before the reskin, and a reskin adds no role.
 */
export function Notice({ tone, className, ...props }: NoticeProps) {
  return (
    <div
      className={cn(
        'text-foreground relative w-full rounded-md border p-3 text-sm leading-5 [&>svg]:absolute [&>svg]:top-3.5 [&>svg]:left-3 [&>svg]:size-4 [&>svg~*]:pl-6',
        NOTICE_TONE[tone],
        className
      )}
      {...props}
    />
  )
}
