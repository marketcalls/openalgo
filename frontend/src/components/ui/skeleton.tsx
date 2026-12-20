import { cn } from '@/lib/utils'

// Raised is one step above the surface a loading panel sits on. On a raised or
// overlay ground the caller steps the block up to bg-pressed, or it vanishes.
function Skeleton({ className, ...props }: React.ComponentProps<'div'>) {
  return (
    <div
      data-slot="skeleton"
      className={cn('animate-pulse rounded-sm bg-raised motion-reduce:animate-none', className)}
      {...props}
    />
  )
}

export { Skeleton }
