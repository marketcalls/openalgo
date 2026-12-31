import { useMemo } from 'react'
import type { QuotesData } from '@/api/trading'
import {
  brokerRows,
  type ContractSplit,
  choicesOf,
  compareHolders,
  contractKey,
  contractSize,
  holderName,
  knownTotal,
  MANUAL,
  type PositionRow,
  shareRows,
  splitPositions,
  UNCONFIRMED,
} from '@/lib/positionStrategies'
import type { Position } from '@/types/trading'
import type { FilterState, GroupingType } from './PositionSettingsDialog'
import type { StrategiesState } from './usePositionStrategies'

export type SortColumn = 0 | 3 | 4 | 6 | 7 | null
export type SortDirection = 'asc' | 'desc'

export interface PositionGroup {
  key: string
  name: string
  rows: PositionRow[]
  /** Null when the P&L of a row in it is not known. */
  totalPnl: number | null
  pnlPercent: number | null
}

// The group of a contract whose strategies are still being read. No holder is written like it.
const UNREAD = 'unread'

function parseSymbol(symbol: string, exchange: string) {
  if (exchange === 'NSE' || exchange === 'BSE') {
    return { underlying: symbol, expiry: null, strike: null, optionType: null }
  }

  const futMatch = symbol.match(/^(.+?)(\d{1,2}[A-Z]{3}\d{2})FUT$/i)
  if (futMatch) {
    return { underlying: futMatch[1], expiry: futMatch[2], strike: null, optionType: 'FUT' }
  }

  const optMatch = symbol.match(/^(.+?)(\d{1,2}[A-Z]{3}\d{2})(\d+\.?\d*)(CE|PE)$/i)
  if (optMatch) {
    return {
      underlying: optMatch[1],
      expiry: optMatch[2],
      strike: optMatch[3],
      optionType: optMatch[4],
    }
  }

  return { underlying: symbol, expiry: null, strike: null, optionType: null }
}

function groupKeyOf({ position, holder }: PositionRow, grouping: GroupingType): string {
  if (grouping === 'strategy') return holder ?? UNREAD

  const { symbol, exchange, product } = position
  if (exchange === 'NSE' || exchange === 'BSE') {
    if (product === 'CNC') return 'Equity (Delivery)'
    if (product === 'MIS') return 'Equity (Intraday)'
  }

  const parsed = parseSymbol(symbol, exchange)
  return grouping === 'underlying_expiry' && parsed.expiry
    ? `${parsed.underlying} - ${parsed.expiry}`
    : parsed.underlying
}

function compareGroups(a: string, b: string, grouping: GroupingType): number {
  if (grouping === 'strategy') {
    return Number(a === UNREAD) - Number(b === UNREAD) || compareHolders(a, b)
  }
  if (a.startsWith('Equity') && !b.startsWith('Equity')) return -1
  if (!a.startsWith('Equity') && b.startsWith('Equity')) return 1
  return a.localeCompare(b)
}

function groupName(key: string, grouping: GroupingType): string {
  if (grouping !== 'strategy') return key
  return key === UNREAD ? 'Reading the strategy' : holderName(key)
}

/** The sum of the rows' P&L, or null when one of them is not known. */
const totalOf = (rows: PositionRow[]) =>
  knownTotal(rows.map((row) => (row.pnl === null ? null : row.pnl || 0)))

function groupOf(key: string, rows: PositionRow[], grouping: GroupingType): PositionGroup {
  const totalPnl = totalOf(rows)
  const invested = knownTotal(
    rows.map(({ position, quantity, averagePrice }) => {
      const size = Math.abs(quantity || 0)
      if (size === 0) return 0
      const contract = contractSize(position)
      if (averagePrice === null || contract === null) return null
      return (averagePrice || 0) * size * contract
    })
  )
  let pnlPercent: number | null = null
  if (totalPnl !== null && invested !== null) {
    pnlPercent = invested > 0 ? (totalPnl / invested) * 100 : 0
  }
  return { key, name: groupName(key, grouping), rows, totalPnl, pnlPercent }
}

function sortValue(row: PositionRow, column: SortColumn): string | number | null {
  if (column === 0) return row.position.symbol
  if (column === 3) return Number(row.quantity) || 0
  if (column === 4) return row.averagePrice
  if (column === 6) return row.pnl
  return row.pnlPercent
}

/** The rows in the chosen order. A figure that is not known goes last either way. */
function sortRows(rows: PositionRow[], column: SortColumn, direction: SortDirection) {
  if (column === null) return rows
  return [...rows].sort((a, b) => {
    const aVal = sortValue(a, column)
    const bVal = sortValue(b, column)
    if (aVal === null || bVal === null) return Number(aVal === null) - Number(bVal === null)
    const order = typeof aVal === 'string' ? aVal.localeCompare(String(bVal)) : aVal - Number(bVal)
    return direction === 'asc' ? order : -order
  })
}

/** Whether a quantity is on a side the Direction filter lets through. Both chosen let all through. */
function isOnSide(quantity: Position['quantity'], direction: string[]): boolean {
  if (direction.length !== 1) return true
  return direction[0] === 'LONG' ? quantity > 0 : quantity < 0
}

export const isOpen = (quantity: Position['quantity']) => (Number(quantity) || 0) !== 0

/** A share that others cancel out is open, with nothing at the broker to close. */
export const canClose = ({ quantity, position }: PositionRow) =>
  isOpen(quantity) && isOpen(position.quantity)

/**
 * The rows, groups and counts of the Positions page.
 *
 * Until the strategies are read every row is a whole position, and a grouping or a filter by
 * strategy waits, so no position is missing from the page because of them. Grouping by strategy
 * only arranges the positions the other filters let through, so their direction, the counts and
 * the total stay the broker's. A strategy filter picks shares, and those have a direction, a
 * count and a total of their own.
 */
export function usePositionRows({
  positions,
  quotes,
  strategies,
  grouping: chosenGrouping,
  filters,
  sortColumn,
  sortDirection,
}: {
  /** The broker's positions with their live figures. */
  positions: Position[]
  /** The latest quotes by `exchange:symbol`. */
  quotes: ReadonlyMap<string, QuotesData>
  strategies: StrategiesState
  grouping: GroupingType
  filters: FilterState
  sortColumn: SortColumn
  sortDirection: SortDirection
}) {
  const read = strategies.state === 'ready' ? strategies : null
  const byHolder = read !== null && filters.strategy.length > 0
  const grouping = chosenGrouping === 'strategy' && !read ? 'none' : chosenGrouping

  const book = useMemo(() => {
    // A closed line keeps the price it closed at, which would misprice shares that cancel out.
    const priced = positions.map((position) =>
      isOpen(position.quantity)
        ? position
        : { ...position, ltp: quotes.get(`${position.exchange}:${position.symbol}`)?.ltp }
    )
    const splits = read ? splitPositions(priced, read) : new Map<string, ContractSplit>()
    const splitOf = (position: Position) =>
      (read && splits.get(contractKey(position, read.mode))) ?? null
    const whole = brokerRows(positions, splitOf)
    const all = byHolder || grouping === 'strategy' ? shareRows(positions, splitOf) : whole

    const isChosen = ({ holder, choices }: PositionRow) =>
      !byHolder || holder === null || choices.some((each) => filters.strategy.includes(each))
    const passesOthers = ({ position, quantity }: PositionRow) => {
      if (filters.product.length > 0 && !filters.product.includes(position.product)) return false
      if (filters.exchange.length > 0 && !filters.exchange.includes(position.exchange)) return false
      return isOnSide(byHolder ? quantity : position.quantity, filters.direction)
    }
    const isShown = (row: PositionRow) => isChosen(row) && passesOthers(row)
    const rows = all.filter(isShown)

    const counted = byHolder ? rows : whole.filter(isShown)
    const long = counted.filter((row) => (row.quantity || 0) > 0).length
    const short = counted.filter((row) => (row.quantity || 0) < 0).length
    // A position not split yet may hold more than the chosen strategies do.
    const unsplit = byHolder && rows.some((row) => row.holder === null)

    const choices = [...splits.values()].flatMap((split) =>
      [...split.shares, ...split.left].flatMap(choicesOf)
    )
    return {
      splitOf,
      rows,
      stats: {
        // Only count positions with non-zero quantity as "open"
        total: long + short,
        long,
        short,
        totalPnl: unsplit ? null : totalOf(counted),
      },
      /** Everything Close All closes, whatever the filters show. */
      openPositions: positions.filter((position) => isOpen(position.quantity)),
      /** How many of those the filters hide, in whole or in part. */
      hiddenPositions: new Set(
        all.filter((row) => canClose(row) && !isShown(row)).map((row) => row.position)
      ).size,
      /** How many positions the Strategy filter alone hides because nobody is confirmed to hold them. */
      hiddenUnconfirmed: new Set(
        all
          .filter((row) => row.choices.includes(UNCONFIRMED) && !isChosen(row) && passesOthers(row))
          .map((row) => row.split)
      ).size,
      /** The Strategy filter's choices. A chosen one stays, so it can be switched off. */
      holders: [...new Set([...choices, ...filters.strategy, MANUAL, UNCONFIRMED])].sort(
        compareHolders
      ),
    }
  }, [positions, quotes, read, byHolder, grouping, filters])

  const groups = useMemo(() => {
    const sorted = sortRows(book.rows, sortColumn, sortDirection)
    if (grouping === 'none') return [groupOf('_all', sorted, grouping)]

    const byKey = new Map<string, PositionRow[]>()
    for (const row of sorted) {
      const key = groupKeyOf(row, grouping)
      const group = byKey.get(key)
      if (group) group.push(row)
      else byKey.set(key, [row])
    }
    return [...byKey]
      .sort(([a], [b]) => compareGroups(a, b, grouping))
      .map(([key, rows]) => groupOf(key, rows, grouping))
  }, [book.rows, grouping, sortColumn, sortDirection])

  return { ...book, groups, grouped: grouping !== 'none' }
}
