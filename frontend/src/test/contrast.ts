/**
 * WCAG contrast for the colours OpenUI's themes and OpenAlgo's stylesheet are
 * written in: `oklch(L C H / A)`, `#rrggbb` and `rgb(r g b)`.
 */

type Rgb = [number, number, number]

interface Colour {
  rgb: Rgb
  alpha: number
}

const encode = (linear: number) =>
  linear <= 0.0031308 ? 12.92 * linear : 1.055 * linear ** (1 / 2.4) - 0.055
const decode = (channel: number) =>
  channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4
const clamp = (value: number) => Math.min(1, Math.max(0, value))

function oklch(l: number, c: number, h: number): Rgb {
  const angle = (h * Math.PI) / 180
  const a = c * Math.cos(angle)
  const b = c * Math.sin(angle)
  const l1 = (l + 0.3963377774 * a + 0.2158037573 * b) ** 3
  const m1 = (l - 0.1055613458 * a - 0.0638541728 * b) ** 3
  const s1 = (l - 0.0894841775 * a - 1.291485548 * b) ** 3
  return [
    encode(clamp(4.0767416621 * l1 - 3.3077115913 * m1 + 0.2309699292 * s1)),
    encode(clamp(-1.2684380046 * l1 + 2.6097574011 * m1 - 0.3413193965 * s1)),
    encode(clamp(-0.0041960863 * l1 - 0.7034186147 * m1 + 1.707614701 * s1)),
  ]
}

/** A colour from its CSS text, with its alpha. */
export function parseColour(text: string): Colour {
  const value = text.trim()
  const lch = value.match(/^oklch\(\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)\s*(?:\/\s*([\d.]+))?\s*\)$/)
  if (lch) {
    const [l, c, h] = [Number(lch[1]), Number(lch[2]), Number(lch[3])]
    return { rgb: oklch(l, c, h), alpha: lch[4] === undefined ? 1 : Number(lch[4]) }
  }
  const hex = value.match(/^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i)
  if (hex) {
    return { rgb: [1, 2, 3].map((i) => Number.parseInt(hex[i], 16) / 255) as Rgb, alpha: 1 }
  }
  const rgb = value.match(
    /^rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)\s*(?:[,/]\s*([\d.]+))?\s*\)$/
  )
  if (rgb) {
    return {
      rgb: [1, 2, 3].map((i) => Number(rgb[i]) / 255) as Rgb,
      alpha: rgb[4] === undefined ? 1 : Number(rgb[4]),
    }
  }
  throw new Error(`Not a colour this helper reads: ${text}`)
}

function luminance([r, g, b]: Rgb): number {
  return 0.2126 * decode(r) + 0.7152 * decode(g) + 0.0722 * decode(b)
}

/**
 * The WCAG contrast ratio of `text` drawn on `background`, with a translucent
 * text colour blended over the background the way a browser composites it.
 */
export function contrast(text: string, background: string): number {
  const ground = parseColour(background)
  const ink = parseColour(text)
  const blended = ink.rgb.map(
    (channel, index) => channel * ink.alpha + ground.rgb[index] * (1 - ink.alpha)
  ) as Rgb
  const [high, low] = [luminance(blended), luminance(ground.rgb)].sort((a, b) => b - a)
  return (high + 0.05) / (low + 0.05)
}
