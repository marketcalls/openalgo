import { fireEvent, render, screen } from '@/test/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { HomeworkSidebarSplitter } from './HomeworkSidebarSplitter'

describe('HomeworkSidebarSplitter', () => {
  it('resizes with arrow keys, clamps the width, and resets with Home', () => {
    const onResize = vi.fn()
    const onReset = vi.fn()
    render(
      <HomeworkSidebarSplitter
        width={390}
        maxWidth={420}
        onMouseDown={vi.fn()}
        onResize={onResize}
        onReset={onReset}
      />
    )

    const splitter = screen.getByRole('separator', { name: 'Resize trades sidebar' })
    expect(splitter).toHaveAttribute('aria-valuenow', '390')

    fireEvent.keyDown(splitter, { key: 'ArrowLeft' })
    expect(onResize).toHaveBeenLastCalledWith(406)
    fireEvent.keyDown(splitter, { key: 'ArrowRight' })
    expect(onResize).toHaveBeenLastCalledWith(374)

    fireEvent.keyDown(splitter, { key: 'Home' })
    expect(onReset).toHaveBeenCalledOnce()
  })

  it('keeps the width within its available range', () => {
    const onResize = vi.fn()
    render(
      <HomeworkSidebarSplitter
        width={410}
        maxWidth={420}
        onMouseDown={vi.fn()}
        onResize={onResize}
        onReset={vi.fn()}
      />
    )

    fireEvent.keyDown(screen.getByRole('separator'), { key: 'ArrowLeft' })
    expect(onResize).toHaveBeenCalledWith(420)
  })
})
