import { axe, toHaveNoViolations } from 'jest-axe'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { render, screen, userEvent } from '@/test/test-utils'
import { Segmented, type SegmentedOption } from './segmented'

expect.extend(toHaveNoViolations)

const PRODUCTS: SegmentedOption[] = [
  { value: 'MIS', label: 'MIS' },
  { value: 'CNC', label: 'CNC' },
  { value: 'NRML', label: 'NRML' },
]

function Product({
  options = PRODUCTS,
  initial = 'MIS',
  onValueChange,
}: {
  options?: SegmentedOption[]
  initial?: string
  onValueChange?: (value: string) => void
}) {
  const [value, setValue] = useState(initial)
  return (
    <Segmented
      aria-label="Product"
      mono
      options={options}
      value={value}
      onValueChange={(next) => {
        setValue(next)
        onValueChange?.(next)
      }}
    />
  )
}

describe('Segmented', () => {
  it('is a named radio group with one radio per option and only the chosen one checked', () => {
    render(<Product initial="CNC" />)

    const group = screen.getByRole('radiogroup', { name: 'Product' })
    expect(group).toHaveAttribute('data-slot', 'segmented')
    const radios = screen.getAllByRole('radio')
    expect(radios.map((radio) => radio.textContent)).toEqual(['MIS', 'CNC', 'NRML'])
    expect(radios.map((radio) => radio.getAttribute('aria-checked'))).toEqual([
      'false',
      'true',
      'false',
    ])
  })

  it('keeps one tab stop, on the chosen option', () => {
    render(<Product initial="NRML" />)

    expect(screen.getAllByRole('radio').map((radio) => radio.tabIndex)).toEqual([-1, -1, 0])
  })

  it('chooses an option on click', async () => {
    const user = userEvent.setup()
    const onValueChange = vi.fn()
    render(<Product onValueChange={onValueChange} />)

    await user.click(screen.getByRole('radio', { name: 'NRML' }))

    expect(onValueChange).toHaveBeenCalledTimes(1)
    expect(onValueChange).toHaveBeenCalledWith('NRML')
    expect(screen.getByRole('radio', { name: 'NRML' })).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByRole('radio', { name: 'MIS' })).toHaveAttribute('aria-checked', 'false')
  })

  it('does not report a change when the chosen option is clicked again', async () => {
    const user = userEvent.setup()
    const onValueChange = vi.fn()
    render(<Product onValueChange={onValueChange} />)

    await user.click(screen.getByRole('radio', { name: 'MIS' }))

    expect(onValueChange).not.toHaveBeenCalled()
  })

  it('moves focus and the choice with the arrow keys, wrapping at the ends', async () => {
    const user = userEvent.setup()
    render(<Product />)

    await user.tab()
    expect(screen.getByRole('radio', { name: 'MIS' })).toHaveFocus()

    await user.keyboard('{ArrowRight}')
    const cnc = screen.getByRole('radio', { name: 'CNC' })
    expect(cnc).toHaveFocus()
    expect(cnc).toHaveAttribute('aria-checked', 'true')

    await user.keyboard('{ArrowDown}{ArrowDown}')
    const mis = screen.getByRole('radio', { name: 'MIS' })
    expect(mis).toHaveFocus()
    expect(mis).toHaveAttribute('aria-checked', 'true')

    await user.keyboard('{ArrowLeft}')
    expect(screen.getByRole('radio', { name: 'NRML' })).toHaveAttribute('aria-checked', 'true')

    await user.keyboard('{ArrowUp}')
    expect(screen.getByRole('radio', { name: 'CNC' })).toHaveAttribute('aria-checked', 'true')
  })

  it('jumps to the first and last options with Home and End', async () => {
    const user = userEvent.setup()
    render(<Product initial="CNC" />)

    await user.tab()
    await user.keyboard('{End}')
    expect(screen.getByRole('radio', { name: 'NRML' })).toHaveFocus()
    expect(screen.getByRole('radio', { name: 'NRML' })).toHaveAttribute('aria-checked', 'true')

    await user.keyboard('{Home}')
    expect(screen.getByRole('radio', { name: 'MIS' })).toHaveFocus()
    expect(screen.getByRole('radio', { name: 'MIS' })).toHaveAttribute('aria-checked', 'true')
  })

  it('skips a disabled option with the arrow keys and ignores a click on it', async () => {
    const user = userEvent.setup()
    const onValueChange = vi.fn()
    const options = [PRODUCTS[0], { ...PRODUCTS[1], disabled: true }, PRODUCTS[2]]
    render(<Product options={options} onValueChange={onValueChange} />)

    const cnc = screen.getByRole('radio', { name: 'CNC' })
    expect(cnc).toBeDisabled()
    await user.click(cnc)
    expect(onValueChange).not.toHaveBeenCalled()

    await user.tab()
    await user.keyboard('{ArrowRight}')
    expect(screen.getByRole('radio', { name: 'NRML' })).toHaveFocus()
    expect(onValueChange).toHaveBeenLastCalledWith('NRML')
    expect(cnc).toHaveAttribute('aria-checked', 'false')
  })

  it('gives the tab stop to the first enabled option when the chosen one is disabled', () => {
    const options = [{ ...PRODUCTS[0], disabled: true }, PRODUCTS[1], PRODUCTS[2]]
    render(<Product options={options} initial="MIS" />)

    expect(screen.getAllByRole('radio').map((radio) => radio.tabIndex)).toEqual([-1, 0, -1])
  })

  it('has no axe violations', async () => {
    const { container } = render(<Product />)

    expect(await axe(container)).toHaveNoViolations()
  })
})
