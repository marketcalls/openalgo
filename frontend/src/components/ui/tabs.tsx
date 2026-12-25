import * as TabsPrimitive from '@radix-ui/react-tabs'
import type * as React from 'react'

import { cn } from '@/lib/utils'

function Tabs({ className, ...props }: React.ComponentProps<typeof TabsPrimitive.Root>) {
  return (
    <TabsPrimitive.Root
      data-slot="tabs"
      className={cn('flex flex-col gap-2', className)}
      {...props}
    />
  )
}

function TabsList({ className, ...props }: React.ComponentProps<typeof TabsPrimitive.List>) {
  return (
    <TabsPrimitive.List
      data-slot="tabs-list"
      className={cn(
        // The band's hairline is a panel rule, so it turns dashed in Analyzer.
        'text-text-2 inline-flex h-9 w-fit items-stretch justify-start border-b border-line [--tw-border-style:var(--rule-style)]',
        className
      )}
      {...props}
    />
  )
}

function TabsTrigger({ className, ...props }: React.ComponentProps<typeof TabsPrimitive.Trigger>) {
  return (
    <TabsPrimitive.Trigger
      data-slot="tabs-trigger"
      className={cn(
        'text-text-2 hover:text-foreground data-[state=active]:text-foreground relative inline-flex h-full flex-1 items-center justify-center gap-1.5 rounded-md px-3 text-sm leading-5 font-medium whitespace-nowrap transition-colors disabled:pointer-events-none disabled:opacity-50',
        // The underline overlaps the list's hairline by 1px so the current tab sits on it.
        'after:pointer-events-none after:absolute after:inset-x-0 after:-bottom-px after:h-0.5 data-[state=active]:after:bg-brand',
        // Drawn inside the tab: an outer ring would be clipped by a scrolling tab strip.
        'focus-visible:outline-2 focus-visible:-outline-offset-4 focus-visible:outline-ring',
        "[&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4",
        className
      )}
      {...props}
    />
  )
}

function TabsContent({ className, ...props }: React.ComponentProps<typeof TabsPrimitive.Content>) {
  return (
    <TabsPrimitive.Content
      data-slot="tabs-content"
      className={cn('flex-1 outline-none', className)}
      {...props}
    />
  )
}

export { Tabs, TabsList, TabsTrigger, TabsContent }
