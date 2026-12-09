/**
 * Images, videos and audio clips a connector made, shown in the chat.
 *
 * Every item is loaded from this OpenAlgo server (`/agent/api/media/...`),
 * which kept it when the connector answered; `readMedia` in
 * `lib/agent/media.ts` admits nothing else. An image opens full size in a
 * dialog, a video or clip plays in place, and each one downloads.
 */

import { Download, ImageOff } from 'lucide-react'
import { memo, type ReactNode, useState } from 'react'
import type { AgentMedia } from '@/api/agent'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog'
import { Skeleton } from '@/components/ui/skeleton'
import { downloadUrl, formatLimit, mediaNoun } from '@/lib/agent/media'
import { cn } from '@/lib/utils'

interface ItemProps {
  item: AgentMedia
  /** Smaller previews, for a tool step's details. */
  compact: boolean
}

function Unavailable({ children }: { children: ReactNode }) {
  return (
    <p className="flex max-w-md items-start gap-2 rounded-lg border border-dashed border-border bg-muted/40 px-3 py-2 text-xs text-muted-foreground">
      <ImageOff className="mt-px size-4 shrink-0" aria-hidden />
      <span>{children}</span>
    </p>
  )
}

function Caption({ item }: { item: AgentMedia }) {
  return (
    <figcaption className="flex max-w-full items-center gap-1 text-xs text-muted-foreground">
      <span className="min-w-0 truncate" title={item.alt}>
        {item.alt}
      </span>
      <Button asChild variant="ghost" size="sm" className="h-8 shrink-0 px-2 text-xs">
        <a href={downloadUrl(item)} download aria-label={`Download this ${mediaNoun(item.kind)}`}>
          <Download aria-hidden />
          Download
        </a>
      </Button>
    </figcaption>
  )
}

function Failed({ item }: { item: AgentMedia }) {
  return (
    <Unavailable>
      Could not load this {mediaNoun(item.kind)}. Reload the page to try again.
    </Unavailable>
  )
}

function ImageItem({ item, compact }: ItemProps) {
  const [state, setState] = useState<'loading' | 'shown' | 'failed'>('loading')
  if (state === 'failed') return <Failed item={item} />
  return (
    <figure className="m-0 flex max-w-full flex-col items-start gap-1">
      <Dialog>
        <DialogTrigger asChild>
          <Button
            variant="ghost"
            aria-label={`Open the full image: ${item.alt}`}
            className="relative h-auto max-w-full overflow-hidden rounded-lg border border-border p-0 hover:bg-transparent"
          >
            {state === 'loading' && <Skeleton className="absolute inset-0" aria-hidden />}
            <img
              src={item.url}
              alt={item.alt}
              loading="lazy"
              decoding="async"
              onLoad={() => setState('shown')}
              onError={() => setState('failed')}
              className={cn(
                'block h-auto max-w-full object-contain',
                compact ? 'max-h-40' : 'max-h-80',
                state === 'loading' && 'min-h-24 min-w-24 opacity-0'
              )}
            />
          </Button>
        </DialogTrigger>
        <DialogContent className="max-h-[95vh] sm:max-w-[min(96vw,1200px)]">
          <DialogHeader>
            <DialogTitle>Image</DialogTitle>
            <DialogDescription className="break-words">{item.alt}</DialogDescription>
          </DialogHeader>
          <img
            src={item.url}
            alt={item.alt}
            className="mx-auto block max-h-[75vh] w-auto max-w-full object-contain"
          />
          <DialogFooter>
            <Button asChild variant="outline">
              <a href={downloadUrl(item)} download>
                <Download aria-hidden />
                Download
              </a>
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <Caption item={item} />
    </figure>
  )
}

interface PlayerProps extends ItemProps {
  onFailed: () => void
}

function VideoPlayer({ item, compact, onFailed }: PlayerProps) {
  return (
    // biome-ignore lint/a11y/useMediaCaption: a connector sends a video with no caption file; its description labels it
    <video
      controls
      preload="metadata"
      src={item.url}
      aria-label={item.alt}
      onError={onFailed}
      className={cn(
        'block w-full rounded-lg border border-border bg-black',
        compact ? 'max-h-48' : 'max-h-96'
      )}
    />
  )
}

function AudioPlayer({ item, onFailed }: PlayerProps) {
  return (
    // biome-ignore lint/a11y/useMediaCaption: a connector sends audio with no caption file; its description labels it
    <audio
      controls
      preload="metadata"
      src={item.url}
      aria-label={item.alt}
      onError={onFailed}
      className="w-full max-w-md"
    />
  )
}

function PlayerItem({ item, compact }: ItemProps) {
  const [failed, setFailed] = useState(false)
  if (failed) return <Failed item={item} />
  const Player = item.kind === 'video' ? VideoPlayer : AudioPlayer
  return (
    <figure
      className={cn(
        'm-0 flex max-w-full flex-col items-start gap-1',
        item.kind === 'video' && 'w-full max-w-xl'
      )}
    >
      <Player item={item} compact={compact} onFailed={() => setFailed(true)} />
      <Caption item={item} />
    </figure>
  )
}

const MediaItem = memo(function MediaItem({ item, compact }: ItemProps) {
  if (item.state === 'too_large') {
    return (
      <Unavailable>
        This {mediaNoun(item.kind)} is over {formatLimit(item.limit_bytes)}, so it was not saved
        here. Ask your bot for its link.
      </Unavailable>
    )
  }
  if (item.kind === 'image') return <ImageItem item={item} compact={compact} />
  return <PlayerItem item={item} compact={compact} />
})

export interface MediaItemsProps {
  items: readonly AgentMedia[]
  /** Smaller previews, for a tool step's details. */
  compact?: boolean
  className?: string
}

/**
 * A turn's or a call's media, in the order the connector gave it.
 *
 * @param items - Read through `readMedia` already.
 */
export function MediaItems({ items, compact = false, className }: MediaItemsProps) {
  if (items.length === 0) return null
  return (
    <div className={cn('flex flex-wrap items-start gap-3', className)} data-testid="agent-media">
      {items.map((item) => (
        <MediaItem key={item.id} item={item} compact={compact} />
      ))}
    </div>
  )
}
