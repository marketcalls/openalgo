import { Slot } from '@radix-ui/react-slot'
import { cva, type VariantProps } from 'class-variance-authority'
import type * as React from 'react'

import { cn } from '@/lib/utils'

// Every variant carries a 1px border, transparent where none is drawn, so a
// filled and an outlined button of one size are the same box. The padding is
// one pixel short of the side inset for that reason: border plus padding is
// the 8 / 10 / 12 / 16 inset DESIGN.md measures from the outer edge.
//
// Focus is an outline, not a box-shadow ring: an outline offset shows the
// ground behind the button, so it reads on canvas, surface and overlay alike.
// No outline-none at rest, because Tailwind's outline-2 reads the outline
// style that outline-none would have set to none.
const buttonVariants = cva(
  "inline-flex shrink-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-md border border-transparent font-medium transition-[color,background-color,border-color,text-decoration-color,opacity] duration-120 ease-out motion-reduce:transition-none disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring aria-invalid:border-loss",
  {
    variants: {
      variant: {
        // Ink, never the accent: the accent marks the current thing, and a
        // primary action is not that.
        default: 'bg-ink text-on-ink hover:bg-ink/88 active:bg-ink/76',
        destructive: 'bg-loss text-on-fill hover:bg-loss/88 active:bg-loss/76',
        outline:
          'border-edge bg-transparent text-foreground hover:bg-raised active:bg-pressed data-[state=open]:bg-pressed',
        secondary:
          'border-line bg-raised text-foreground hover:bg-pressed active:border-line-strong active:bg-pressed data-[state=open]:bg-pressed',
        ghost:
          'bg-transparent text-text-2 hover:bg-raised hover:text-foreground active:bg-pressed active:text-foreground data-[state=open]:bg-pressed data-[state=open]:text-foreground',
        // Underlined at rest because touch screens have no hover to reveal it.
        link: 'bg-transparent text-foreground underline decoration-current/45 underline-offset-4 hover:decoration-current active:text-text-2 active:decoration-current',
        'danger-outline':
          'border-loss bg-transparent text-loss hover:bg-loss-soft/56 active:bg-loss-soft',
        // Sides, not outcomes: buy is blue and sell is orange, never green or red.
        buy: 'bg-buy text-on-fill hover:bg-buy/88 active:bg-buy/76',
        sell: 'bg-sell text-on-fill hover:bg-sell/88 active:bg-sell/76',
      },
      size: {
        xs: 'h-6 rounded-sm px-[7px] text-xs',
        sm: 'h-7 px-[9px] text-xs',
        default: 'h-8 px-[11px] text-sm',
        lg: 'h-9 px-[15px] text-sm',
        // Below 768px every tap target reaches 44.
        touch: 'h-11 px-[15px] text-sm',
        'icon-xs': 'size-6 text-xs',
        'icon-sm': 'size-7 text-xs',
        icon: 'size-8 text-sm',
        'icon-lg': 'size-9 text-sm',
        'icon-touch': "size-11 text-sm [&_svg:not([class*='size-'])]:size-5",
      },
    },
    compoundVariants: [
      // A link sits in running text, so it keeps only enough padding for the
      // focus outline to clear the letters.
      { variant: 'link', size: ['xs', 'sm', 'default', 'lg', 'touch'], class: 'px-1' },
    ],
    defaultVariants: {
      variant: 'default',
      size: 'default',
    },
  }
)

function Button({
  className,
  variant = 'default',
  size = 'default',
  asChild = false,
  ...props
}: React.ComponentProps<'button'> &
  VariantProps<typeof buttonVariants> & {
    asChild?: boolean
  }) {
  const Comp = asChild ? Slot : 'button'

  return (
    <Comp
      data-slot="button"
      data-variant={variant}
      data-size={size}
      className={cn(buttonVariants({ variant, size, className }))}
      {...props}
    />
  )
}

export { Button, buttonVariants }
