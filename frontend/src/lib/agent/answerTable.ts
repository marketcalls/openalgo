import type { ExtraProps } from 'react-markdown'

export type TableNode = NonNullable<ExtraProps['node']>
type TableChild = TableNode['children'][number]

/** A column's figures as they read: none, plain numbers, or a move whose sign is coloured. */
export type ColumnKind = 'text' | 'figure' | 'change'

export type CellTone = 'up' | 'down' | 'flat' | null

export interface AnswerTableModel {
  headers: string[]
  rows: string[][]
  kinds: ColumnKind[]
  /** Each header and body cell element, to the column it sits in. */
  columnOf: Map<TableNode, number>
}

/**
 * A figure as an answer writes it: 3,071.20, -0.40%, ₹ 19,23,456 Cr, +1.38x,
 * (1,250) for a loss, -2.42 pts. The unit is kept as written; only the number
 * and its sign are read.
 */
const FIGURE =
  /^\(?\s*([+\-\u2212])?\s*(?:₹|rs\.?|inr|\$)?\s*([+\-\u2212])?\s*(\d[\d,]*(?:\.\d+)?|\.\d+)\s*(?:%|x|pts?|bps|cr|crores?|lakhs?|lacs?|l|k|m|mn|bn|b|t)?\s*\)?$/i

/** Cells that stand for no value: they neither make a column a figure column nor break one. */
const BLANK = /^(?:|-|--|n\/?a|nil|null|none|\u2212)$/i

/** Headers of a column whose sign is the point: a move, a return, a profit or loss. */
const CHANGE_HEADER =
  /\b(?:chg|change|changes|return|returns|p\s*&\s*l|p\/l|pnl|gain|gains|loss|losses|diff|difference|move|growth|yoy|qoq|mom|cagr|upside|downside)\b|%\s*chg/i

/** Headers of a level or an amount set in advance, positive by nature, which a change word inside them does not make a move. */
const LEVEL_HEADER =
  /\b(?:stop[\s-]*loss(?:es)?|sl|max(?:imum)?\.?\s*(?:loss|losses|gain|gains|profit|drawdown))\b/i

const FIGURE_SHARE = 0.6

/** The number a cell writes, signed, or null when the cell is not a figure. */
export function parseFigure(text: string): number | null {
  const match = FIGURE.exec(text.trim())
  if (!match) return null
  const value = Number(match[3].replace(/,/g, ''))
  if (!Number.isFinite(value)) return null
  const negative =
    [match[1], match[2]].some((sign) => sign === '-' || sign === '\u2212') ||
    (text.trim().startsWith('(') && text.trim().endsWith(')'))
  return negative ? -value : value
}

/** A plus written before a figure marks it as a move; a minus alone is only a negative number. */
function plusSigned(text: string): boolean {
  return /^\s*\+/.test(text)
}

export function isBlank(text: string): boolean {
  return BLANK.test(text.trim())
}

function textOf(node: TableChild): string {
  if (node.type === 'text') return node.value
  if (node.type === 'element') return node.children.map(textOf).join('')
  return ''
}

/** The text a cell shows, without its markup. */
export function nodeText(node: TableNode): string {
  return textOf(node).trim()
}

function elements(node: TableNode, tag: string): TableNode[] {
  return node.children.filter(
    (child): child is TableNode => child.type === 'element' && child.tagName === tag
  )
}

function cellsOf(row: TableNode): TableNode[] {
  return row.children.filter(
    (child): child is TableNode =>
      child.type === 'element' && (child.tagName === 'th' || child.tagName === 'td')
  )
}

/** How each column reads: text, figures, or changes coloured by their sign. */
export function columnKinds(headers: readonly string[], rows: readonly string[][]): ColumnKind[] {
  return headers.map((header, column) => {
    const written = rows.map((row) => row[column] ?? '').filter((cell) => !isBlank(cell))
    if (written.length === 0) return 'text'
    const figures = written.filter((cell) => parseFigure(cell) !== null)
    if (figures.length / written.length < FIGURE_SHARE) return 'text'
    if (LEVEL_HEADER.test(header)) return 'figure'
    if (CHANGE_HEADER.test(header)) return 'change'
    return figures.some(plusSigned) ? 'change' : 'figure'
  })
}

/** The tone of one cell of a change column. */
export function cellTone(kind: ColumnKind, text: string): CellTone {
  if (kind !== 'change') return null
  const value = parseFigure(text)
  if (value === null) return null
  if (value === 0) return 'flat'
  return value > 0 ? 'up' : 'down'
}

/** The table a GFM table element holds, read once for its layout, its colours and its export. */
export function readTable(table: TableNode): AnswerTableModel {
  const columnOf = new Map<TableNode, number>()
  const read = (row: TableNode): string[] =>
    cellsOf(row).map((cell, column) => {
      columnOf.set(cell, column)
      return nodeText(cell)
    })
  const head = elements(table, 'thead').flatMap((section) => elements(section, 'tr'))
  const body = elements(table, 'tbody').flatMap((section) => elements(section, 'tr'))
  const headers = head[0] ? read(head[0]) : []
  const rows = body.map(read)
  return { headers, rows, kinds: columnKinds(headers, rows), columnOf }
}

/**
 * A cell a spreadsheet would run as a formula (`=`, `@`, or a `+` or `-` that
 * does not start a figure, after any leading spaces, tabs or line breaks), led
 * by an apostrophe so it opens as text. Security: answers carry text from web
 * pages, so an exported cell must never execute. A figure such as -0.40% or
 * +1,240.50 is kept as written.
 */
export function inertCell(cell: string): string {
  const start = cell.trimStart()
  if (/^[=@]/.test(start)) return `'${cell}`
  if (/^[+-]/.test(start) && parseFigure(start) === null && !isBlank(start)) return `'${cell}`
  return cell
}

function delimited(model: AnswerTableModel, separator: string, quote: (cell: string) => string) {
  return [model.headers, ...model.rows]
    .map((row) => row.map((cell) => quote(inertCell(cell))).join(separator))
    .join('\r\n')
}

/** The table as CSV, every cell as the answer wrote it, formulas made inert. */
export function tableCsv(model: AnswerTableModel): string {
  return delimited(model, ',', (cell) =>
    /[",\r\n]/.test(cell) ? `"${cell.replace(/"/g, '""')}"` : cell
  )
}

/** The table as tab-separated text, which a spreadsheet pastes into columns, formulas made inert. */
export function tableTsv(model: AnswerTableModel): string {
  return delimited(model, '\t', (cell) => cell.replace(/[\t\r\n]+/g, ' '))
}

export interface AnswerLink {
  url: string
  label: string
}

const MAX_SOURCES = 5
const MARKDOWN_LINK = /\[[^\]]*\]\((https?:\/\/[^\s)]+)\)/g
const BARE_LINK = /<?(https?:\/\/[^\s<>()[\]]+[^\s<>()[\].,;:!?'"])>?/g

/** The sites an answer links to, each once, in the order it first names them. */
export function answerLinks(text: string): AnswerLink[] {
  const urls = [...text.matchAll(MARKDOWN_LINK), ...text.matchAll(BARE_LINK)]
    .sort((a, b) => (a.index ?? 0) - (b.index ?? 0))
    .map((match) => match[1])
  const links: AnswerLink[] = []
  const sites = new Set<string>()
  for (const url of urls) {
    let site: string
    try {
      site = new URL(url).hostname.replace(/^www\./, '')
    } catch {
      continue
    }
    if (sites.has(site)) continue
    sites.add(site)
    links.push({ url, label: site })
    if (links.length === MAX_SOURCES) break
  }
  return links
}

const TABLE_ROW = /^[ \t]*\|.*$/gm

/**
 * The sources of one table: the sites linked between the table before it (or
 * the start of the answer) and its own last row, else every site the answer
 * links to.
 */
export function tableLinks(text: string, start: number, end: number): AnswerLink[] {
  let from = 0
  for (const row of text.slice(0, start).matchAll(TABLE_ROW)) {
    from = (row.index ?? 0) + row[0].length
  }
  const own = answerLinks(text.slice(from, end))
  return own.length > 0 ? own : answerLinks(text)
}
