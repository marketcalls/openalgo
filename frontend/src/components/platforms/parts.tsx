import { AlertTriangle, ArrowLeft } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { RULE } from '@/lib/classes'
import { cn } from '@/lib/utils'

/*
 * Parts shared by the Platforms family: /platforms, /tradingview, /gocharting
 * and the four /chartink pages. The alerts family (/alerts, /slack, /discord,
 * /whatsapp, the four /telegram pages and their shared parts) takes RULE and
 * TOUCH from here too, so both families draw the same hairline and touch
 * size. Each part is presentational; the pages keep their requests, handlers
 * and toasts.
 */

/** A hairline that turns dashed in Analyzer. */
export { RULE }

/** Every control reaches 44 below 768. */
export const TOUCH = 'max-md:h-11 max-md:px-[15px] max-md:text-sm'

/** Page buttons are 36 from 768 to 1279, a size to tap on a tablet; desktop keeps the button's own size. */
export const TABLET = 'md:max-xl:h-9 md:max-xl:px-[15px] md:max-xl:text-sm'

/** A band's two buttons: below 768 they share the row, 44 high; from 768 to 1279 they are 36. */
export const PHONE_SHARE = cn('max-md:h-11 max-md:flex-1 max-md:px-[15px]', TABLET)

/**
 * The page's root: edge to edge in the frame (data-page-flush). With `fill`
 * the body reaches the status strip from 1024 up, the space the frame leaves
 * (--frame-h), so a column hairline runs to it.
 */
export function PageRoot({ fill = false, children }: { fill?: boolean; children: ReactNode }) {
  return (
    <div
      data-page-flush
      className={cn('flex min-w-0 flex-col', fill && 'lg:min-h-[calc(100dvh-var(--frame-h))]')}
    >
      {children}
    </div>
  )
}

interface PageBandProps {
  /** The page's own heading. The top bar shows it from 768 up, so there it is for screen readers only. */
  title: ReactNode
  /**
   * Keep the heading on screen at every width. For a page whose heading is its data (a strategy's
   * name): the top bar's title comes from the path, so it cannot show that name.
   */
  titleVisible?: boolean
  description: ReactNode
  /** A back link, drawn first. Its label can carry a strategy's name, so it wraps rather than run off. */
  back?: { to: string; label: ReactNode }
  /** A status pill before the description. */
  status?: ReactNode
  /** The page's own buttons at the right; one row of their own below 768. */
  actions?: ReactNode
}

/**
 * The band under the top bar: back link, status, the page's description and
 * its actions on one 56 row. Below 768 they stack: back link, heading,
 * description, then the actions. The description wraps rather than cut off,
 * because it can carry a strategy's name or its creation date.
 */
export function PageBand({
  title,
  titleVisible = false,
  description,
  back,
  status,
  actions,
}: PageBandProps) {
  return (
    <div
      className={cn(
        'flex flex-col gap-1 border-b border-line bg-surface px-3 py-3 md:min-h-14 md:flex-row md:items-center md:gap-3 md:py-2 xl:px-4',
        RULE
      )}
    >
      {back && (
        <>
          {/* Capped so a long name in the label wraps here first instead of squeezing the description beside it. */}
          <Button
            variant="ghost"
            asChild
            className="h-auto min-h-8 w-fit min-w-0 shrink px-0 py-1 text-left whitespace-normal wrap-anywhere text-text-2 hover:bg-transparent hover:text-foreground has-[>svg]:px-0 max-md:min-h-11 md:max-w-[40%] lg:max-w-[50%]"
          >
            <Link to={back.to}>
              <ArrowLeft />
              {back.label}
            </Link>
          </Button>
          <span aria-hidden="true" className="hidden h-[18px] w-px shrink-0 bg-line md:block" />
        </>
      )}
      <div className="flex min-w-0 flex-1 flex-col gap-1 md:flex-row md:flex-wrap md:items-center md:gap-x-3">
        <h1
          className={cn(
            'min-w-0 text-lg leading-7 font-semibold wrap-anywhere text-foreground',
            !titleVisible && 'md:sr-only'
          )}
        >
          {title}
        </h1>
        <div className="flex min-w-0 items-center gap-2">
          {status}
          <p className="min-w-0 text-sm leading-5 wrap-anywhere text-text-2">{description}</p>
        </div>
      </div>
      {actions && <div className="flex shrink-0 gap-2 pt-2 md:pt-0">{actions}</div>}
    </div>
  )
}

interface PanelHeaderProps {
  title: ReactNode
  /** One quiet line beside the title; under it below 768, or when the row is too narrow. */
  meta?: ReactNode
  /** A button at the right end of the header. */
  action?: ReactNode
  className?: string
}

/** The 40 header of a panel on hairlines: title, its meta line and one action. */
export function PanelHeader({ title, meta, action, className }: PanelHeaderProps) {
  return (
    <div
      className={cn(
        'flex min-h-10 flex-wrap items-center gap-x-3 gap-y-2 border-b border-line px-3 py-2 xl:px-4',
        RULE,
        className
      )}
    >
      {/* The meta drops under the title when the row is too narrow for both on one line. */}
      <div className="flex min-w-0 flex-1 flex-col md:flex-row md:flex-wrap md:items-baseline md:gap-x-2">
        <div className="shrink-0 text-sm leading-5 font-semibold text-foreground">{title}</div>
        {meta && (
          <div className="text-sm leading-5 text-text-2 md:text-xs md:text-text-3">{meta}</div>
        )}
      </div>
      {action}
    </div>
  )
}

/** Shown when the server's HOST_SERVER points at this machine, which no outside platform can reach. */
export function LocalhostWarning({ platform }: { platform: string }) {
  return (
    <div className={cn('border-b border-line p-3 xl:p-4', RULE)}>
      <Alert variant="destructive" className="[&_code]:font-mono [&_code]:text-xs">
        <AlertTriangle />
        <AlertTitle>Webhook URL not accessible!</AlertTitle>
        <AlertDescription>
          {platform} cannot send alerts to localhost. Use <strong>ngrok</strong>,{' '}
          <strong>Cloudflare Tunnel</strong>, <strong>VS Code Dev Tunnel</strong>, or a{' '}
          <strong>custom domain</strong> to expose your OpenAlgo instance to the internet. Update{' '}
          <code>HOST_SERVER</code> in your <code>.env</code> file with your external URL.
        </AlertDescription>
      </Alert>
    </div>
  )
}
