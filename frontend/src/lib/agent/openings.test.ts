import { describe, expect, it } from 'vitest'
import { openingLine, openingParts } from './openings'

describe('openings', () => {
  it('shows an opening without the marker the model reads', () => {
    expect(openingLine('routine', '[Routine] Open check, the run for 09:20 IST.')).toBe(
      'Open check, the run for 09:20 IST.'
    )
  })

  it("keeps a webhook's body out of the line, without its block's tags", () => {
    const content = [
      '[Routine] Alert desk, called by its webhook at 10:00 IST on Mon 7 Dec. Task: Read it',
      '',
      '<outside_event source="webhook" trust="outside" routine="Alert desk">',
      '{\n  "symbol": "NIFTY"\n}',
      '</outside_event>',
    ].join('\n')

    expect(openingParts('routine', content)).toEqual({
      line: 'Alert desk, called by its webhook at 10:00 IST on Mon 7 Dec. Task: Read it',
      detail: '{\n  "symbol": "NIFTY"\n}',
    })
  })

  it('has no detail when the opening is one paragraph', () => {
    expect(openingParts('check_back', '[Check back] Look at SBIN.')).toEqual({
      line: 'Look at SBIN.',
      detail: '',
    })
  })
})
