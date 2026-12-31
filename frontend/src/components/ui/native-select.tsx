import { ChevronDown } from 'lucide-react'
import type * as React from 'react'

import { cn } from '@/lib/utils'

/**
 * A native select drawn as the library's select trigger: raised fill, 1px
 * edge, the text 10px from the outer edge and a drawn chevron 8px in where the
 * browser's arrow would be. Use it where the operating system's own picker is
 * wanted, or where a test reads a real select.
 *
 * The fill stays opaque and the text in the foreground colour, because the
 * browser paints the open list on the select's own background in its text
 * colour, and a see-through select leaves that list unreadable. Phones keep
 * 16px text, as iOS zooms the page into any field set smaller. The select is
 * 44 high; where its form steps down to 36, the caller adds that height, so
 * the select matches the inputs beside it.
 */
function NativeSelect({ className, ...props }: React.ComponentProps<'select'>) {
  return (
    <div data-slot="native-select-wrapper" className="relative min-w-0">
      <select
        data-slot="native-select"
        className={cn(
          'peer flex h-11 w-full min-w-0 appearance-none truncate rounded-md border border-edge bg-raised pr-8 pl-[9px] text-base text-foreground transition-colors outline-none disabled:cursor-not-allowed disabled:opacity-50 md:text-sm',
          'focus-visible:border-brand focus-visible:outline-solid focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring',
          'aria-invalid:border-loss',
          className
        )}
        {...props}
      />
      <ChevronDown
        aria-hidden="true"
        className="pointer-events-none absolute top-1/2 right-2 size-4 -translate-y-1/2 text-text-3 peer-disabled:opacity-50"
      />
    </div>
  )
}

export { NativeSelect }
