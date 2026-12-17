/** One text of a module's date code, what it becomes, and how many times it is there. */
interface DatePatch {
  find: string
  replace: string
  count: number
}

const DIST = String.raw`[\\/]@openuidev[\\/]dashboard-library[\\/]dist[\\/]`

const IST_HELPERS = `const IST_ZONE = "Asia/Kolkata";
const IST_OFFSET_MS = 198e5;
const inIndia = (date) => new Date(date.getTime() + IST_OFFSET_MS);
`

/**
 * The modules of @openuidev/dashboard-library 1.1.1 that read or write dates,
 * and how each is moved to IST.
 */
export const IST_MODULES: readonly { module: RegExp; patches: readonly DatePatch[] }[] = [
  {
    module: new RegExp(`${DIST}shared[\\\\/]format\\.mjs$`),
    patches: [
      { find: 'const ISO_DATE = ', replace: `${IST_HELPERS}const ISO_DATE = `, count: 1 },
      {
        find: 'const day = new Date(iso);',
        replace: String.raw`const day = new Date(/(?:Z|[+-]\d{2}:\d{2})$/.test(iso) ? iso : iso + "+05:30");`,
        count: 1,
      },
      {
        find: 'new Date(year, index, 1)',
        replace: 'new Date(Date.UTC(year, index, 1) - IST_OFFSET_MS)',
        count: 1,
      },
      {
        find: 'new Date(y, m - 1, d, hours, min, sec)',
        replace: 'new Date(Date.UTC(y, m - 1, d, hours, min, sec) - IST_OFFSET_MS)',
        count: 1,
      },
      {
        find: 'date.getMonth() !== m - 1 || date.getDate() !== d',
        replace: 'inIndia(date).getUTCMonth() !== m - 1 || inIndia(date).getUTCDate() !== d',
        count: 1,
      },
      {
        find: 'date.getHours() === 0 && date.getMinutes() === 0 && date.getSeconds() === 0',
        replace:
          'inIndia(date).getUTCHours() === 0 && inIndia(date).getUTCMinutes() === 0 && inIndia(date).getUTCSeconds() === 0',
        count: 1,
      },
      {
        find: 'day.getFullYear() === (/* @__PURE__ */ new Date()).getFullYear()',
        replace:
          'inIndia(day).getUTCFullYear() === inIndia(/* @__PURE__ */ new Date()).getUTCFullYear()',
        count: 1,
      },
      {
        find: 'const year = (/* @__PURE__ */ new Date()).getFullYear();',
        replace: 'const year = inIndia(/* @__PURE__ */ new Date()).getUTCFullYear();',
        count: 1,
      },
      {
        find: 'date.date.getFullYear() !== year',
        replace: 'inIndia(date.date).getUTCFullYear() !== year',
        count: 1,
      },
      {
        find: 'toLocaleDateString("en-US", {',
        replace: 'toLocaleDateString("en-US", { timeZone: IST_ZONE,',
        count: 3,
      },
      {
        find: 'toLocaleTimeString("en-US", {',
        replace: 'toLocaleTimeString("en-US", { timeZone: IST_ZONE,',
        count: 1,
      },
    ],
  },
  {
    module: new RegExp(`${DIST}components[\\\\/]tables[\\\\/]Table[\\\\/]Table\\.mjs$`),
    patches: [
      {
        find: 'const date = parseDateText(text).date;',
        replace: 'const india = new Date(parseDateText(text).date.getTime() + 198e5);',
        count: 1,
      },
      {
        find: '${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}',
        replace:
          '${india.getUTCFullYear()}-${pad(india.getUTCMonth() + 1)}-${pad(india.getUTCDate())}',
        count: 1,
      },
    ],
  },
]

/** Calls that read or write a date in the browser's own zone; none may be left in a patched module. */
export const LOCAL_ZONE_READS: readonly RegExp[] = [
  /\.get(FullYear|Month|Date|Day|Hours|Minutes|Seconds)\(/,
  /\.toLocale(Date|Time)?String\((?!"en-US", \{ timeZone: IST_ZONE)/,
  /\.to(Date|Time)String\(/,
  /Intl\.DateTimeFormat\((?![^)]*timeZone)/,
  /new Date\(\w+, /,
]

function count(code: string, text: string): number {
  return code.split(text).length - 1
}

/**
 * A dashboard library module reading and writing every date in IST.
 *
 * @openuidev/dashboard-library 1.1.1 reads a bare date or a month as the
 * browser's local midnight and writes dates and times with
 * `toLocaleDateString` and `toLocaleTimeString` and no time zone, so a browser
 * outside India shows 09:15 IST as 3:45 AM. Here a date without a zone is IST,
 * its parts are read in IST and it is written in Asia/Kolkata. A module whose
 * date code no longer reads as expected, or that still reads the local zone,
 * fails the build instead of drawing another zone's clock.
 *
 * @param code - The module's source.
 * @param id - The module's resolved path, query removed.
 * @returns The source to use, or `null` for any other module.
 */
export function istDates(code: string, id: string): string | null {
  const found = IST_MODULES.find((each) => each.module.test(id))
  if (!found) return null
  let changed = code
  for (const patch of found.patches) {
    const times = count(changed, patch.find)
    if (times !== patch.count) {
      throw new Error(
        `${id} holds ${times} of ${patch.find}, not ${patch.count}: check its dates before upgrading @openuidev/dashboard-library`
      )
    }
    changed = changed.split(patch.find).join(patch.replace)
  }
  const left = LOCAL_ZONE_READS.find((read) => read.test(changed))
  if (left) {
    throw new Error(
      `${id} still reads dates in the local zone (${left}): check its dates before upgrading @openuidev/dashboard-library`
    )
  }
  return changed
}
