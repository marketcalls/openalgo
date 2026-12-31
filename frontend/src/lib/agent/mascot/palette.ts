/**
 * The colours a bot's mascot can wear. A bot stores one of these names, or a
 * custom `#rrggbb`; anything else draws as {@link FALLBACK_COLOR}.
 */
export const MASCOT_COLORS = {
  green: '#009957',
  blue: '#377fe6',
  red: '#d94b52',
  orange: '#e78531',
  purple: '#8057c8',
  cyan: '#0ea5c6',
  pink: '#d84f8b',
  yellow: '#d8a729',
  teal: '#01a492',
  coral: '#e5634e',
  silver: '#a8adb4',
  steel: '#b3bac4',
} as const

export type MascotColorName = keyof typeof MASCOT_COLORS

export const COLOR_NAMES = Object.keys(MASCOT_COLORS) as MascotColorName[]

export const FALLBACK_COLOR: MascotColorName = 'silver'

/** The quiet grey a new bot is never given first; the trader can still pick it. */
export const UNOFFERED_COLOR: MascotColorName = 'steel'

const RENAMED: Readonly<Record<string, MascotColorName>> = {
  slate: 'silver',
  amber: 'orange',
  rose: 'red',
  violet: 'purple',
}

const STEEL_STOPS: Stops = ['#f1f4f7', '#aeb8c3', '#66717e']

const CUSTOM = /^#[0-9a-f]{6}$/i

/** Light, middle and dark stops of the body's shading. */
export type Stops = readonly [string, string, string]

export function isCustomColor(value: string | null | undefined): value is string {
  return value != null && CUSTOM.test(value)
}

export function colorName(value: string | null | undefined): MascotColorName | null {
  if (value == null) return null
  if (value in MASCOT_COLORS) return value as MascotColorName
  return RENAMED[value] ?? null
}

/** The stored value a bot's colour should be saved as, or null when it is not one. */
export function storedColor(value: string | null | undefined): string | null {
  if (isCustomColor(value)) return value.toLowerCase()
  return colorName(value)
}

export function mascotFill(value: string | null | undefined): string {
  if (isCustomColor(value)) return value.toLowerCase()
  return MASCOT_COLORS[colorName(value) ?? FALLBACK_COLOR]
}

export function mascotStops(value: string | null | undefined): Stops {
  if (!isCustomColor(value) && colorName(value) === 'steel') return STEEL_STOPS
  const fill = mascotFill(value)
  return [mix(fill, '#ffffff', 0.55), fill, mix(fill, '#000000', 0.42)]
}

export function mix(hex: string, other: string, amount: number): string {
  const a = channels(hex)
  const b = channels(other)
  return `#${a
    .map((value, index) =>
      Math.round(value + (b[index] - value) * amount)
        .toString(16)
        .padStart(2, '0')
    )
    .join('')}`
}

/** Dark ink for marks drawn on a light bot colour. */
export const INK_ON_LIGHT = '#111827'

/** White or dark ink, whichever reads better on the bot colour `value`. */
export function readableOn(value: string | null | undefined): string {
  const fill = mascotFill(value)
  return contrastRatio(fill, '#ffffff') >= contrastRatio(fill, INK_ON_LIGHT)
    ? '#ffffff'
    : INK_ON_LIGHT
}

/** The WCAG 2 contrast ratio between two `#rrggbb` colours, from 1 to 21. */
export function contrastRatio(a: string, b: string): number {
  const [light, dark] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (light + 0.05) / (dark + 0.05)
}

function luminance(hex: string): number {
  const [r, g, b] = channels(hex).map((value) => {
    const share = value / 255
    return share <= 0.04045 ? share / 12.92 : ((share + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

function channels(hex: string): [number, number, number] {
  return [1, 3, 5].map((start) => Number.parseInt(hex.slice(start, start + 2), 16)) as [
    number,
    number,
    number,
  ]
}

/** The first colour none of `taken` wears, in palette order; the least worn when all are. */
export function freeColor(taken: Iterable<string | null | undefined>): MascotColorName {
  const choices = COLOR_NAMES.filter((name) => name !== UNOFFERED_COLOR)
  const worn = new Map<MascotColorName, number>(choices.map((name) => [name, 0]))
  for (const value of taken) {
    const name = colorName(value)
    const count = name == null ? undefined : worn.get(name)
    if (name != null && count != null) worn.set(name, count + 1)
  }
  let best = choices[0]
  for (const name of choices) {
    if ((worn.get(name) ?? 0) < (worn.get(best) ?? 0)) best = name
  }
  return best
}
