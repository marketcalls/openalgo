/** US daylight saving time: from the second Sunday of March to the first Sunday of November. */
export function isUsDaylightSaving(year: number, month: number, day: number): boolean {
  const nthSunday = (monthIndex: number, nth: number) => {
    const first = new Date(Date.UTC(year, monthIndex, 1)).getUTCDay()
    return 1 + ((7 - first) % 7) + 7 * (nth - 1)
  }
  const at = Date.UTC(year, month, day)
  return at >= Date.UTC(year, 2, nthSunday(2, 2)) && at < Date.UTC(year, 10, nthSunday(10, 1))
}

/** The seasons the market calendar names, under the names it sends them by. */
const SEASON_RULES: Readonly<Record<string, typeof isUsDaylightSaving>> = {
  us_dst: isUsDaylightSaving,
}

/**
 * Whether a named season holds on a calendar date, `month` counting January as
 * 0, or undefined for a season this page has no rule for.
 */
export function seasonHolds(
  season: string,
  year: number,
  month: number,
  day: number
): boolean | undefined {
  const rule = Object.hasOwn(SEASON_RULES, season) ? SEASON_RULES[season] : undefined
  return rule?.(year, month, day)
}
