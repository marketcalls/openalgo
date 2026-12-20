import type { LucideIcon } from 'lucide-react'
import type * as React from 'react'
import { DraftTape } from '@/components/layout/DraftTape'
import { Footer } from '@/components/layout/Footer'
import { cn } from '@/lib/utils'
import { PLATE_TITLE, RULE } from './signInStyles'

/**
 * The frame of the pages before the app opens (Reset Password, the broker
 * pages and the status pages); Sign in and Setup use CentredSignInFrame. No
 * rail, top bar or mode switch: the Analyzer tape, then a 48 band with the
 * mark and the wordmark, then the page body, then the footer the home page
 * ends with. The band is not a link.
 */
export function SignInFrame({
  children,
  ground = 'canvas',
}: {
  children: React.ReactNode
  /** canvas under a split body (the plate); surface under a page body such as Select Broker. */
  ground?: 'canvas' | 'surface'
}) {
  return (
    <div className="flex min-h-dvh flex-col bg-canvas text-foreground">
      <DraftTape />
      <header
        className={cn(
          'flex h-12 shrink-0 items-center gap-2 border-b border-line bg-canvas px-4 md:px-6',
          RULE
        )}
      >
        <img src="/logo.png" alt="" className="size-6" />
        <span className="text-base leading-6 font-semibold tracking-[-0.01em] font-stretch-[112.5%]">
          OpenAlgo
        </span>
      </header>
      <main
        className={cn('flex flex-1 flex-col', ground === 'surface' ? 'bg-surface' : 'bg-canvas')}
      >
        {children}
      </main>
      <Footer />
    </div>
  )
}

/**
 * Sign in and Setup as main laid them out, by the owner's choice: the page's
 * welcome and its form side by side from 1024, centred on the screen, with no
 * band above. The Analyzer tape still runs along the top, and the footer every
 * page before the app opens ends with sits at the foot.
 */
export function CentredSignInFrame({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex min-h-dvh flex-col bg-canvas text-foreground">
      <DraftTape />
      <main className="flex flex-1 items-center justify-center px-4 py-8 md:px-6 md:py-12">
        {children}
      </main>
      <Footer />
    </div>
  )
}

type SignInSplitProps = {
  /** The page title and its lead. Leads when the body stacks below 1024. */
  head: React.ReactNode
  /**
   * A section that opens the work (Broker Configuration's broker choice): under
   * the head on the plate from 1024, at the top of the panel when the body stacks.
   */
  panelHead?: React.ReactNode
  /** The work: fields, choices and the page's actions, on the surface. */
  panel: React.ReactNode
  /** Context read once (alerts, links). Last when the body stacks. */
  rest?: React.ReactNode
  /** Login only: its panel carries its own title, so it leads when the body stacks. */
  panelFirst?: boolean
}

const INNER = 'w-full max-w-[35rem]'

function present(node: React.ReactNode): boolean {
  return node !== undefined && node !== null && node !== false
}

type Blocks = { hasRest: boolean; hasPanelHead: boolean; panelFirst: boolean }

/** Where each block of the split sits, stacked and from 1024. */
function splitClasses({ hasRest, hasPanelHead, panelFirst }: Blocks) {
  // With a rest or a panel head below it the head hands the gap on; on its own it fills the plate.
  let headPad = 'pb-6 md:pb-8 lg:row-span-2'
  if (hasRest && panelFirst) headPad = 'pb-0'
  else if (hasRest || hasPanelHead) headPad = 'pb-6 md:pb-8 lg:pb-0'
  return {
    grid: hasPanelHead ? 'lg:grid-rows-[auto_auto_1fr]' : 'lg:grid-rows-[auto_1fr]',
    head: cn(headPad, panelFirst && 'max-lg:border-t'),
    // Under a panel head the fields follow its section 20 below, as one form.
    panel: hasPanelHead
      ? 'pt-5 md:pt-5 lg:row-span-3 lg:pt-8'
      : cn('lg:row-span-2', !panelFirst && 'max-lg:border-t'),
    panelHead: hasRest ? 'lg:pb-6' : 'lg:row-span-2 lg:pb-12',
    rest: cn(
      hasPanelHead ? 'lg:row-start-3' : 'lg:row-start-2',
      !panelFirst && 'max-lg:border-t md:max-lg:pt-8'
    ),
  }
}

/**
 * The split body: the plate on canvas at the left, the panel on surface at
 * the right from 1024, its first line level with the plate heading. Below
 * 1024 one column, in reading order: the plate head, the panel, the rest of
 * the plate, so the page title never falls below the form.
 */
export function SignInSplit({
  head,
  panelHead,
  panel,
  rest,
  panelFirst = false,
}: SignInSplitProps) {
  const hasRest = present(rest)
  // Rendered once and placed by the grid, so its fields keep one id and one tab stop.
  const hasPanelHead = present(panelHead) && !panelFirst
  const place = splitClasses({ hasRest, hasPanelHead, panelFirst })
  const panelBlock = (
    <div
      className={cn(
        'border-line bg-surface px-4 py-6 md:px-8 md:py-8 lg:col-start-2 lg:row-start-1 lg:border-l lg:pb-12 xl:px-12 xl:pt-12',
        place.panel,
        RULE
      )}
    >
      <div className={INNER}>{panel}</div>
    </div>
  )
  return (
    // Stacked, the last block grows to the foot of the screen so its ground does too.
    <div
      className={cn(
        'flex flex-1 flex-col [&>:last-child]:grow lg:grid lg:grid-cols-[minmax(0,1fr)_35rem]',
        place.grid
      )}
    >
      {panelFirst && panelBlock}
      <div
        className={cn(
          'border-line bg-canvas px-4 pt-6 md:px-8 md:pt-8 lg:col-start-1 lg:row-start-1 xl:px-16 xl:pt-12',
          place.head,
          RULE
        )}
      >
        <div className={INNER}>{head}</div>
      </div>
      {hasPanelHead && (
        // Stacked, it opens the surface under a full-width hairline; on the plate the
        // hairline spans the column, over the section.
        <div
          className={cn(
            'border-line bg-surface px-4 pt-6 max-lg:border-t md:px-8 md:pt-8 lg:col-start-1 lg:row-start-2 lg:bg-canvas lg:pt-6 xl:px-16',
            place.panelHead,
            RULE
          )}
        >
          <div className={cn(INNER, 'border-line lg:border-t lg:pt-6', RULE)}>{panelHead}</div>
        </div>
      )}
      {!panelFirst && panelBlock}
      {hasRest && (
        <div
          className={cn(
            'border-line bg-canvas px-4 pt-6 pb-6 md:px-8 md:pb-8 lg:col-start-1 lg:pb-12 xl:px-16',
            place.rest,
            RULE
          )}
        >
          <div className={INNER}>{rest}</div>
        </div>
      )}
    </div>
  )
}

/** The plate heading at the family's display size. */
export function PlateTitle({
  as: Tag = 'h1',
  className,
  ...props
}: React.ComponentProps<'h1'> & { as?: 'h1' | 'div' }) {
  return <Tag className={cn(PLATE_TITLE, 'text-foreground', className)} {...props} />
}

/** A 40 tile holding the page's glyph, raised and untinted, before a plate heading. */
export function MarkTile({ icon: Icon, className }: { icon: LucideIcon; className?: string }) {
  return (
    <div
      aria-hidden="true"
      className={cn(
        'flex size-10 shrink-0 items-center justify-center rounded-md border border-line bg-raised text-foreground',
        className
      )}
    >
      <Icon className="size-5" strokeWidth={1.5} />
    </div>
  )
}
