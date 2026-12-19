import { ArrowRight, Download, LogIn } from 'lucide-react'
import { Link } from 'react-router'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { DISPLAY, GUTTER, MICRO } from './publicStyles'

// Open Varsity (openalgo.in/learn) course count, shown in the hero pill.
const VARSITY_COURSES = 13

/**
 * The first section of Home, centred and on its own: the hero copy with
 * Login, the daily action, as its one primary.
 */
export function HomeHero() {
  return (
    <section className={cn('pt-16 pb-8 md:pt-24 md:pb-12 xl:pt-28 xl:pb-16', GUTTER)}>
      <div className="mx-auto flex max-w-4xl flex-col items-center text-center">
        <a
          href="https://www.openalgo.in/learn"
          target="_blank"
          rel="noopener noreferrer"
          className="mb-8 inline-flex min-h-11 max-w-full flex-wrap items-center justify-center gap-x-2 gap-y-0.5 rounded-md border border-line bg-surface px-3 py-1.5 text-sm leading-5 text-text-2 transition-colors duration-120 ease-out hover:bg-raised hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring motion-reduce:transition-none sm:min-h-8 sm:flex-nowrap sm:rounded-full sm:py-1"
        >
          <span className={cn(MICRO, 'basis-full text-foreground sm:basis-auto')}>New Here</span>
          <span>- Learn Free on Open Varsity, {VARSITY_COURSES} Courses</span>
          <ArrowRight aria-hidden="true" className="size-4 shrink-0" />
        </a>
        <h1 className={cn(DISPLAY, 'mb-6')}>
          <span className="block text-foreground">Your Personal</span>
          <span className="block text-text-2">Trading Platform</span>
        </h1>
        <p className="mb-3 max-w-[36rem] text-base leading-6 font-semibold text-foreground md:text-lg md:leading-7">
          A modern, self-hosted trading terminal built for the next decade. Open source and
          community driven.
        </p>
        <p className="mb-8 max-w-[36rem] text-sm leading-5 text-text-2 md:mb-10 md:text-base md:leading-6">
          Chart, trade and automate across 40 brokers, with AI agents built in.
        </p>
        <div className="grid w-full grid-cols-2 gap-3 sm:flex sm:w-auto sm:justify-center">
          <Button size="touch" asChild>
            <Link to="/login">
              <LogIn />
              Login
            </Link>
          </Button>
          <Button size="touch" variant="outline" asChild>
            <Link to="/download">
              <Download />
              Download
            </Link>
          </Button>
        </div>
      </div>
    </section>
  )
}
