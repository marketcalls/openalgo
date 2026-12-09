import { readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import type { Violations } from './metrics.ts'

interface RouteRow {
  path: string
  component: string
  layout: string
  files: string[]
  violations: Violations
  states: { loading: boolean; empty: boolean; error: boolean; retry: boolean; readsData: boolean }
}

interface FileRow {
  file: string
  violations: Violations
}

const here = dirname(fileURLToPath(import.meta.url))
const reports = join(here, '..', 'reports')
const audit = JSON.parse(readFileSync(join(reports, 'static-audit.json'), 'utf-8')) as {
  routesReport: RouteRow[]
  filesReport: FileRow[]
  totals: Violations
}

/** One number per file or page that ranks how far it sits from the standard. */
export function offenceScore(v: Violations): number {
  return (
    v.arbitrary +
    v.hexColours +
    v.rawPaletteWithToken +
    v.fontSizeOffScale +
    v.weightOffScale +
    v.radiusOffScale +
    v.shadowOffScale +
    v.spacingOffScale +
    v.zIndexOffScale +
    v.motionOffRange +
    v.rawClickables +
    v.tablesWithoutTabular +
    v.colourOnlyPnl
  )
}

const flag = (on: boolean, letter: string) => (on ? letter : '.')

function routeTable(rows: RouteRow[]): string {
  const head =
    '| Route | Files | Arbitrary | Hex | Raw palette | Size off scale | Below 12px | Bold | Spacing off | Radius or shadow off | Raw clickables | Tables without tabular | Colour-only P&L | States |\n' +
    '| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |\n'
  return (
    head +
    rows
      .map((row) => {
        const v = row.violations
        const states = row.states.readsData
          ? `${flag(row.states.loading, 'L')}${flag(row.states.empty, 'E')}${flag(row.states.error, 'X')}${flag(row.states.retry, 'R')}`
          : 'static'
        return `| \`${row.path}\` | ${row.files.length} | ${v.arbitrary} | ${v.hexColours} | ${v.rawPalette} | ${v.fontSizeOffScale} | ${v.fontSizeBelowMin} | ${v.weightOffScale} | ${v.spacingOffScale} | ${v.radiusOffScale + v.shadowOffScale} | ${v.rawClickables} | ${v.tablesWithoutTabular} | ${v.colourOnlyPnl} | ${states} |`
      })
      .join('\n')
  )
}

function fileTable(rows: FileRow[]): string {
  const head =
    '| File | Score | Arbitrary | Hex | Raw palette | Size off scale | Spacing off | Raw clickables |\n| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |\n'
  return (
    head +
    rows
      .map((row) => {
        const v = row.violations
        return `| \`${row.file}\` | ${offenceScore(v)} | ${v.arbitrary} | ${v.hexColours} | ${v.rawPalette} | ${v.fontSizeOffScale} | ${v.spacingOffScale} | ${v.rawClickables} |`
      })
      .join('\n')
  )
}

const worstFiles = [...audit.filesReport]
  .sort((a, b) => offenceScore(b.violations) - offenceScore(a.violations))
  .slice(0, 25)
const worstRoutes = [...audit.routesReport]
  .filter(
    (row, index, rows) => rows.findIndex((other) => other.component === row.component) === index
  )
  .sort((a, b) => offenceScore(b.violations) - offenceScore(a.violations))
  .slice(0, 15)

const markdown = [
  '## Per page',
  routeTable(audit.routesReport),
  '## Worst pages',
  worstRoutes.map((row) => `- \`${row.path}\`: ${offenceScore(row.violations)}`).join('\n'),
  '## Worst files',
  fileTable(worstFiles),
].join('\n\n')
writeFileSync(join(reports, 'static-audit.md'), `${markdown}\n`)
process.stdout.write(`wrote ${join(reports, 'static-audit.md')}\n`)
