import * as React from 'react'

import { cn } from '@/lib/utils'

const Textarea = React.forwardRef<HTMLTextAreaElement, React.ComponentProps<'textarea'>>(
  ({ className, ...props }, ref) => {
    return (
      <textarea
        className={cn(
          // Padding sits inside the 1px edge, so the text lands 10 by 12 from the outer edge.
          // Phones keep 16px text: iOS zooms the page into any field set smaller.
          'flex min-h-[80px] w-full rounded-md border border-edge bg-raised px-[11px] py-[9px] text-base text-foreground transition-colors placeholder:text-text-3 outline-none disabled:cursor-not-allowed disabled:opacity-50 md:text-sm',
          'focus-visible:border-brand focus-visible:outline-solid focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring',
          'aria-invalid:border-loss',
          className
        )}
        ref={ref}
        {...props}
      />
    )
  }
)
Textarea.displayName = 'Textarea'

export { Textarea }
