import { Slot } from '@radix-ui/react-slot'
import { cva, type VariantProps } from 'class-variance-authority'
import type * as React from 'react'

import { cn } from '@/lib/utils'

// The 20px height comes from the 16px line, 1px padding and a 1px border
// rather than a fixed h-5, because many callers still pass their own text size
// and padding, and a fixed height would clip them.
//
// Codes (NSE, BUY, MIS, LIMIT) are mono and words are sans, but only the
// caller knows which it is printing, so it adds font-mono itself.
const badgeVariants = cva(
  'inline-flex w-fit shrink-0 items-center justify-center gap-1 overflow-hidden whitespace-nowrap rounded-sm border border-transparent px-1.5 py-px text-xs font-medium transition-[color,background-color,border-color] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring aria-invalid:border-loss [&>svg]:pointer-events-none [&>svg]:size-3',
  {
    variants: {
      variant: {
        // The existing names keep their old treatment in v3 colours: default
        // and destructive stay solid, secondary and outline stay quiet.
        default: 'bg-ink text-on-ink [a&]:hover:bg-ink/88',
        secondary: 'bg-raised text-text-2 [a&]:hover:bg-pressed',
        destructive: 'bg-loss text-on-fill [a&]:hover:bg-loss/88',
        outline: 'border-line bg-transparent text-text-2 [a&]:hover:bg-raised',
        // Tones are soft by default: a tinted ground behind the strong colour.
        // Hue is spent only on side, outcome and state.
        accent: 'bg-brand-soft text-brand',
        profit: 'bg-profit-soft text-profit',
        loss: 'bg-loss-soft text-loss',
        buy: 'bg-buy-soft text-buy',
        sell: 'bg-sell-soft text-sell',
        warning: 'bg-warning-soft text-warning',
        // Info has no soft token; 16% of the strong colour is the soft ground
        // the design draws for it.
        info: 'bg-info/16 text-info',
        count: 'min-w-[18px] rounded-full bg-raised px-1 py-0 font-mono text-text-2',
        // Status pill: the dot carries the tone so the broker's word stays in
        // text colour and reads in every look. Working is text-2, never the
        // accent, which would read as "the current thing".
        'status-working':
          'gap-1.5 rounded-full bg-transparent px-0 font-normal text-foreground before:size-1.5 before:shrink-0 before:rounded-full before:bg-text-2',
        'status-done':
          'gap-1.5 rounded-full bg-transparent px-0 font-normal text-foreground before:size-1.5 before:shrink-0 before:rounded-full before:bg-profit',
        'status-failed':
          'gap-1.5 rounded-full bg-transparent px-0 font-normal text-foreground before:size-1.5 before:shrink-0 before:rounded-full before:bg-loss',
        'status-warning':
          'gap-1.5 rounded-full bg-transparent px-0 font-normal text-foreground before:size-1.5 before:shrink-0 before:rounded-full before:bg-warning',
        'status-off':
          'gap-1.5 rounded-full bg-transparent px-0 font-normal text-foreground before:size-1.5 before:shrink-0 before:rounded-full before:bg-text-3',
        // A word the tone map does not know keeps an empty ring, so it is
        // never shown as done or failed by guess.
        'status-unknown':
          'gap-1.5 rounded-full bg-transparent px-0 font-normal text-foreground before:size-1.5 before:shrink-0 before:rounded-full before:border before:border-edge',
      },
    },
    defaultVariants: {
      variant: 'default',
    },
  }
)

function Badge({
  className,
  variant,
  asChild = false,
  ...props
}: React.ComponentProps<'span'> & VariantProps<typeof badgeVariants> & { asChild?: boolean }) {
  const Comp = asChild ? Slot : 'span'

  return <Comp data-slot="badge" className={cn(badgeVariants({ variant }), className)} {...props} />
}

export { Badge, badgeVariants }
