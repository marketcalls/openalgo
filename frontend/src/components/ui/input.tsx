import type * as React from 'react'

import { cn } from '@/lib/utils'

function Input({ className, type, ...props }: React.ComponentProps<'input'>) {
  return (
    <input
      type={type}
      data-slot="input"
      className={cn(
        // 9px inside the 1px edge puts the text 10px from the outer edge, as Paper draws it.
        // Phones keep 16px text: iOS zooms the page into any field set smaller.
        'file:text-foreground placeholder:text-text-3 selection:bg-primary selection:text-primary-foreground bg-raised border-edge h-8 w-full min-w-0 rounded-md border px-[9px] py-1 text-base text-foreground transition-colors outline-none file:inline-flex file:h-7 file:border-0 file:bg-transparent file:text-sm file:font-medium disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-50 md:text-sm',
        // An outline rather than a ring: its 2px offset stays clear on any ground, where a
        // ring offset would paint one fixed colour.
        'focus-visible:border-brand focus-visible:outline-solid focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring',
        'aria-invalid:border-loss',
        className
      )}
      {...props}
    />
  )
}

export { Input }
