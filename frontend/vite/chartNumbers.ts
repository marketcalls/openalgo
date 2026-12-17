import type { Plugin } from 'vite'

/**
 * One piece of @openuidev/react-components 0.0.6 or
 * @openuidev/intelligent-ui-library 0.0.6 that writes or reads the figures their
 * charts draw, and the version put in its place.
 */
export interface ChartNumberPatch {
  /** The module's path inside the package's `dist`. */
  module: RegExp
  /** Where the replaced text starts: found exactly once in the module. */
  start: string
  /** Where it ends: the first occurrence after `start`, kept. */
  end: string
  /** Text the replaced part must hold, so a changed function is not replaced blind. */
  holds: readonly string[]
  replacement: string
}

const DIST = String.raw`[\\/]@openuidev[\\/]react-components[\\/]dist[\\/]components[\\/]Charts[\\/]`
const INTELLIGENT_CHART = String.raw`[\\/]@openuidev[\\/]intelligent-ui-library[\\/]dist[\\/]lib[\\/]Chart[\\/]index\.mjs$`

/** Indian grouping with a fixed count of decimals, in the module's own scope. */
const GROUP = `const groupIndian = (n, d) => new Intl.NumberFormat("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d }).format(n);`

export const CHART_NUMBER_PATCHES: readonly ChartNumberPatch[] = [
  {
    module: new RegExp(`${DIST}utils[\\\\/]styleUtils\\.mjs$`),
    start: 'const numberTickFormatter = (value) => {',
    end: 'const DEFAULT_MIN_Y_AXIS_WIDTH',
    holds: ['+ "K"', '+ "M"', '+ "B"'],
    replacement: `${GROUP}
const numberTickFormatter = (value) => {
	if (typeof value !== "number") return String(value);
	const absValue = Math.abs(value);
	const sign = value < 0 ? "-" : "";
	if (absValue < 1e5) return groupIndian(value, value % 1 !== 0 ? 2 : 0);
	const lakh = Math.round(absValue / 1e4) / 10;
	if (lakh < 10) return sign + lakh + "L";
	if (Math.round(absValue / 1e5) < 100) return sign + Math.round(absValue / 1e5) + "L";
	const crore = Math.round(absValue / 1e6) / 10;
	if (crore < 10) return sign + crore + "Cr";
	return sign + groupIndian(Math.round(absValue / 1e7), 0) + "Cr";
};
`,
  },
  {
    module: new RegExp(`${DIST}shared[\\\\/]core[\\\\/]PortalTooltip[\\\\/]utils[\\\\/]index\\.mjs$`),
    start: 'const tooltipNumberFormatter = (value) => {',
    end: '//#endregion',
    holds: ['absValue.toLocaleString()', '"K"', '"M"'],
    replacement: `const tooltipNumberFormatter = (value) => {
	const sign = value < 0 ? "-" : "";
	const absValue = Math.abs(value);
	if (absValue < 1e5) return sign + absValue.toLocaleString("en-IN");
	const crore = absValue >= 1e7;
	const scaled = Math.floor(absValue / (crore ? 1e7 : 1e5) * 10) / 10;
	return sign + scaled.toLocaleString("en-IN") + (crore ? "Cr" : "L");
};
`,
  },
  {
    module: new RegExp(`${DIST}ScatterChart[\\\\/]utils[\\\\/]scatterChartUtils\\.mjs$`),
    start: 'value.toLocaleString()',
    end: ' : value',
    holds: [],
    replacement: 'value.toLocaleString("en-IN")',
  },
  {
    module: new RegExp(`${DIST}shared[\\\\/]core[\\\\/]StackedLegend[\\\\/]stackedLegendLayout\\.mjs$`),
    start: 'if (format === "number") return `${value}`;',
    end: '\n',
    holds: [],
    replacement:
      'if (format === "number") return Number(value).toLocaleString("en-IN", { maximumFractionDigits: 20 });',
  },
  {
    module: new RegExp(INTELLIGENT_CHART),
    start: 'typeof row[key] === "number" ? row[key] : 0;',
    end: '\n',
    holds: [],
    replacement: 'typeof row[key] === "number" ? row[key] : null;',
  },
  {
    module: new RegExp(INTELLIGENT_CHART),
    start: 'data: rows.map((row) => ({',
    end: '}))',
    holds: ['Number(row[category] ?? 0)', 'Number(row[key] ?? 0)'],
    replacement: `data: rows.filter((row) => [row[category], row[key]].every((v) => v !== null && v !== void 0 && v !== "" && Number.isFinite(Number(v)))).map((row) => ({
					x: Number(row[category]),
					y: Number(row[key])
				`,
  },
]

function count(code: string, text: string): number {
  return code.split(text).length - 1
}

function applied(code: string, id: string, patch: ChartNumberPatch): string {
  const found = count(code, patch.start)
  const from = code.indexOf(patch.start)
  const to = from < 0 ? -1 : code.indexOf(patch.end, from + patch.start.length)
  const part = to < 0 ? '' : code.slice(from, to)
  const missing = patch.holds.filter((text) => !part.includes(text))
  if (found !== 1 || to < 0 || missing.length > 0) {
    throw new Error(
      `${id} no longer holds the number handling this build replaces (${patch.start}): check it before upgrading @openuidev`
    )
  }
  return code.slice(0, from) + patch.replacement + code.slice(to)
}

/**
 * A chart module with lakh and crore in place of K, M and B, and a missing
 * figure left missing.
 *
 * @openuidev/react-components 0.0.6 writes axis ticks as 12.3M, tooltips as
 * 12.3M and donut legend values ungrouped, through functions it takes no
 * locale or formatter for; DESIGN.md asks for 1.2Cr, and for 85,000 rather
 * than 85K. @openuidev/intelligent-ui-library 0.0.6's Chart turns a missing
 * figure into 0 before react-components sees it, which would draw a missing
 * open interest as a zero bar or a point at the origin; react-components
 * itself draws nothing there and says "No data". A module whose code no longer
 * reads as expected fails the build instead.
 *
 * @param code - The module's source.
 * @param id - The module's resolved path, query removed.
 * @returns The source to use, or `null` for any other module.
 */
export function indianChartNumbers(code: string, id: string): string | null {
  const patches = CHART_NUMBER_PATCHES.filter((each) => each.module.test(id))
  if (patches.length === 0) return null
  return patches.reduce((changed, patch) => applied(changed, id, patch), code)
}

/** Vite, Vitest and dependency pre-bundling plugin applying {@link indianChartNumbers}. */
export function chartNumbersInIndia(): Plugin {
  return {
    name: 'chart-numbers-in-india',
    enforce: 'pre',
    transform(code, id) {
      const changed = indianChartNumbers(code, id.split('?')[0])
      return changed === null ? null : { code: changed, map: null }
    },
  }
}
