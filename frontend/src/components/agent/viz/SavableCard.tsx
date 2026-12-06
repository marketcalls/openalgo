/**
 * A card in the conversation that can be saved as a PNG or a PDF.
 *
 * The control sits in the card's top-right corner and shows on hover or
 * keyboard focus, over a solid background, so it never hides the card for long
 * and is never drawn into the saved file. A card still being written has no
 * control yet.
 */
import { Download, Loader2 } from 'lucide-react'
import { type ReactNode, useCallback, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import {
  CAPTURE_IGNORE,
  CAPTURE_SCALE,
  CardSnapshotContext,
  CardSnapshots,
  canvasToPdf,
  canvasToPng,
  captureCard,
  cardFileName,
  downloadBlob,
} from '@/lib/agent/cardImage'
import { cn } from '@/lib/utils'
import { showToast } from '@/utils/toast'

type Format = 'png' | 'pdf'

export interface SavableCardProps {
  /** The card's title, or its kind, for the file name. */
  name: string
  /** True while the card is still being written. */
  writing?: boolean
  children: ReactNode
}

export function SavableCard({ name, writing, children }: SavableCardProps) {
  const cardRef = useRef<HTMLDivElement | null>(null)
  const [snapshots] = useState(() => new CardSnapshots())
  const [saving, setSaving] = useState<Format | null>(null)

  const save = useCallback(
    async (format: Format) => {
      const card = cardRef.current
      if (!card) return
      setSaving(format)
      try {
        const canvas = await captureCard(card, snapshots)
        const blob =
          format === 'png' ? await canvasToPng(canvas) : canvasToPdf(canvas, CAPTURE_SCALE)
        downloadBlob(blob, `${cardFileName(name, new Date())}.${format}`)
      } catch {
        showToast.error('This card could not be saved.')
      } finally {
        setSaving(null)
      }
    },
    [name, snapshots]
  )

  return (
    <CardSnapshotContext.Provider value={snapshots}>
      <div ref={cardRef} className="group/card relative">
        {children}
        {!writing && (
          <div
            {...{ [CAPTURE_IGNORE]: '' }}
            className={cn(
              'absolute top-1 right-1 rounded-md border border-border bg-background/95 shadow-sm',
              'opacity-0 transition-opacity group-hover/card:opacity-100 focus-within:opacity-100',
              'has-[[data-state=open]]:opacity-100',
              saving && 'opacity-100'
            )}
          >
            <DropdownMenu>
              <DropdownMenuTrigger asChild disabled={saving !== null}>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-sm"
                  aria-label="Save this card"
                  title="Save as an image or PDF"
                  className="h-6 w-6 text-muted-foreground hover:text-foreground"
                >
                  {saving ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />
                  ) : (
                    <Download className="h-3.5 w-3.5" aria-hidden />
                  )}
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="min-w-[9rem]">
                <DropdownMenuItem className="text-xs" onSelect={() => void save('png')}>
                  Save as PNG
                </DropdownMenuItem>
                <DropdownMenuItem className="text-xs" onSelect={() => void save('pdf')}>
                  Save as PDF
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        )}
      </div>
    </CardSnapshotContext.Provider>
  )
}
