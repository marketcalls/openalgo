import type { KeyboardEvent, MouseEvent } from 'react'

interface HomeworkSidebarSplitterProps {
  width: number
  maxWidth: number
  onMouseDown: (event: MouseEvent<HTMLDivElement>) => void
  onResize: (width: number) => void
  onReset: () => void
}

export function HomeworkSidebarSplitter({
  width,
  maxWidth,
  onMouseDown,
  onResize,
  onReset,
}: HomeworkSidebarSplitterProps) {
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Home') {
      event.preventDefault()
      onReset()
      return
    }

    const change = event.key === 'ArrowLeft' ? 16 : event.key === 'ArrowRight' ? -16 : 0
    if (change === 0) return

    event.preventDefault()
    onResize(Math.max(270, Math.min(maxWidth, width + change)))
  }

  return (
    // biome-ignore lint/a11y/useSemanticElements: separator is the accessible window-splitter pattern.
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label="Resize trades sidebar"
      aria-valuemin={270}
      aria-valuemax={maxWidth}
      aria-valuenow={width}
      aria-keyshortcuts="ArrowLeft ArrowRight Home"
      tabIndex={0}
      onMouseDown={onMouseDown}
      onDoubleClick={onReset}
      onKeyDown={onKeyDown}
      title="Drag to resize panel; double-click or press Home to reset"
      className="w-[5px] shrink-0 cursor-col-resize border-l border-[#262626] bg-[#0a0a0a] transition-colors hover:bg-blue-500 focus-visible:bg-blue-500 focus-visible:outline-none"
    />
  )
}
