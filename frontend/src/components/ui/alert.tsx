import { cva, type VariantProps } from 'class-variance-authority'
import type * as React from 'react'

import { cn } from '@/lib/utils'

/*
 * The icon sits 2px down from the padding so its 16px box centres on the first 20px line;
 * text after it is inset by the icon plus an 8px gap.
 */
const alertVariants = cva(
  'text-foreground relative w-full rounded-md border p-3 text-sm leading-5 [&>svg]:absolute [&>svg]:top-3.5 [&>svg]:left-3 [&>svg]:size-4 [&>svg~*]:pl-6',
  {
    variants: {
      variant: {
        default: 'bg-raised border-line [&>svg]:text-text-2',
        // destructive is the loss colour under its shadcn name, which pages and tests read.
        destructive: 'bg-loss-soft border-destructive/40 [&>svg]:text-destructive',
        warning: 'bg-warning-soft border-warning/40 [&>svg]:text-warning',
        // No info-soft token exists, so the ground is info at 16%.
        info: 'bg-info/16 border-info/40 [&>svg]:text-info',
        profit: 'bg-profit-soft border-profit/40 [&>svg]:text-profit',
      },
    },
    defaultVariants: {
      variant: 'default',
    },
  }
)

function Alert({
  className,
  variant,
  ...props
}: React.ComponentProps<'div'> & VariantProps<typeof alertVariants>) {
  return (
    <div
      data-slot="alert"
      role="alert"
      className={cn(alertVariants({ variant }), className)}
      {...props}
    />
  )
}

// The Alert variant each tone draws in; destructive is Alert's name for the loss colour.
const NOTICE_VARIANT = {
  loss: 'destructive',
  warning: 'warning',
  info: 'info',
  neutral: 'default',
} as const

type NoticeProps = React.ComponentProps<'div'> & {
  tone: keyof typeof NOTICE_VARIANT
  /** compact sets 12px text with 6px above and below, for a notice over a chart. */
  size?: 'default' | 'compact'
}

/**
 * A boxed message in the look of the Alert, with no live region: a screen
 * reader reads it where it sits and is not interrupted when it appears, or
 * each time the panel holding it opens.
 */
function Notice({ tone, size = 'default', className, ...props }: NoticeProps) {
  return (
    <div
      className={cn(
        alertVariants({ variant: NOTICE_VARIANT[tone] }),
        size === 'compact' && 'py-1.5 text-xs leading-4',
        className
      )}
      {...props}
    />
  )
}

function AlertTitle({ className, ...props }: React.ComponentProps<'h5'>) {
  return (
    <h5
      data-slot="alert-title"
      className={cn('text-foreground mb-0.5 leading-5 font-medium', className)}
      {...props}
    />
  )
}

function AlertDescription({ className, ...props }: React.ComponentProps<'div'>) {
  return (
    <div
      data-slot="alert-description"
      className={cn('text-sm leading-5 [&_p]:leading-5', className)}
      {...props}
    />
  )
}

export { Alert, AlertTitle, AlertDescription, alertVariants, Notice }
