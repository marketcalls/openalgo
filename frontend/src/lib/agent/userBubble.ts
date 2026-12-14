import { contrastRatio, INK_ON_LIGHT, mascotFill, mix } from './mascot/palette'

/** WCAG AA for body text. */
export const MIN_TEXT_CONTRAST = 4.5

const STEP = 0.04
/** How much deeper the gradient's far end is than its near end. */
const DEPTH = 0.16

export interface BubbleTone {
  /** The gradient's top right colour. */
  from: string
  /** Its bottom left colour, a little deeper. */
  to: string
  /** White or dark text, whichever the bot's colour carries better. */
  ink: string
}

/**
 * The trader's message bubble in the bot's colour `value`: a gradient that
 * starts at the colour, or the nearest shade of it the text reads on, and
 * deepens away from the text colour, so every point of it keeps at least
 * {@link MIN_TEXT_CONTRAST} against the text.
 */
export function userBubbleTone(value: string | null | undefined): BubbleTone {
  const fill = mascotFill(value)
  const white = contrastRatio(fill, '#ffffff') >= contrastRatio(fill, INK_ON_LIGHT)
  const ink = white ? '#ffffff' : INK_ON_LIGHT
  const away = white ? '#000000' : '#ffffff'
  let amount = 0
  while (amount < 1 && contrastRatio(mix(fill, away, amount), ink) < MIN_TEXT_CONTRAST) {
    amount = Math.min(1, amount + STEP)
  }
  return {
    from: mix(fill, away, amount),
    to: mix(fill, away, Math.min(1, amount + DEPTH)),
    ink,
  }
}

/** The bubble's inline style. */
export function userBubbleStyle(value: string | null | undefined): {
  backgroundImage: string
  color: string
} {
  const tone = userBubbleTone(value)
  return {
    backgroundImage: `linear-gradient(to bottom left, ${tone.from}, ${tone.to})`,
    color: tone.ink,
  }
}
