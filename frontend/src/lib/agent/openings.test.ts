import { describe, expect, it } from 'vitest'
import { CODE_OUTPUT, openingLine, openingParts } from './openings'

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
      source: 'webhook',
    })
  })

  it("names a code run's printed output by its source", () => {
    const content = [
      '[Routine] Desk, the run for 09:20 IST on Mon 7 Dec. Its code ran.',
      '',
      '<outside_event source="code" trust="outside" routine="Desk">',
      'NIFTY closed above 24000',
      '</outside_event>',
    ].join('\n')

    expect(openingParts('routine', content)).toEqual({
      line: 'Desk, the run for 09:20 IST on Mon 7 Dec. Its code ran.',
      detail: 'NIFTY closed above 24000',
      source: CODE_OUTPUT,
    })
  })

  it('has no detail when the opening is one paragraph', () => {
    expect(openingParts('check_back', '[Check back] Look at SBIN.')).toEqual({
      line: 'Look at SBIN.',
      detail: '',
      source: '',
    })
  })
})
