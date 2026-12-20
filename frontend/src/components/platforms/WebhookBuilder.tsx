import { BookOpen, Copy } from 'lucide-react'
import type { ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { JsonEditor } from '@/components/ui/json-editor'
import { cn } from '@/lib/utils'
import { PanelHeader, RULE, TABLET, TOUCH } from './parts'

/*
 * The webhook builder that /tradingview and /gocharting share: the inputs at
 * the left, the two things the trader copies (the URL, then the message) at
 * the right in the order the platform's alert dialog asks for them. Below
 * 1024 it is one column: URL, inputs, JSON, help. The parts sit in the DOM in
 * that order and grid lines place them from 1024, so Tab and a screen reader
 * follow the screen at every width.
 */

interface BuilderLayoutProps {
  webhook: ReactNode
  config: ReactNode
  json: ReactNode
  help: ReactNode
}

export function BuilderLayout({ webhook, config, json, help }: BuilderLayoutProps) {
  /*
   * From 1024: the inputs take rows 1-2 at the left and the help row 3, which
   * fills the rest of the page so the column hairline reaches the bottom; the
   * URL takes row 1 at the right and the JSON rows 2-3. The JSON spans the
   * flexible row, so its height lands there and the help stays right under
   * the inputs.
   */
  return (
    <div className="flex flex-1 flex-col lg:grid lg:grid-cols-[400px_minmax(0,1fr)] lg:grid-rows-[auto_auto_1fr] xl:grid-cols-[456px_minmax(0,1fr)]">
      <div className="lg:col-start-2 lg:row-start-1">{webhook}</div>
      <div
        className={cn(
          'lg:col-start-1 lg:row-span-2 lg:row-start-1 lg:border-r lg:border-line',
          RULE
        )}
      >
        {config}
      </div>
      <div className="flex min-h-0 flex-col lg:col-start-2 lg:row-span-2 lg:row-start-2">
        {json}
      </div>
      <div className={cn('lg:col-start-1 lg:row-start-3 lg:border-r lg:border-line', RULE)}>
        {help}
      </div>
    </div>
  )
}

interface WebhookUrlPanelProps {
  url: string
  description: string
  onCopy: () => void
}

export function WebhookUrlPanel({ url, description, onCopy }: WebhookUrlPanelProps) {
  return (
    <section className={cn('border-b border-line', RULE)}>
      <PanelHeader title="Webhook URL" meta={description} />
      <div className="flex items-center gap-2 p-3 xl:p-4">
        <code
          className="block h-9 min-w-0 flex-1 truncate rounded-md border border-edge bg-raised px-3 font-mono text-sm leading-[34px] text-foreground max-md:h-auto max-md:py-[11px] max-md:text-xs max-md:leading-4 max-md:break-all max-md:whitespace-normal"
          title={url}
        >
          {url}
        </code>
        <Button variant="secondary" size="lg" className={cn('shrink-0', TOUCH)} onClick={onCopy}>
          <Copy />
          Copy
        </Button>
      </div>
    </section>
  )
}

interface GeneratedJsonPanelProps {
  json: string
  onCopy: () => void
}

/** The message to paste into the alert. Copying it is the last step, so its Copy is the page's one primary. */
export function GeneratedJsonPanel({ json, onCopy }: GeneratedJsonPanelProps) {
  return (
    <section className={cn('flex flex-1 flex-col border-b border-line lg:border-b-0', RULE)}>
      <PanelHeader
        title="Generated JSON"
        action={
          <Button size="sm" className={cn(TOUCH, TABLET)} onClick={onCopy} disabled={!json}>
            <Copy />
            Copy
          </Button>
        }
      />
      <div className="relative lg:flex-1">
        {json ? (
          <div className="lg:absolute lg:inset-0 lg:[&_.cm-theme-none]:h-full">
            <JsonEditor value={json} readOnly className="h-full" />
          </div>
        ) : (
          <div className="p-8 text-center text-sm leading-5 text-text-2">
            <p>Fill in the form and click "Generate JSON" to see the output</p>
          </div>
        )}
      </div>
    </section>
  )
}

/** The inputs. */
export function ConfigPanel({ children }: { children: ReactNode }) {
  return (
    <section className={cn('border-b border-line', RULE)}>
      <PanelHeader title="Configuration" />
      <div className="space-y-4 p-3 xl:p-4">{children}</div>
    </section>
  )
}

/** The documentation band under the inputs. */
export function NeedHelp({ children }: { children: ReactNode }) {
  return (
    <section className={cn('space-y-3 border-b border-line p-3 xl:p-4', RULE)}>
      <div className="flex items-center gap-2 text-sm leading-5 font-semibold text-foreground">
        <BookOpen className="size-4" />
        Need Help?
      </div>
      {children}
    </section>
  )
}

/** A field's control: 36 on desktop and tablet, 44 below 768. */
export const CONTROL = 'h-9 max-md:h-11'

/** A select trigger's height is set on its data-size, which outranks a plain height class. */
export const TRIGGER = 'data-[size=default]:h-9 max-md:data-[size=default]:h-11'

/** A tab drawn as a segment: the chosen one lifts onto the surface, with no underline. */
export const SEGMENT =
  'rounded-sm border border-transparent after:hidden data-[state=active]:border-line data-[state=active]:bg-surface'
