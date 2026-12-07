/** The names a new bot is given, until the trader names it. */
export const BOT_NAMES = [
  'Scout',
  'Atlas',
  'Nova',
  'Juno',
  'Orion',
  'Vega',
  'Delta',
  'Theta',
  'Gamma',
  'Sigma',
  'Pilot',
  'Ranger',
  'Falcon',
  'Kestrel',
  'Comet',
  'Ember',
  'Quill',
  'Sage',
  'Echo',
  'Bolt',
  'Lumen',
  'Tally',
  'Ledger',
  'Ticker',
  'Cipher',
  'Harbor',
  'Summit',
  'Beacon',
  'Compass',
  'Anchor',
  'Maple',
  'Willow',
  'Indigo',
  'Saffron',
  'Marlin',
  'Otter',
  'Fable',
  'Rook',
] as const

/** The first name no bot in `taken` has; once all are used, a name with the lowest free number. */
export function freshName(taken: Iterable<string>, names: readonly string[] = BOT_NAMES): string {
  const used = new Set(Array.from(taken, (name) => name.trim().toLowerCase()))
  const free = names.find((name) => !used.has(name.toLowerCase()))
  if (free) return free
  for (let number = 2; ; number++) {
    for (const name of names) {
      const candidate = `${name} ${number}`
      if (!used.has(candidate.toLowerCase())) return candidate
    }
  }
}
