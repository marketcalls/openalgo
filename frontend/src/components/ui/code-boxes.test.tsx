import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it } from 'vitest'
import { userCodeCharacters } from '@/lib/deviceReturn'
import { CodeBoxes } from './code-boxes'

function Field({ length, groupSize }: { length: number; groupSize?: number }) {
  const [value, setValue] = useState('')
  return (
    <>
      <label id="code-label" htmlFor="code">
        Code
      </label>
      <CodeBoxes
        id="code"
        labelledBy="code-label"
        length={length}
        groupSize={groupSize}
        value={value}
        onChange={setValue}
        keep={userCodeCharacters}
      />
    </>
  )
}

function boxes(container: HTMLElement): string[] {
  return [...container.querySelectorAll('[data-slot="code-box"]')].map(
    (box) => box.textContent ?? ''
  )
}

function highlighted(container: HTMLElement): number {
  return [...container.querySelectorAll('[data-slot="code-box"]')].findIndex(
    (box) => box.getAttribute('data-active') === 'true'
  )
}

describe('CodeBoxes', () => {
  it('shows one character a box, and a pasted code with its dash fills them all', () => {
    const { container } = render(<Field length={8} groupSize={4} />)
    const field = screen.getByLabelText('Code')

    fireEvent.change(field, { target: { value: 'bd' } })
    expect(boxes(container)).toEqual(['B', 'D', '', '', '', '', '', ''])

    fireEvent.change(field, { target: { value: 'bdkf-qrtw' } })
    expect(field).toHaveValue('BDKFQRTW')
    expect(boxes(container)).toEqual(['B', 'D', 'K', 'F', 'Q', 'R', 'T', 'W'])
  })

  it('never needs the dash: the fifth letter starts the second group, and a typed dash is dropped', async () => {
    const user = userEvent.setup()
    const { container } = render(<Field length={8} groupSize={4} />)
    const field = screen.getByLabelText('Code')

    await user.type(field, 'bdkfq')
    expect(boxes(container)).toEqual(['B', 'D', 'K', 'F', 'Q', '', '', ''])

    await user.clear(field)
    await user.type(field, 'bdkf-qrtw')
    expect(field).toHaveValue('BDKFQRTW')
  })

  it.each([
    'BDKF-QRTW',
    'bdkfqrtw',
    'BDKF QRTW',
  ])('a whole code pasted as %s replaces what the boxes held', async (pasted) => {
    const user = userEvent.setup()
    const { container } = render(<Field length={8} groupSize={4} />)
    const field = screen.getByLabelText('Code')
    await user.type(field, 'bcdfghjm')

    await user.click(field)
    await user.paste(pasted)

    expect(field).toHaveValue('BDKFQRTW')
    expect(boxes(container)).toEqual(['B', 'D', 'K', 'F', 'Q', 'R', 'T', 'W'])
  })

  it('a pasted part of a code goes in where the caret is', async () => {
    const user = userEvent.setup()
    render(<Field length={8} groupSize={4} />)
    const field = screen.getByLabelText('Code')
    await user.type(field, 'bdkf')

    await user.paste('-qrtw')

    expect(field).toHaveValue('BDKFQRTW')
  })

  it('keeps the caret after the last character, so a key always fills the highlighted box', async () => {
    const user = userEvent.setup()
    const { container } = render(<Field length={8} groupSize={4} />)
    const field = screen.getByLabelText('Code')
    await user.type(field, 'bdk')

    await user.keyboard('{ArrowLeft}{ArrowLeft}f')

    expect(field).toHaveValue('BDKF')
    expect(highlighted(container)).toBe(4)
  })

  it('takes Backspace from the last character wherever the boxes are clicked', async () => {
    const user = userEvent.setup()
    const { container } = render(<Field length={8} groupSize={4} />)
    const field = screen.getByLabelText('Code')
    await user.type(field, 'bdkf')

    await user.pointer({ target: field, offset: 1, keys: '[MouseLeft]' })
    await user.keyboard('{Backspace}')

    expect(field).toHaveValue('BDK')
    expect(highlighted(container)).toBe(3)
  })

  it('types a whole selected code over from the first box', async () => {
    const user = userEvent.setup()
    const { container } = render(<Field length={8} groupSize={4} />)
    const field = screen.getByLabelText('Code')
    await user.type(field, 'bdkfqrtw')

    await user.tripleClick(field)
    expect(highlighted(container)).toBe(0)
    await user.keyboard('c')

    expect(field).toHaveValue('C')
    expect(highlighted(container)).toBe(1)
  })

  it('highlights no box when the code is not being typed', async () => {
    const user = userEvent.setup()
    const { container } = render(<Field length={8} groupSize={4} />)
    await user.type(screen.getByLabelText('Code'), 'bd')

    await user.tab()

    expect(highlighted(container)).toBe(-1)
  })

  it('keeps only what the code may hold, and no more than its boxes', () => {
    render(<Field length={8} />)
    const field = screen.getByLabelText('Code')

    fireEvent.change(field, { target: { value: 'a0 bdkf qrtw xz' } })

    expect(field).toHaveValue('BDKFQRTW')
  })

  it('puts a dash between groups, and none without groups', () => {
    const grouped = render(<Field length={8} groupSize={4} />)
    expect(grouped.container.textContent).toBe('Code-')
    grouped.unmount()

    const plain = render(<Field length={6} />)
    expect(plain.container.textContent).toBe('Code')
  })
})
