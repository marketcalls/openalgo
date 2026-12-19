// components/flow/EditorFrame.tsx
// The Flow editor's terminal frame: its brand mark and the bare frame its
// loading, error and invalid-id states sit in.

import type { ReactNode } from 'react'
import { DraftTape } from '@/components/layout/DraftTape'
import { cn } from '@/lib/utils'

/** Hairlines that turn dashed in Analyzer. */
export const RULE = '[--tw-border-style:var(--rule-style)]'

/** The logo and wordmark at the band's left end. */
export function EditorBrand({ className }: { className?: string }) {
  return (
    <div className={cn('flex shrink-0 items-center gap-2', className)}>
      <img src="/images/android-chrome-192x192.png" alt="OpenAlgo" className="size-5" />
      <span className="text-foreground text-sm leading-5 font-semibold">openalgo</span>
    </div>
  )
}

/**
 * The full-screen frame without the editor: the band keeps only its brand
 * end, as the editor's states have no workflow to act on yet.
 */
export function EditorStateShell({ children }: { children: ReactNode }) {
  return (
    <div className="bg-surface text-foreground flex h-screen flex-col">
      <DraftTape />
      <div
        className={cn('border-line bg-canvas flex h-10 shrink-0 items-center border-b px-3', RULE)}
      >
        <EditorBrand />
      </div>
      {children}
    </div>
  )
}
