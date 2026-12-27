import { cn } from '@/lib/utils'

const WORDMARK =
  'text-base leading-6 font-semibold tracking-[-0.02em] font-stretch-[112.5%] text-foreground'

interface BrandMarkProps {
  /** Draw the wordmark beside the logo. The collapsed rail shows the logo alone. */
  wordmark?: boolean
  /** Classes the wordmark adds, such as the width it waits for. */
  wordmarkClassName?: string
  /**
   * Keep the wordmark in the link's accessible name. Otherwise the logo's alt
   * names the link and the wordmark is hidden from screen readers.
   */
  readWordmark?: boolean
}

/**
 * The logo and wordmark inside the link to the dashboard at the head of the
 * side rail, the phone menu and the top bar. The link stays with each caller,
 * because its spacing and when it shows differ between them.
 */
export function BrandMark({
  wordmark = true,
  wordmarkClassName,
  readWordmark = false,
}: BrandMarkProps) {
  return (
    <>
      <img src="/logo.png" alt="OpenAlgo" className="size-6" />
      {wordmark && (
        <span
          aria-hidden={readWordmark ? undefined : true}
          className={cn(WORDMARK, wordmarkClassName)}
        >
          OpenAlgo
        </span>
      )}
    </>
  )
}
