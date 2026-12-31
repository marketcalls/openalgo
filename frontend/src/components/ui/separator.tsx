'use client'

import * as SeparatorPrimitive from '@radix-ui/react-separator'
import type * as React from 'react'

import { cn } from '@/lib/utils'

// Drawn as a border, not a filled box, because a fill cannot be dashed and
// Analyzer dashes every hairline between panels. Tailwind's border-t and
// border-l read their style from --tw-border-style, so pointing that at
// --rule-style makes the line solid in Live and dashed in Analyzer.
function Separator({
  className,
  orientation = 'horizontal',
  decorative = true,
  ...props
}: React.ComponentProps<typeof SeparatorPrimitive.Root>) {
  return (
    <SeparatorPrimitive.Root
      data-slot="separator"
      decorative={decorative}
      orientation={orientation}
      className={cn(
        'shrink-0 border-line [--tw-border-style:var(--rule-style)] data-[orientation=horizontal]:h-px data-[orientation=horizontal]:w-full data-[orientation=horizontal]:border-t data-[orientation=vertical]:h-full data-[orientation=vertical]:w-px data-[orientation=vertical]:border-l',
        className
      )}
      {...props}
    />
  )
}

export { Separator }
