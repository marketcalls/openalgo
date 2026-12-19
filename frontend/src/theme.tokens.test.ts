import { readFileSync } from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import { COMPARISON_PALETTE } from './lib/trading/comparisonColors'

/**
 * The v3 palette, written out from the design (palette.json in the design
 * hand-off), for Live light (:root), Live dark (.dark) and Analyzer (.analyzer).
 * The stylesheet holds the same colours as oklch(), the form canvas charts and
 * the agent dashboard read at runtime; this converts each back to sRGB and
 * compares, so a typo in a lightness or a hue fails here rather than on screen.
 */
const EXPECTED: Record<string, Record<string, string>> = {
  ':root': {
    '--background': '#FFFFFF',
    '--foreground': '#0F0F0F',
    '--card': '#FFFFFF',
    '--card-foreground': '#0F0F0F',
    '--popover': '#FFFFFF',
    '--popover-foreground': '#0F0F0F',
    '--primary': '#0F0F0F',
    '--primary-foreground': '#FCFCFC',
    '--secondary': '#F6F6F6',
    '--secondary-foreground': '#0F0F0F',
    '--muted': '#F6F6F6',
    '--muted-foreground': '#525252',
    '--accent': '#F6F6F6',
    '--accent-foreground': '#0F0F0F',
    '--destructive': '#CD1622',
    '--destructive-foreground': '#FFFFFF',
    '--border': '#E3E3E3',
    '--input': '#808080',
    '--ring': '#C003A0',
    '--chart-1': '#F5A623',
    '--chart-2': '#A3E635',
    '--chart-3': '#22D3EE',
    '--chart-4': '#A78BFA',
    '--chart-5': '#F472B6',
    '--series-1': '#F5A623',
    '--series-2': '#A3E635',
    '--series-3': '#22D3EE',
    '--series-4': '#A78BFA',
    '--series-5': '#F472B6',
    '--sidebar': '#F5F5F5',
    '--sidebar-foreground': '#0F0F0F',
    '--sidebar-primary': '#C003A0',
    '--sidebar-primary-foreground': '#FFFFFF',
    '--sidebar-accent': '#EBEBEB',
    '--sidebar-accent-foreground': '#0F0F0F',
    '--sidebar-border': '#E3E3E3',
    '--sidebar-ring': '#C003A0',
    '--profit': '#007A34',
    '--profit-foreground': '#FFFFFF',
    '--loss': '#CD1622',
    '--loss-foreground': '#FFFFFF',
    '--buy': '#1957D2',
    '--buy-foreground': '#FFFFFF',
    '--sell': '#C14900',
    '--sell-foreground': '#FFFFFF',
    '--canvas': '#F5F5F5',
    '--surface': '#FFFFFF',
    '--raised': '#F6F6F6',
    '--pressed': '#EBEBEB',
    '--overlay': '#FFFFFF',
    '--line': '#E3E3E3',
    '--line-strong': '#CACACA',
    '--edge': '#808080',
    '--grid': '#F0F0F0',
    '--text-2': '#525252',
    '--text-3': '#6E6E6E',
    '--ink': '#0F0F0F',
    '--on-ink': '#FCFCFC',
    '--brand': '#C003A0',
    '--on-brand': '#FFFFFF',
    '--brand-soft': '#FFE6F7',
    '--warning': '#976200',
    '--info': '#006C9D',
    '--on-fill': '#FFFFFF',
    '--profit-soft': '#DCF7E2',
    '--loss-soft': '#FFE7E5',
    '--buy-soft': '#E4EFFF',
    '--sell-soft': '#FFE9D5',
    '--warning-soft': '#FBEEC9',
    '--series-amber': '#F5A623',
    '--series-lime': '#A3E635',
    '--series-cyan': '#22D3EE',
    '--series-violet': '#A78BFA',
    '--series-pink': '#F472B6',
  },
  '.dark': {
    '--background': '#0A0A0A',
    '--foreground': '#F3F3F3',
    '--card': '#0A0A0A',
    '--card-foreground': '#F3F3F3',
    '--popover': '#171717',
    '--popover-foreground': '#F3F3F3',
    '--primary': '#F3F3F3',
    '--primary-foreground': '#0A0A0A',
    '--secondary': '#131313',
    '--secondary-foreground': '#F3F3F3',
    '--muted': '#131313',
    '--muted-foreground': '#ABABAB',
    '--accent': '#131313',
    '--accent-foreground': '#F3F3F3',
    '--destructive': '#FF5E5E',
    '--destructive-foreground': '#0A0A0A',
    '--border': '#1E1E1E',
    '--input': '#636363',
    '--ring': '#F94AD3',
    '--chart-1': '#F5A623',
    '--chart-2': '#A3E635',
    '--chart-3': '#22D3EE',
    '--chart-4': '#A78BFA',
    '--chart-5': '#F472B6',
    '--series-1': '#F5A623',
    '--series-2': '#A3E635',
    '--series-3': '#22D3EE',
    '--series-4': '#A78BFA',
    '--series-5': '#F472B6',
    '--sidebar': '#040404',
    '--sidebar-foreground': '#F3F3F3',
    '--sidebar-primary': '#F94AD3',
    '--sidebar-primary-foreground': '#0A0A0A',
    '--sidebar-accent': '#242424',
    '--sidebar-accent-foreground': '#F3F3F3',
    '--sidebar-border': '#1E1E1E',
    '--sidebar-ring': '#F94AD3',
    '--profit': '#3DDF7D',
    '--profit-foreground': '#0A0A0A',
    '--loss': '#FF5E5E',
    '--loss-foreground': '#0A0A0A',
    '--buy': '#5EA1FF',
    '--buy-foreground': '#0A0A0A',
    '--sell': '#FE973B',
    '--sell-foreground': '#0A0A0A',
    '--canvas': '#040404',
    '--surface': '#0A0A0A',
    '--raised': '#131313',
    '--pressed': '#242424',
    '--overlay': '#171717',
    '--line': '#1E1E1E',
    '--line-strong': '#3D3D3D',
    '--edge': '#636363',
    '--grid': '#141414',
    '--text-2': '#ABABAB',
    '--text-3': '#828282',
    '--ink': '#F3F3F3',
    '--on-ink': '#0A0A0A',
    '--brand': '#F94AD3',
    '--on-brand': '#0A0A0A',
    '--brand-soft': '#401035',
    '--warning': '#F9C635',
    '--info': '#6EC3EB',
    '--on-fill': '#0A0A0A',
    '--profit-soft': '#0A371B',
    '--loss-soft': '#491414',
    '--buy-soft': '#0E2648',
    '--sell-soft': '#412308',
    '--warning-soft': '#3A2C01',
    '--series-amber': '#F5A623',
    '--series-lime': '#A3E635',
    '--series-cyan': '#22D3EE',
    '--series-violet': '#A78BFA',
    '--series-pink': '#F472B6',
  },
  '.analyzer': {
    '--background': '#002532',
    '--foreground': '#E6F7FA',
    '--card': '#002532',
    '--card-foreground': '#E6F7FA',
    '--popover': '#003442',
    '--popover-foreground': '#E6F7FA',
    '--primary': '#E6F7FA',
    '--primary-foreground': '#001C28',
    '--secondary': '#00313F',
    '--secondary-foreground': '#E6F7FA',
    '--muted': '#00313F',
    '--muted-foreground': '#A2D1D9',
    '--accent': '#00313F',
    '--accent-foreground': '#E6F7FA',
    '--destructive': '#FF7C7C',
    '--destructive-foreground': '#001C28',
    '--border': '#1B5361',
    '--input': '#448C9B',
    '--ring': '#6CE6F1',
    '--chart-1': '#F5A623',
    '--chart-2': '#A3E635',
    '--chart-3': '#22D3EE',
    '--chart-4': '#A78BFA',
    '--chart-5': '#F472B6',
    '--series-1': '#F5A623',
    '--series-2': '#A3E635',
    '--series-3': '#22D3EE',
    '--series-4': '#A78BFA',
    '--series-5': '#F472B6',
    '--sidebar': '#001C28',
    '--sidebar-foreground': '#E6F7FA',
    '--sidebar-primary': '#6CE6F1',
    '--sidebar-primary-foreground': '#001C28',
    '--sidebar-accent': '#063E4E',
    '--sidebar-accent-foreground': '#E6F7FA',
    '--sidebar-border': '#1B5361',
    '--sidebar-ring': '#6CE6F1',
    '--profit': '#57E88B',
    '--profit-foreground': '#001C28',
    '--loss': '#FF7C7C',
    '--loss-foreground': '#001C28',
    '--buy': '#94B4FF',
    '--buy-foreground': '#001C28',
    '--sell': '#FFA351',
    '--sell-foreground': '#001C28',
    '--canvas': '#001C28',
    '--surface': '#002532',
    '--raised': '#00313F',
    '--pressed': '#063E4E',
    '--overlay': '#003442',
    '--line': '#1B5361',
    '--line-strong': '#286472',
    '--edge': '#448C9B',
    '--grid': '#164A58',
    '--text-2': '#A2D1D9',
    '--text-3': '#6CA3AE',
    '--ink': '#E6F7FA',
    '--on-ink': '#001C28',
    '--brand': '#6CE6F1',
    '--on-brand': '#001C28',
    '--brand-soft': '#003E44',
    '--warning': '#FACF4E',
    '--info': '#4DB0F7',
    '--on-fill': '#001C28',
    '--profit-soft': '#03432F',
    '--loss-soft': '#53242D',
    '--buy-soft': '#1E345E',
    '--sell-soft': '#4F2F16',
    '--warning-soft': '#443A10',
    '--series-amber': '#F5A623',
    '--series-lime': '#A3E635',
    '--series-cyan': '#22D3EE',
    '--series-violet': '#A78BFA',
    '--series-pink': '#F472B6',
  },
}

const STYLES = readFileSync(path.join(__dirname, 'index.css'), 'utf-8')

/** The declarations of the first top-level block for a selector. */
function block(selector: string): Map<string, string> {
  const escaped = selector.replace(/[.[\]"()]/g, '\\$&')
  const found = new RegExp(`^${escaped} \\{([^}]*)\\}`, 'm').exec(STYLES)
  expect(found, `${selector} block`).not.toBeNull()
  const declarations = new Map<string, string>()
  for (const line of (found?.[1] ?? '').split(';')) {
    const [name, ...value] = line.split(':')
    if (name.trim().startsWith('--')) declarations.set(name.trim(), value.join(':').trim())
  }
  return declarations
}

/** oklch(L C H) to the sRGB channels 0 to 255, by the OKLab matrices. */
function oklchToRgb(value: string): [number, number, number] {
  const parts = /^oklch\(([\d.]+) ([\d.]+) ([\d.]+)\)$/.exec(value)
  expect(parts, `${value} is oklch(L C H)`).not.toBeNull()
  const [L, C, H] = (parts ?? []).slice(1).map(Number)
  const a = C * Math.cos((H * Math.PI) / 180)
  const b = C * Math.sin((H * Math.PI) / 180)
  const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3
  const m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3
  const s = (L - 0.0894841775 * a - 1.291485548 * b) ** 3
  const linear = [
    4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
  ]
  const encode = (x: number) =>
    x <= 0.0031308 ? 12.92 * x : 1.055 * Math.max(x, 0) ** (1 / 2.4) - 0.055
  const [r, g, bl] = linear.map((x) => Math.round(Math.min(1, Math.max(0, encode(x))) * 255))
  return [r, g, bl]
}

function hexToRgb(hex: string): [number, number, number] {
  const n = Number.parseInt(hex.slice(1), 16)
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255]
}

describe('the v3 colour tokens', () => {
  it.each(Object.keys(EXPECTED))('gives %s every v3 colour from the design palette', (selector) => {
    const declared = block(selector)
    for (const [name, hex] of Object.entries(EXPECTED[selector])) {
      const value = declared.get(name)
      expect(value, `${name} in ${selector}`).toMatch(/^oklch\(/)
      const got = oklchToRgb(value ?? '')
      const want = hexToRgb(hex)
      for (let i = 0; i < 3; i++) {
        expect(
          Math.abs(got[i] - want[i]),
          `${name} in ${selector}: ${got} for ${hex}`
        ).toBeLessThanOrEqual(1)
      }
    }
  })

  it('holds the comparison series the chart hands out, in the same order', () => {
    const names = ['amber', 'lime', 'cyan', 'violet', 'pink']
    for (const selector of Object.keys(EXPECTED)) {
      const declared = block(selector)
      names.forEach((name, i) => {
        const got = oklchToRgb(declared.get(`--series-${name}`) ?? '')
        const want = hexToRgb(COMPARISON_PALETTE[i])
        for (let c = 0; c < 3; c++) expect(Math.abs(got[c] - want[c])).toBeLessThanOrEqual(1)
      })
    }
  })

  it('draws Analyzer rules dashed and Live rules solid', () => {
    expect(block('.analyzer').get('--rule-style')).toBe('dashed')
    expect(block(':root').get('--rule-style')).toBe('solid')
    expect(block('.dark').get('--rule-style')).toBe('solid')
  })

  it('offers Violet and Ink beside the default Magenta, and no retired accent', () => {
    expect(block('[data-theme="violet"]:not(.analyzer)').get('--brand')).toMatch(/^oklch\(/)
    expect(block('[data-theme="violet"].dark:not(.analyzer)').get('--brand')).toMatch(/^oklch\(/)
    expect(block('[data-theme="ink"]:not(.analyzer)').get('--brand')).toBe('var(--ink)')
    for (const retired of ['green', 'blue', 'orange', 'zinc', 'slate', 'gray', 'neutral']) {
      expect(STYLES).not.toContain(`[data-theme="${retired}"]`)
    }
  })

  it("prints each Profile accent swatch in its accent's own colour, light and dark", () => {
    // Profile.tsx writes each swatch and the hex beside it as literal hex,
    // because the swatch shows the accent the Live look would draw rather than
    // the one in force; the stylesheet holds the same colours as oklch.
    const PROFILE = readFileSync(path.join(__dirname, 'pages', 'Profile.tsx'), 'utf-8')
    const list = /const ACCENT_COLORS[\s\S]*?\n\]\n/.exec(PROFILE)?.[0] ?? ''
    const accents = [
      ...list.matchAll(/value: '(\w+)',[\s\S]*?color: '([^']*)',\s*hex: \{([^}]*)\}/g),
    ].map(([, value, swatch, hexes]) => ({
      value,
      swatch,
      hex: Object.fromEntries(
        [...hexes.matchAll(/(\w+): '(#[0-9A-Fa-f]{6})'/g)].map(([, look, hex]) => [look, hex])
      ),
    }))
    expect(accents.map((a) => a.value)).toEqual(['magenta', 'violet', 'ink'])

    // The block that sets each accent's --brand in a look, and the look's own
    // block for a --brand that names another token.
    const LOOK = { light: ':root', dark: '.dark', analyzer: '.analyzer' } as const
    const BRAND: Record<string, Partial<Record<keyof typeof LOOK, string>>> = {
      magenta: { light: ':root', dark: '.dark' },
      violet: {
        light: '[data-theme="violet"]:not(.analyzer)',
        dark: '[data-theme="violet"].dark:not(.analyzer)',
      },
      ink: {
        light: '[data-theme="ink"]:not(.analyzer)',
        dark: '[data-theme="ink"]:not(.analyzer)',
      },
    }
    const colourOf = (look: keyof typeof LOOK, value: string): string => {
      const named = /^var\((--[\w-]+)\)$/.exec(value)
      return named ? (block(LOOK[look]).get(named[1]) ?? '') : value
    }

    for (const accent of accents) {
      expect(Object.keys(accent.hex), accent.value).toEqual(
        expect.arrayContaining(['light', 'dark'])
      )
      for (const [look, hex] of Object.entries(accent.hex)) {
        const key = look as keyof typeof LOOK
        // Only a swatch drawn in bg-ink prints an Analyzer hex: Analyzer's own ink.
        if (key === 'analyzer') expect(accent.swatch, `${accent.value} in Analyzer`).toBe('bg-ink')
        const declared =
          key === 'analyzer'
            ? 'var(--ink)'
            : (block(BRAND[accent.value][key] ?? '').get('--brand') ?? '')
        const got = oklchToRgb(colourOf(key, declared))
        const want = hexToRgb(hex)
        for (let c = 0; c < 3; c++) {
          expect(
            Math.abs(got[c] - want[c]),
            `${accent.value} ${look}: ${got} for ${hex}`
          ).toBeLessThanOrEqual(1)
        }
      }
      // A swatch drawn in literal hex draws the very colours it prints.
      const light = /(?:^| )bg-\[(#[0-9A-Fa-f]{6})\]/.exec(accent.swatch)?.[1]
      const dark = /dark:bg-\[(#[0-9A-Fa-f]{6})\]/.exec(accent.swatch)?.[1]
      if (accent.swatch !== 'bg-ink') {
        expect(light?.toUpperCase(), `${accent.value} swatch`).toBe(accent.hex.light.toUpperCase())
        expect(dark?.toUpperCase(), `${accent.value} dark swatch`).toBe(
          accent.hex.dark.toUpperCase()
        )
      }
    }
  })

  it('never lets a Live accent reach Analyzer', () => {
    const selectors = [...STYLES.matchAll(/^(\[data-theme=[^{]*)\{/gm)].map((m) => m[1].trim())
    expect(selectors.length).toBeGreaterThan(0)
    for (const selector of selectors) expect(selector).toContain(':not(.analyzer)')
  })

  it('exposes the v3 roles and the radius scale to Tailwind', () => {
    const theme = /@theme inline \{([^}]*)\}/.exec(STYLES)?.[1] ?? ''
    for (const name of [
      'brand',
      'brand-soft',
      'canvas',
      'raised',
      'line',
      'edge',
      'text-2',
      'text-3',
      'profit',
      'buy-soft',
      'series-amber',
    ]) {
      expect(theme).toContain(`--color-${name}: var(--${name});`)
    }
    expect(theme).toContain('--radius-sm: 4px;')
    expect(theme).toContain('--radius-md: 6px;')
    expect(theme).toContain('--radius-lg: 8px;')
    expect(theme).toContain('--radius-xl: 12px;')
  })
})
