import { fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createAgentMessage } from '@/lib/agent/useAgentStream'
import { MIN_COLUMN_PX } from './AnswerTable'
import { Message } from './Message'

const ANSWER = [
  'Here are the movers, from [NSE](https://www.nseindia.com/market-data/top-gainers-losers):',
  '',
  '| Symbol | LTP | Change % | Volume | Sector |',
  '| --- | --- | --- | --- | --- |',
  '| RELIANCE | ₹ 3,071.20 | +1.20% | 45,12,300 | Energy |',
  '| TCS | 4,120.00 | -0.40% | 12,00,450 | IT |',
  '| INFY | 1,890.55 | 0.00% | N/A | IT |',
].join('\n')

function renderAnswer(text: string) {
  return render(<Message message={createAgentMessage('assistant', text)} />)
}

function readText(blob: Blob): Promise<string> {
  return new Promise((resolve) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result))
    reader.readAsText(blob)
  })
}

function atWidth(px: number) {
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(px)
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('AnswerTable', () => {
  it('right-aligns figure columns in tabular digits and keeps text columns left', () => {
    atWidth(760)
    renderAnswer(ANSWER)
    const ltp = screen.getByText('₹ 3,071.20')
    expect(ltp).toHaveClass('text-right', 'tabular-nums')
    expect(screen.getByText('45,12,300')).toHaveClass('text-right')
    expect(screen.getByText('RELIANCE')).toHaveClass('text-left')
    expect(screen.getByText('Energy')).toHaveClass('text-left')
    expect(screen.getByRole('columnheader', { name: 'LTP' })).toHaveClass('text-right')
    expect(screen.getByRole('columnheader', { name: 'Symbol' })).toHaveClass('text-left')
  })

  it('keeps every figure exactly as the answer wrote it', () => {
    atWidth(760)
    renderAnswer(ANSWER)
    for (const written of ['₹ 3,071.20', '4,120.00', '+1.20%', '-0.40%', '0.00%', 'N/A']) {
      expect(screen.getByText(written)).toBeInTheDocument()
    }
  })

  it('colours a change column by sign in the chart theme green and red', () => {
    atWidth(760)
    renderAnswer(ANSWER)
    expect(screen.getByText('+1.20%').className).toContain('text-[#00855d]')
    expect(screen.getByText('+1.20%').className).toContain('dark:text-[#14b887]')
    expect(screen.getByText('-0.40%').className).toContain('text-[#d42f34]')
    expect(screen.getByText('-0.40%').className).toContain('dark:text-[#f0525f]')
    expect(screen.getByText('0.00%')).toHaveClass('text-muted-foreground')
    expect(screen.getByText('4,120.00').className).not.toMatch(/#00855d|#d42f34/)
  })

  it('draws a table when every column gets its room', () => {
    atWidth(5 * MIN_COLUMN_PX)
    renderAnswer(ANSWER)
    expect(screen.getByRole('table')).not.toHaveAttribute('data-stacked')
  })

  it('stacks the rows into labelled blocks at 400 px rather than scrolling sideways', () => {
    atWidth(400)
    renderAnswer(ANSWER)
    const table = screen.getByRole('table')
    expect(table).toHaveAttribute('data-stacked', 'true')
    expect(table.parentElement).not.toHaveClass('overflow-x-auto')
    const tcs = screen.getByText('TCS').closest('tr') as HTMLElement
    expect(tcs).toHaveClass('block')
    const change = within(tcs).getByText('-0.40%').closest('td') as HTMLElement
    expect(change).toHaveAttribute('data-label', 'Change %')
    expect(change.className).toContain('text-[#d42f34]')
    expect(screen.getByText('TCS').closest('td')).not.toHaveAttribute('data-label')
  })

  it('keeps a narrow table of two columns as a table at 400 px', () => {
    atWidth(400)
    renderAnswer('| Metric | Value |\n| --- | --- |\n| PE | 24.5 |')
    expect(screen.getByRole('table')).not.toHaveAttribute('data-stacked')
  })

  it('lists the links in the answer as the table sources', () => {
    atWidth(760)
    renderAnswer(ANSWER)
    const source = screen.getByRole('link', { name: 'nseindia.com' })
    expect(source).toHaveAttribute(
      'href',
      'https://www.nseindia.com/market-data/top-gainers-losers'
    )
    expect(source.closest('p')).toHaveTextContent('Sources: nseindia.com')
  })

  it('gives each table in an answer its own sources', () => {
    atWidth(760)
    renderAnswer(
      [
        ANSWER,
        '',
        'Market cap, from [Screener](https://www.screener.in/company/RELIANCE/) and [Screener](https://www.screener.in/company/BHARTIARTL/):',
        '',
        '| Metric | RELIANCE | BHARTIARTL |',
        '| --- | --- | --- |',
        '| Market cap | ₹ 19,23,456 Cr | ₹ 9,12,000 Cr |',
      ].join('\n')
    )
    const lines = screen.getAllByText(/^Sources:/).map((line) => line.textContent)
    expect(lines).toEqual(['Sources: nseindia.com', 'Sources: screener.in'])
  })

  it('names no sources when the answer links nowhere', () => {
    atWidth(760)
    renderAnswer('| A | B | C |\n| --- | --- | --- |\n| x | 1 | 2 |')
    expect(screen.queryByText(/Sources:/)).toBeNull()
  })

  it('downloads the table as CSV, cells as written', async () => {
    atWidth(760)
    const blobs: Blob[] = []
    const create = vi.fn((blob: Blob) => {
      blobs.push(blob)
      return 'blob:table'
    })
    Object.assign(URL, { createObjectURL: create, revokeObjectURL: vi.fn() })
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined)
    renderAnswer(ANSWER)

    fireEvent.click(screen.getByRole('button', { name: 'Download the table as CSV' }))

    expect(click).toHaveBeenCalledTimes(1)
    expect(blobs[0].type).toBe('text/csv;charset=utf-8')
    const csv = (await readText(blobs[0])).replace(/^\ufeff/, '')
    expect(csv.split('\r\n')).toEqual([
      'Symbol,LTP,Change %,Volume,Sector',
      'RELIANCE,"₹ 3,071.20",+1.20%,"45,12,300",Energy',
      'TCS,"4,120.00",-0.40%,"12,00,450",IT',
      'INFY,"1,890.55",0.00%,N/A,IT',
    ])
    const url = URL as unknown as Record<string, unknown>
    delete url.createObjectURL
    delete url.revokeObjectURL
  })

  it('copies the table as tab-separated text', async () => {
    atWidth(760)
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    renderAnswer(ANSWER)

    fireEvent.click(screen.getByRole('button', { name: 'Copy the table' }))

    expect(writeText).toHaveBeenCalledWith(
      expect.stringContaining('RELIANCE\t₹ 3,071.20\t+1.20%\t45,12,300\tEnergy')
    )
  })

  it('never makes a live link of a script address inside a cell', () => {
    atWidth(760)
    renderAnswer('| A | B |\n| --- | --- |\n| [x](javascript:alert(1)) | 1 |')
    const link = screen.getByText('x').closest('a')
    expect(link?.getAttribute('href') ?? '').not.toMatch(/^javascript:/i)
  })
})
