import { Monitor } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { readJsonReply } from '@/lib/jsonReply'
import { cn } from '@/lib/utils'
import { useSessionStore } from '@/stores/sessionStore'

// 44 targets on phones, where the four links share one row.
const SOCIAL =
  'inline-flex h-11 items-center rounded-md px-2 text-sm text-text-2 transition-colors duration-120 ease-out hover:text-foreground focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring motion-reduce:transition-none md:h-8'

interface FooterProps {
  className?: string
}

export function Footer({ className }: FooterProps) {
  const [version, setVersion] = useState<string>('')
  const activeSessionCount = useSessionStore((s) => s.activeSessionCount)

  // react-doctor-disable-next-line react-doctor/no-fetch-in-effect -- runs once on mount with no dependencies, so no reply can race another, and a reply after unmount only sets state React ignores
  useEffect(() => {
    const fetchVersion = async () => {
      try {
        const response = await fetch('/auth/app-info')
        const data = await readJsonReply(response)
        if (data.status === 'success') {
          setVersion(data.version)
        }
      } catch (_error) {}
    }

    fetchVersion()
  }, [])

  const tags = Boolean(version) || activeSessionCount > 0

  return (
    <footer
      className={cn(
        'mt-auto border-t border-line bg-canvas [--tw-border-style:var(--rule-style)]',
        className
      )}
    >
      <div className="flex flex-col gap-3 px-4 py-4 text-sm leading-5 text-text-2 md:min-h-14 md:flex-row md:flex-wrap md:items-center md:justify-between md:gap-x-6 md:gap-y-2 md:px-6 md:py-3 xl:px-12">
        <div className="flex flex-col gap-1 md:flex-row md:flex-wrap md:items-center md:gap-x-4">
          <div className="flex items-center gap-2 md:gap-3">
            <span>Copyright 2026</span>
            <span aria-hidden="true" className="hidden text-line-strong md:inline">
              |
            </span>
            <a
              href="https://www.openalgo.in"
              className="rounded-sm font-medium text-foreground underline decoration-current/45 underline-offset-4 hover:decoration-current focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
              target="_blank"
              rel="noopener noreferrer"
            >
              www.openalgo.in
            </a>
          </div>
          <span>Open Source Algo Platform for Everyone</span>
        </div>

        <div className="flex flex-col items-start gap-2 md:flex-row md:items-center md:gap-3">
          {tags && (
            <div className="flex flex-wrap items-center gap-2">
              {version && (
                <Badge variant="outline" className="gap-0 bg-canvas font-mono text-foreground">
                  <span className="opacity-75">v</span>
                  <span>{version}</span>
                </Badge>
              )}
              {activeSessionCount > 0 && (
                <Badge variant="outline" className="bg-canvas text-foreground">
                  <Monitor />
                  <span>
                    {activeSessionCount} {activeSessionCount === 1 ? 'session' : 'sessions'}
                  </span>
                </Badge>
              )}
              <span aria-hidden="true" className="hidden text-line-strong md:inline">
                |
              </span>
            </div>
          )}

          {/* Social links as words, not brand marks: one icon weight and no fills. */}
          <div className="-mx-2 flex items-center md:mx-0 md:gap-1">
            <a
              href="https://github.com/marketcalls/openalgo"
              target="_blank"
              rel="noopener noreferrer"
              aria-label="GitHub"
              className={SOCIAL}
            >
              GitHub
            </a>
            <a
              href="https://openalgo.in/discord"
              target="_blank"
              rel="noopener noreferrer"
              aria-label="Discord"
              title="Join our Discord community"
              className={SOCIAL}
            >
              Discord
            </a>
            <a
              href="https://x.com/openalgoHQ"
              target="_blank"
              rel="noopener noreferrer"
              aria-label="X (Twitter)"
              title="Follow us on X"
              className={SOCIAL}
            >
              X
            </a>
            <a
              href="https://www.youtube.com/@openalgo"
              target="_blank"
              rel="noopener noreferrer"
              aria-label="YouTube"
              title="Subscribe to our YouTube channel"
              className={SOCIAL}
            >
              YouTube
            </a>
          </div>
        </div>
      </div>
    </footer>
  )
}
