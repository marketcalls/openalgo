import { fireEvent, render, screen } from '@testing-library/react'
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
