/** A colour in sRGB, each channel 0 to 1, with alpha 0 to 1. */
export interface Rgba {
  r: number
  g: number
  b: number
  a: number
}

const clamp01 = (value: number): number => Math.min(1, Math.max(0, value))

function fromLinear(channel: number): number {
  const c = clamp01(channel)
  return c <= 0.0031308 ? 12.92 * c : 1.055 * c ** (1 / 2.4) - 0.055
}

function toLinear(channel: number): number {
  return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4
}

function oklabToRgb(l: number, a: number, b: number, alpha: number): Rgba {
  const l1 = (l + 0.3963377774 * a + 0.2158037573 * b) ** 3
  const m1 = (l - 0.1055613458 * a - 0.0638541728 * b) ** 3
  const s1 = (l - 0.0894841775 * a - 1.291485548 * b) ** 3
  return {
    r: fromLinear(4.0767416621 * l1 - 3.3077115913 * m1 + 0.2309699292 * s1),
    g: fromLinear(-1.2684380046 * l1 + 2.6097574011 * m1 - 0.3413193965 * s1),
    b: fromLinear(-0.0041960863 * l1 - 0.7034186147 * m1 + 1.707614701 * s1),
    a: alpha,
  }
}

function labToRgb(l: number, a: number, b: number, alpha: number): Rgba {
  const fy = (l + 16) / 116
  const fx = fy + a / 500
  const fz = fy - b / 200
  const e = 216 / 24389
  const k = 24389 / 27
  const x = ((fx ** 3 > e ? fx ** 3 : (116 * fx - 16) / k) * 0.3457) / 0.3585
  const y = l > k * e ? fy ** 3 : l / k
  const z = ((fz ** 3 > e ? fz ** 3 : (116 * fz - 16) / k) * (1 - 0.3457 - 0.3585)) / 0.3585
  const x65 = 0.9554734527042182 * x - 0.023098536874261423 * y + 0.0632593086610217 * z
  const y65 = -0.028369706963208136 * x + 1.0099954580058226 * y + 0.021041398966943008 * z
  const z65 = 0.012314001688319899 * x - 0.020507696433477912 * y + 1.3303659366080753 * z
  return {
    r: fromLinear(3.2409699419045226 * x65 - 1.537383177570094 * y65 - 0.4986107602930034 * z65),
    g: fromLinear(-0.9692436362808796 * x65 + 1.8759675015077202 * y65 + 0.04155505740717559 * z65),
    b: fromLinear(0.05563007969699366 * x65 - 0.20397695888897652 * y65 + 1.0569715142428786 * z65),
    a: alpha,
  }
}

function hslToRgb(h: number, s: number, l: number, alpha: number): Rgba {
  const k = (n: number) => (n + h / 30) % 12
  const chroma = s * Math.min(l, 1 - l)
  const f = (n: number) => l - chroma * Math.max(-1, Math.min(k(n) - 3, Math.min(9 - k(n), 1)))
  return { r: f(0), g: f(8), b: f(4), a: alpha }
}

function number(token: string, percentScale = 1): number {
  if (token === 'none') return 0
  if (token.endsWith('%')) return (Number(token.slice(0, -1)) / 100) * percentScale
  if (token.endsWith('deg')) return Number(token.slice(0, -3))
  return Number(token)
}

function splitArgs(body: string): { channels: string[]; alpha: number } {
  const [main, alphaPart] = body.includes('/') ? body.split('/') : [body, undefined]
  const channels = main.replace(/,/g, ' ').trim().split(/\s+/)
  let alpha = alphaPart === undefined ? 1 : number(alphaPart.trim(), 1)
  if (alphaPart === undefined && channels.length === 4) alpha = number(channels.pop() as string, 1)
  return { channels, alpha }
}

/** Parses a computed CSS colour (rgb, hsl, oklch, oklab, lab, lch, color(), hex); undefined if unknown. */
export function parseColour(input: string): Rgba | undefined {
  const value = input.trim().toLowerCase()
  if (value === 'transparent') return { r: 0, g: 0, b: 0, a: 0 }
  const hex = /^#([0-9a-f]{3,8})$/.exec(value)
  if (hex) {
    const digits = hex[1].length <= 4 ? [...hex[1]].map((d) => d + d).join('') : hex[1]
    const channel = (i: number) => Number.parseInt(digits.slice(i, i + 2), 16) / 255
    return { r: channel(0), g: channel(2), b: channel(4), a: digits.length === 8 ? channel(6) : 1 }
  }
  const fn = /^([a-z-]+)\((.*)\)$/.exec(value)
  if (!fn) return undefined
  const [, name, body] = fn
  if (name === 'color') {
    const parts = body.trim().split(/\s+/)
    const space = parts.shift()
    const { channels, alpha } = splitArgs(parts.join(' '))
    const [r, g, b] = channels.map((c) => number(c, 1))
    if (space === 'srgb') return { r, g, b, a: alpha }
    if (space === 'srgb-linear')
      return { r: fromLinear(r), g: fromLinear(g), b: fromLinear(b), a: alpha }
    return { r, g, b, a: alpha }
  }
  const { channels, alpha } = splitArgs(body)
  switch (name) {
    case 'rgb':
    case 'rgba':
      return {
        r: number(channels[0], 255) / 255,
        g: number(channels[1], 255) / 255,
        b: number(channels[2], 255) / 255,
        a: alpha,
      }
    case 'hsl':
    case 'hsla':
      return hslToRgb(number(channels[0]), number(channels[1], 1), number(channels[2], 1), alpha)
    case 'oklab':
      return oklabToRgb(
        number(channels[0], 1),
        number(channels[1], 0.4),
        number(channels[2], 0.4),
        alpha
      )
    case 'oklch': {
      const hue = (number(channels[2]) * Math.PI) / 180
      const chroma = number(channels[1], 0.4)
      return oklabToRgb(
        number(channels[0], 1),
        chroma * Math.cos(hue),
        chroma * Math.sin(hue),
        alpha
      )
    }
    case 'lab':
      return labToRgb(
        number(channels[0], 100),
        number(channels[1], 125),
        number(channels[2], 125),
        alpha
      )
    case 'lch': {
      const hue = (number(channels[2]) * Math.PI) / 180
      const chroma = number(channels[1], 150)
      return labToRgb(
        number(channels[0], 100),
        chroma * Math.cos(hue),
        chroma * Math.sin(hue),
        alpha
      )
    }
    default:
      return undefined
  }
}

/** Paints `top` over an opaque `bottom`. */
export function composite(top: Rgba, bottom: Rgba): Rgba {
  const a = clamp01(top.a)
  return {
    r: top.r * a + bottom.r * (1 - a),
    g: top.g * a + bottom.g * (1 - a),
    b: top.b * a + bottom.b * (1 - a),
    a: 1,
  }
}

/** WCAG 2.2 relative luminance. */
export function luminance(colour: Rgba): number {
  return (
    0.2126 * toLinear(clamp01(colour.r)) +
    0.7152 * toLinear(clamp01(colour.g)) +
    0.0722 * toLinear(clamp01(colour.b))
  )
}

/** WCAG 2.2 contrast ratio of two opaque colours, 1 to 21. */
export function contrastRatio(a: Rgba, b: Rgba): number {
  const la = luminance(a)
  const lb = luminance(b)
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05)
}

export function toHex(colour: Rgba): string {
  const channel = (value: number) =>
    Math.round(clamp01(value) * 255)
      .toString(16)
      .padStart(2, '0')
  return `#${channel(colour.r)}${channel(colour.g)}${channel(colour.b)}`
}

/** A colour's OKLCH lightness (0 to 1), chroma and hue in degrees. */
export function toOklch(colour: Rgba): { l: number; c: number; h: number } {
  const r = toLinear(clamp01(colour.r))
  const g = toLinear(clamp01(colour.g))
  const b = toLinear(clamp01(colour.b))
  const l1 = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b)
  const m1 = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b)
  const s1 = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)
  const l = 0.2104542553 * l1 + 0.793617785 * m1 - 0.0040720468 * s1
  const a = 1.9779984951 * l1 - 2.428592205 * m1 + 0.4505937099 * s1
  const bb = 0.0259040371 * l1 + 0.7827717662 * m1 - 0.808675766 * s1
  const hue = (Math.atan2(bb, a) * 180) / Math.PI
  return { l, c: Math.hypot(a, bb), h: hue < 0 ? hue + 360 : hue }
}

/** Whether two colours have the same RGB within `tolerance` of a channel's 0 to 1 range. */
export function sameRgb(a: Rgba, b: Rgba, tolerance = 2 / 255): boolean {
  return (
    Math.abs(a.r - b.r) <= tolerance &&
    Math.abs(a.g - b.g) <= tolerance &&
    Math.abs(a.b - b.b) <= tolerance
  )
}

const parsed = new Map<string, Rgba | undefined>()

/** `parseColour`, remembered: a page repeats the same few computed colours thousands of times. */
export function colourOf(value: string): Rgba | undefined {
  if (!parsed.has(value)) parsed.set(value, parseColour(value))
  return parsed.get(value)
}
