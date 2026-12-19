import { Download, Menu } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'
import { Button } from '@/components/ui/button'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from '@/components/ui/sheet'
import { cn } from '@/lib/utils'
import { linksFor, type PublicLink, type PublicPage } from './publicLinks'
import { RULE } from './publicStyles'

const ROW =
  'relative flex min-h-11 items-center gap-3 rounded-md px-3 text-sm leading-5 transition-colors duration-120 ease-out outline-ring touch-manipulation focus-visible:outline-2 focus-visible:-outline-offset-2 motion-reduce:transition-none'

function MenuRow({
  link,
  current,
  onNavigate,
}: {
  link: PublicLink
  current: boolean
  onNavigate: () => void
}) {
  const className = cn(
    ROW,
    current
      ? 'bg-pressed font-medium text-foreground'
      : 'text-text-2 hover:bg-raised hover:text-foreground active:bg-pressed'
  )
  const content = (
    <>
      {current && (
        <span
          aria-hidden="true"
          className="absolute inset-y-0 left-0 w-0.5 rounded-l-md bg-brand"
        />
      )}
      <link.icon aria-hidden="true" className="size-5 shrink-0" />
      {link.label}
    </>
  )
  if (link.internal) {
    return (
      <Link
        to={link.href}
        aria-current={current ? 'page' : undefined}
        className={className}
        onClick={onNavigate}
      >
        {content}
      </Link>
    )
  }
  // Another site opens in a new tab and leaves the sheet open.
  return (
    <a href={link.href} target="_blank" rel="noopener noreferrer" className={className}>
      {content}
    </a>
  )
}

/**
 * The phone and tablet menu of the public pages: the menu button and the left
 * sheet with the header's links, Download as its one primary.
 */
export function PublicMenuSheet({ page }: { page: PublicPage }) {
  const [open, setOpen] = useState(false)
  const close = () => setOpen(false)
  const links = linksFor(page)
  // Download sits after FAQ, before the other sites.
  const internal = links.filter((link) => link.internal)
  const external = links.filter((link) => !link.internal)

  return (
    <Sheet open={open} onOpenChange={setOpen}>
      <SheetTrigger asChild className="lg:hidden">
        <Button variant="ghost" size="icon-touch" aria-label="Open menu" className="md:size-9">
          <Menu className="size-5" />
        </Button>
      </SheetTrigger>
      <SheetContent side="left" className="w-80 gap-0 overflow-y-auto overscroll-contain p-0">
        <SheetHeader className="sr-only">
          <SheetTitle>Navigation Menu</SheetTitle>
          <SheetDescription>Main navigation and quick access links</SheetDescription>
        </SheetHeader>
        <div
          className={cn('flex h-14 shrink-0 items-center gap-3 border-b border-line px-4', RULE)}
        >
          <img src="/logo.png" alt="OpenAlgo" className="size-6" />
          <span className="text-lg leading-7 font-semibold tracking-[-0.02em] font-stretch-[112.5%]">
            OpenAlgo
          </span>
        </div>
        <div className="flex flex-col gap-1 p-2">
          {internal.map((link) => (
            <MenuRow key={link.href} link={link} current={link.page === page} onNavigate={close} />
          ))}
          <Button asChild size="touch" className="my-1 w-full">
            <Link
              to="/download"
              aria-current={page === 'download' ? 'page' : undefined}
              onClick={close}
            >
              <Download className="size-5" />
              Download
            </Link>
          </Button>
          {external.map((link) => (
            <MenuRow key={link.href} link={link} current={false} onNavigate={close} />
          ))}
        </div>
      </SheetContent>
    </Sheet>
  )
}
