import { useQuery } from '@tanstack/react-query'
import { CircleArrowUp } from 'lucide-react'
import { useState } from 'react'
import { getUpdateStatus, UPDATE_STATUS_KEY } from '@/api/updateCheck'
import { Button } from '@/components/ui/button'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { formatDay } from '@/lib/deviceText'

/** The newest version the trader chose to hide. A newer release shows again. */
export const UPDATE_DISMISSED_KEY = 'oa-update-dismissed-version'

const HOUR_MS = 60 * 60 * 1000

function readDismissed(): string | null {
  try {
    return window.localStorage.getItem(UPDATE_DISMISSED_KEY)
  } catch {
    return null
  }
}

function writeDismissed(version: string): void {
  try {
    window.localStorage.setItem(UPDATE_DISMISSED_KEY, version)
  } catch {
    // Not remembered; the badge stays hidden for this page.
  }
}

const LINK =
  'rounded-sm text-sm font-medium text-foreground underline decoration-current/45 underline-offset-4 outline-ring hover:decoration-current focus-visible:outline-2 focus-visible:outline-offset-2'

/**
 * A newer OpenAlgo release, in the header: a quiet badge, and a panel with
 * what is new and the steps that update this install. Nothing shows when
 * there is no newer release, the check is off, or the server does not answer
 * in the expected shape.
 */
export function UpdateBadge() {
  const [dismissed, setDismissed] = useState(readDismissed)
  const [open, setOpen] = useState(false)
  const { data } = useQuery({
    queryKey: UPDATE_STATUS_KEY,
    queryFn: getUpdateStatus,
    retry: false,
    staleTime: HOUR_MS,
    refetchInterval: HOUR_MS,
    refetchOnWindowFocus: false,
  })

  const update = data?.update
  if (!data || !update || update.version === dismissed) return null

  const published = formatDay(update.published_at)

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          variant="outline"
          // Drawn 32 high on every screen; on phones an invisible band takes
          // the tap target to 44 without crowding the 48px bar.
          className="relative px-2.5 text-xs before:absolute before:inset-x-0 before:-inset-y-1.5 md:before:hidden"
          aria-label={`OpenAlgo ${update.version} is available`}
          title={`OpenAlgo ${update.version} is available`}
        >
          <CircleArrowUp className="size-4" aria-hidden="true" />
          {/* From md the tabs need the room, so the label waits for 2xl. */}
          <span className="md:hidden">Update</span>
          <span className="hidden 2xl:inline">v{update.version} available</span>
        </Button>
      </PopoverTrigger>
      <PopoverContent
        align="end"
        className="flex max-h-[min(32rem,calc(100vh-5rem))] w-80 flex-col gap-4 overflow-y-auto sm:w-96"
      >
        <div className="space-y-1">
          <h2 className="text-sm font-semibold">OpenAlgo {update.version} is available</h2>
          <p className="text-xs text-text-2">
            {update.name}
            {published && `, published ${published}`}. This install runs {data.current_version}.
          </p>
        </div>

        {update.highlights.length > 0 && (
          <section className="space-y-1">
            <h3 className="text-xs font-medium text-text-2">What is new</h3>
            <ul className="list-disc space-y-1 pl-4 text-sm">
              {update.highlights.map((point) => (
                <li key={point}>{point}</li>
              ))}
            </ul>
          </section>
        )}

        {update.steps.length > 0 && (
          <section className="space-y-1">
            <h3 className="text-xs font-medium text-text-2">
              How to update ({update.install.label})
            </h3>
            <ol className="list-decimal space-y-2 pl-4 text-sm">
              {update.steps.map((step) => (
                <li key={step.text}>
                  <p>{step.text}</p>
                  {step.commands.length > 0 && (
                    <pre className="mt-1 whitespace-pre-wrap break-all rounded-md border border-line bg-raised px-2 py-1 font-mono text-xs">
                      {step.commands.join('\n')}
                    </pre>
                  )}
                </li>
              ))}
            </ol>
          </section>
        )}

        <div className="flex flex-wrap items-center gap-4">
          <a href={update.url} target="_blank" rel="noopener noreferrer" className={LINK}>
            Release notes
          </a>
          <a href={update.guide_url} target="_blank" rel="noopener noreferrer" className={LINK}>
            Upgrade guide
          </a>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="ml-auto"
            onClick={() => {
              writeDismissed(update.version)
              setDismissed(update.version)
              setOpen(false)
            }}
          >
            Not now
          </Button>
        </div>
      </PopoverContent>
    </Popover>
  )
}
