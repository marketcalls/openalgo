import { describe, expect, it } from 'vitest'
import { COLOR_NAMES, contrastRatio } from './mascot/palette'
import { MIN_TEXT_CONTRAST, userBubbleStyle, userBubbleTone } from './userBubble'

const CUSTOM = ['#ffff00', '#00ff00', '#7f7f7f', '#000000', '#ffffff', '#3a6ea5', '#c0c0c0']

describe("the trader's bubble in the bot's colour", () => {
  it.each([...COLOR_NAMES, ...CUSTOM])('reads at both ends of the gradient on %s', (color) => {
    const tone = userBubbleTone(color)

    expect(contrastRatio(tone.from, tone.ink)).toBeGreaterThanOrEqual(MIN_TEXT_CONTRAST)
    expect(contrastRatio(tone.to, tone.ink)).toBeGreaterThanOrEqual(MIN_TEXT_CONTRAST)
  })

  it('keeps a colour that already reads as it is, and deepens it away from the text', () => {
    const tone = userBubbleTone('#1e3a8a')

    expect(tone).toMatchObject({ from: '#1e3a8a', ink: '#ffffff' })
    expect(contrastRatio(tone.to, '#ffffff')).toBeGreaterThan(contrastRatio(tone.from, '#ffffff'))
  })

  it('draws a gradient towards the bottom left with the text colour', () => {
    expect(userBubbleStyle('steel')).toEqual({
      backgroundImage: expect.stringMatching(
        /^linear-gradient\(to bottom left, #[0-9a-f]{6}, #[0-9a-f]{6}\)$/
      ),
      color: '#111827',
    })
  })
})
