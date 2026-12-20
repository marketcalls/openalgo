import { Moon, Sun } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { DraftTape } from '@/components/layout/DraftTape'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { useThemeStore } from '@/stores/themeStore'
import { PublicMenuSheet } from './PublicMenuSheet'
import { linksFor, type PublicPage } from './publicLinks'
import { RULE } from './publicStyles'

/**
 * The header of Home, FAQ and Download: the menu button below 1024, the logo,
 * the links from 1024 with the current page underlined in the accent, Download
 * (marked current on its own page), and the light and dark switch, which is
 * locked in Analyze mode as in the app's top bar.
 */
export function PublicHeader({ page }: { page: PublicPage }) {
  const { mode, appMode, toggleMode } = useThemeStore()
  const links = linksFor(page)

  return (
    <header className={cn('sticky top-0 z-30 w-full border-b border-line bg-canvas', RULE)}>
      <DraftTape />
      <nav className="flex h-14 items-center justify-between gap-2 px-1 sm:px-4 md:px-6 xl:px-12">
        <div className="flex h-full items-center gap-1 sm:gap-2">
          <PublicMenuSheet page={page} />
          <Link
            to="/"
            className="flex items-center gap-2 rounded-md px-2.5 py-1 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring sm:px-0"
          >
            <img src="/logo.png" alt="OpenAlgo" className="size-6" />
            <span className="hidden text-lg leading-7 font-semibold tracking-[-0.02em] font-stretch-[112.5%] sm:inline">
              OpenAlgo
            </span>
          </Link>

          <div className="ml-6 hidden h-full items-stretch gap-1 lg:flex xl:ml-8">
            {links.map((link) => {
              const current = link.page === page
              const button = (
                <Button variant="ghost" className={cn(current && 'text-foreground')}>
                  {link.label}
                </Button>
              )
              let entry: ReactNode
              if (link.internal) {
                entry = (
                  <Link to={link.href} aria-current={current ? 'page' : undefined}>
                    {button}
                  </Link>
                )
              } else {
                entry = (
                  <a href={link.href} target="_blank" rel="noopener noreferrer">
                    {button}
                  </a>
                )
              }
              return (
                <div key={link.href} className="relative flex items-center">
                  {entry}
                  {current && (
                    <span
                      aria-hidden="true"
                      className="absolute inset-x-0 -bottom-px h-0.5 bg-brand"
                    />
                  )}
                </div>
              )
            })}
          </div>
        </div>

        <div className="flex items-center gap-1 md:gap-2">
          <Link to="/download" aria-current={page === 'download' ? 'page' : undefined}>
            {/* A 36 button in a 44 target on phones. */}
            <Button className="relative h-9 before:absolute before:inset-x-0 before:-inset-y-1 md:h-8 md:before:hidden">
              Download
            </Button>
          </Link>
          <Button
            variant="ghost"
            size="icon"
            className="max-md:size-11"
            onClick={toggleMode}
            disabled={appMode !== 'live'}
            aria-label={mode === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'}
          >
            {mode === 'dark' ? (
              <Sun className="size-5 md:size-4" />
            ) : (
              <Moon className="size-5 md:size-4" />
            )}
          </Button>
        </div>
      </nav>
    </header>
  )
}
