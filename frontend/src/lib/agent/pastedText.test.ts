import { describe, expect, it } from 'vitest'
import { pastedText } from './pastedText'

describe('pastedText', () => {
  it.each([
    [
      'a paragraph copied from a page',
      'Show me the NIFTY chain\r\n\r\n',
      'Show me the NIFTY chain',
    ],
    ['blank lines before and after', '\n\n  \nBuy 1 lot\n \n', 'Buy 1 lot'],
    ['plain words', 'plain words', 'plain words'],
    ['only line breaks', '\r\n\r\n', ''],
  ])('drops the blank lines around %s', (_name, raw, expected) => {
    expect(pastedText(raw)).toBe(expected)
  })

  it('keeps the lines inside, blank or indented, and the indent of the first', () => {
    expect(pastedText('  def run():\r\n\r\n      return 1\r\n')).toBe(
      '  def run():\n\n      return 1'
    )
  })
})
