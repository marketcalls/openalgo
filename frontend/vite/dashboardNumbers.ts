import type { Plugin } from 'vite'
import { istDates } from './dashboardDates'

/** The one module of @openuidev/dashboard-library 1.1.1 that formats the figures it draws. */
export const DASHBOARD_FORMAT_MODULE =
  /[\\/]@openuidev[\\/]dashboard-library[\\/]dist[\\/]shared[\\/]format\.mjs$/

export const US_NUMBERS = 'new Intl.NumberFormat("en-US"'
export const INDIAN_NUMBERS = 'new Intl.NumberFormat("en-IN"'

/**
 * The dashboard library's format module with Indian grouping, lakh and crore.
 *
 * @openuidev/dashboard-library 1.1.1 writes every figure through one
 * `Intl.NumberFormat("en-US", ...)` and takes no locale, so its axes and labels
 * would read 12,345,678 and 12.3M. In "en-IN" the same options read
 * 1,23,45,678 and 1.2Cr, as DESIGN.md asks. A module that no longer holds
 * exactly one such call fails the build instead of drawing American figures.
 *
 * @param code - The module's source.
 * @param id - The module's resolved path, query removed.
 * @returns The source to use, or `null` for any other module.
 */
export function indianNumbers(code: string, id: string): string | null {
  if (!DASHBOARD_FORMAT_MODULE.test(id)) return null
  const found = code.split(US_NUMBERS).length - 1
  if (found !== 1) {
    throw new Error(
      `${id} holds ${found} of ${US_NUMBERS}, not 1: check its number locale before upgrading @openuidev/dashboard-library`
    )
  }
  return code.replace(US_NUMBERS, INDIAN_NUMBERS)
}

/** Vite and Vitest plugin applying {@link indianNumbers} and {@link istDates}. */
export function dashboardNumbersInIndia(): Plugin {
  return {
    name: 'dashboard-numbers-in-india',
    enforce: 'pre',
    transform(code, id) {
      const module = id.split('?')[0]
      const numbers = indianNumbers(code, module)
      const changed = istDates(numbers ?? code, module) ?? numbers
      return changed === null ? null : { code: changed, map: null }
    },
  }
}
