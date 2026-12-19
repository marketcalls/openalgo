import type { LucideIcon } from 'lucide-react'
import { ChromeIcon, lineStroke24 } from '@/lib/trading/glyphs'

/**
 * A glyph for the phone frame's tabs and rows, drawn as the right rail draws
 * its own: a string names the engine's chrome glyph, and an app icon stands
 * in only where the engine has none, at the engine's line weight.
 */
export function PhoneGlyph({ icon, size }: { icon: string | LucideIcon; size: number }) {
  if (typeof icon === 'string') return <ChromeIcon id={icon} size={size} className="shrink-0" />
  const Icon = icon
  return (
    <Icon
      width={size}
      height={size}
      strokeWidth={lineStroke24(size)}
      aria-hidden="true"
      className="shrink-0"
    />
  )
}
