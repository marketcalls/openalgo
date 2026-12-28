import { asNumber, nonZero } from '@/components/agent/viz/spec'
import { keyedRows } from '@/lib/rowKeys'
import type { BookMode, Position, StrategyLeg, UndecidedLeg } from '@/types/trading'

/*
 * A broker reports one net position per contract. The strategy book says what each strategy bought
 * and sold in it. This puts the two together: the broker's quantity is always the whole, and a
 * figure that would be a guess is null.
 */

export const MANUAL = 'manual'
export const UNCONFIRMED = 'unconfirmed'
const STRATEGY = 'strategy:'
const PAGE = 'page:'
const IN_ORDER = [STRATEGY, PAGE, MANUAL, UNCONFIRMED]

/** A strategy as a filter or a group keeps it, apart from Manual even when it is called "manual". */
export const strategyHolder = (name: string) => `${STRATEGY}${name}`

/** The page of OpenAlgo an order was placed from, as a filter or a group keeps it. */
export const pageHolder = (name: string) => `${PAGE}${name}`

const NAMES: Record<string, string> = { [MANUAL]: 'Manual', [UNCONFIRMED]: 'Not confirmed' }

/** What a person reads for a holder. */
export const holderName = (holder: string) => NAMES[holder] ?? holder.slice(holder.indexOf(':') + 1)

/** Strategies by name, then OpenAlgo's pages by name, then Manual, then Not confirmed. */
export function compareHolders(a: string, b: string): number {
  const rank = (holder: string) => IN_ORDER.findIndex((kind) => holder.startsWith(kind))
  return rank(a) - rank(b) || a.localeCompare(b)
}

const isStrategy = ({ holder }: Share) => holder.startsWith(STRATEGY)

export interface Part {
  holder: string
  /** Signed. 0 for a holder that traded the contract today and holds none of it now. */
  quantity: number
}

/** One holder's part of a contract. */
export interface Share extends Part {
  averagePrice: number | null
  pnl: number | null
  /** Set when `holder` names several pages together: each of them, with what it holds of its own. */
  pages?: Part[]
}

const namedIn = (share: Share): Part[] => share.pages ?? [share]

/** The holders a filter finds a share by. */
export const choicesOf = (share: Share) => namedIn(share).map(({ holder }) => holder)

export interface ContractSplit {
  /** The broker's line the shares are priced from. */
  line: Position
  /** The broker's quantity, which the shares add up to. */
  quantity: number
  /** Who holds a part of it now. Empty when the position is closed and no holders cancel out. */
  shares: Share[]
  /** Who traded a closed position, or has booked a P&L today in an open one and left it. */
  left: Share[]
  /** Whose order here OpenAlgo has not seen fill: strategies and its own pages. */
  unconfirmedBy: string[]
  /** Strategies that held this contract before Live and Sandbox were kept apart. */
  undecidedBy: string[]
}

/** The strategies' side, and the quantities the broker reported when it was asked for. */
export interface ReadStrategies {
  mode: BookMode
  legs: StrategyLeg[]
  undecided: UndecidedLeg[]
  quantities: Map<string, number>
}

type Contract = Pick<StrategyLeg, 'symbol' | 'exchange' | 'product'>

export function contractKey({ symbol, exchange, product }: Contract, mode: BookMode): string {
  // Delta Exchange and CoinDCX take an order's product but report every futures position as NRML.
  const reported = exchange === 'CRYPTO' && mode === 'live' ? '' : product
  return `${exchange}:${symbol}:${reported}`
}

/** Clears what binary fractions leave behind (0.1 + 0.2), at the eight decimals crypto trades in. */
const tidy = (quantity: number) => Number(quantity.toFixed(8))

const sum = (values: number[]) => values.reduce((total, value) => total + value, 0)

/** A total, or null when any part of it is not known. */
export function knownTotal(values: Array<number | null>): number | null {
  let total = 0
  for (const value of values) {
    if (value === null) return null
    total += value
  }
  return total
}

function groupBy<T>(items: readonly T[], keyOf: (item: T) => string): Map<string, T[]> {
  const groups = new Map<string, T[]>()
  for (const item of items) {
    const group = groups.get(keyOf(item))
    if (group) group.push(item)
    else groups.set(keyOf(item), [item])
  }
  return groups
}

const heldBy = (legs: StrategyLeg[]) => tidy(sum(legs.map((leg) => asNumber(leg.quantity) ?? 0)))

const quantityOf = (parts: Part[]) => tidy(sum(parts.map((part) => part.quantity)))

const uniqueNames = (legs: Array<{ name: string }>) => [...new Set(legs.map((leg) => leg.name))]

/** One holder's legs as one share, at the live price of the broker's line. */
function shareOf(holder: string, legs: StrategyLeg[], line: Position): Share {
  const quantity = heldBy(legs)
  const open = legs
    .map((leg) => ({
      quantity: asNumber(leg.quantity) ?? 0,
      price: nonZero(leg.average_price) ?? null,
    }))
    .filter((leg) => leg.quantity !== 0)
  const cost = knownTotal(open.map((leg) => leg.price && leg.price * leg.quantity))
  const realized = knownTotal(legs.map((leg) => asNumber(leg.today_realized_pnl)))
  const oneWay = open.every((leg) => leg.quantity > 0 === quantity > 0)
  // Legs that cancel out have made what they made, whatever the price is now.
  const value = quantity === 0 ? 0 : (nonZero(line.ltp) ?? null)

  return {
    holder,
    quantity,
    averagePrice: quantity !== 0 && cost !== null && oneWay ? cost / quantity : null,
    pnl:
      cost === null || value === null || realized === null
        ? null
        : (quantity * value - cost + realized) * (nonZero(line.lot_size) ?? 1),
  }
}

const unknownShare = (holder: string, quantity: number): Share => ({
  holder,
  quantity,
  averagePrice: null,
  pnl: null,
})

/** A holder that has nothing left. What it made is not known when others closed its part. */
const asLeft = (share: Share) => (share.quantity === 0 ? share : unknownShare(share.holder, 0))

/** `figures` under the name of the page they are from, or of several together. */
function namedAfter(pages: Part[], { quantity, averagePrice, pnl }: Share): Share {
  const figures = { quantity, averagePrice, pnl }
  if (pages.length === 1) return { holder: pages[0].holder, ...figures }
  const names = pages.map((page) => holderName(page.holder)).join(' + ')
  return { holder: pageHolder(names), ...figures, pages }
}

/** Pages with nothing left, as one share that names them all. */
const pagesLeft = (pages: Share[], figures: Share) =>
  namedAfter(
    pages.map(({ holder }) => ({ holder, quantity: 0 })),
    figures
  )

const isSamePnl = (a: number | null, b: number | null) =>
  a === null || b === null ? a === b : Math.abs(a - b) < 0.005

/**
 * The part of a contract that is no strategy's. It is one holder, because a trader buys from one
 * page and sells from another, today or days apart, and no page then knows what was made. Pages
 * that only added to it are listed apart, as long as that changes no figure.
 *
 * @param pages - What each page of OpenAlgo has in the strategy book.
 * @param together - The same as one share.
 * @param rest - What the broker has beyond the strategies.
 * @param unexplained - Whose the part is that the pages do not add up to.
 * @param brokerPnl - The broker's P&L, when no strategy has a part in it.
 */
function byHandShares(
  pages: Share[],
  together: Share | null,
  rest: number,
  unexplained: string,
  brokerPnl: number | null
): Share[] {
  const total = quantityOf(pages)
  const whole = together && total === rest ? together : unknownShare(unexplained, rest)
  if (rest === 0) return [pages.length > 0 ? pagesLeft(pages, whole) : whole]

  const parts = total === 0 ? [] : pages.filter((share) => share.quantity !== 0)
  const isPriced = parts.every((share) => share.averagePrice !== null)
  if (total !== rest) parts.push(unknownShare(unexplained, tidy(rest - total)))
  const holding = parts.filter((share) => share.quantity > 0 === rest > 0)
  const pnl = knownTotal(parts.map((share) => share.pnl))
  const canStandApart =
    isPriced && holding.length === parts.length && isSamePnl(pnl, brokerPnl ?? whole.pnl)
  return canStandApart
    ? parts
    : [
        namedAfter(
          holding.map(({ holder, quantity }) => ({ holder, quantity })),
          whole
        ),
      ]
}

/**
 * Who holds what in one contract.
 *
 * @param lines - The broker's lines for the contract. A broker may repeat one; they add up.
 * @param legs - What the strategy book has for it, orders from OpenAlgo's own pages included.
 * @param undecided - Its open legs from before Live and Sandbox were kept apart.
 */
export function splitContract(
  lines: Position[],
  legs: StrategyLeg[],
  undecided: UndecidedLeg[]
): ContractSplit {
  const line = lines.find((each) => asNumber(each.quantity)) ?? lines[0]
  const quantity = tidy(sum(lines.map((each) => asNumber(each.quantity) ?? 0)))
  const closed = lines.every((each) => !asNumber(each.quantity))

  const known = (leg: StrategyLeg) => leg.confirmed && asNumber(leg.quantity) !== null
  const unseen = legs.filter((leg) => !known(leg))
  const unconfirmedBy = uniqueNames(unseen)
  const undecidedBy = uniqueNames(undecided)
  const mayBeAStrategys = undecidedBy.length > 0 || unseen.some((leg) => !leg.manual)
  const unexplained = unconfirmedBy.length + undecidedBy.length > 0 ? UNCONFIRMED : MANUAL

  const sharesOf = (own: StrategyLeg[], holderOf: (name: string) => string) =>
    [...groupBy(own, (leg) => holderOf(leg.name))]
      .map(([holder, its]) => shareOf(holder, its, line))
      .sort((a, b) => compareHolders(a.holder, b.holder))
  const strategies = sharesOf(
    legs.filter((leg) => !leg.manual && known(leg)),
    strategyHolder
  )
  const fromPages = legs.filter((leg) => leg.manual && known(leg))
  const pages = sharesOf(fromPages, pageHolder)
  const together = pages.length > 0 ? shareOf(MANUAL, fromPages, line) : null
  const split = { line, quantity, unconfirmedBy, undecidedBy }

  const shares = strategies.filter((share) => share.quantity !== 0)
  const rest = tidy(quantity - quantityOf(shares))
  const pagesAreRest = !mayBeAStrategys && together?.quantity === rest
  const cancelOut = shares.length > 0 && (rest === 0 || pagesAreRest)

  if (closed && !cancelOut) {
    const traded = strategies.map(asLeft)
    if (together) traded.push(pagesLeft(pages, asLeft(together)))
    return {
      ...split,
      shares: [],
      left: traded.length > 0 ? traded : [unknownShare(unexplained, 0)],
    }
  }

  const left = strategies.filter((share) => share.quantity === 0 && share.pnl !== 0)
  const hasRest = rest !== 0 || shares.length === 0
  if (hasRest && !mayBeAStrategys) {
    const isAlone = shares.length === 0 && left.length === 0
    const brokerPnl = isAlone ? sum(lines.map((each) => asNumber(each.pnl) ?? 0)) : null
    shares.push(...byHandShares(pages, together, rest, unexplained, brokerPnl))
  } else {
    if (hasRest) shares.push(unknownShare(UNCONFIRMED, rest))
    if (together?.quantity === 0 && together.pnl !== 0) left.push(pagesLeft(pages, together))
  }
  return { ...split, shares, left }
}

/** The broker's quantity per contract. */
export function contractQuantities(positions: Position[], mode: BookMode): Map<string, number> {
  return new Map(
    [...groupBy(positions, (position) => contractKey(position, mode))].map(([key, lines]) => [
      key,
      tidy(sum(lines.map((line) => asNumber(line.quantity) ?? 0))),
    ])
  )
}

/**
 * The split of every position, by contract. A contract whose quantity has changed since the
 * strategies were read is left out, because its shares would be the old ones against a new whole.
 */
export function splitPositions(
  positions: Position[],
  { mode, legs, undecided, quantities }: ReadStrategies
): Map<string, ContractSplit> {
  const legsOf = groupBy(legs, (leg) => contractKey(leg, mode))
  const undecidedOf = groupBy(undecided, (leg) => contractKey(leg, mode))
  const now = contractQuantities(positions, mode)
  const splits = new Map<string, ContractSplit>()
  for (const [key, lines] of groupBy(positions, (position) => contractKey(position, mode))) {
    if (now.get(key) !== quantities.get(key)) continue
    splits.set(key, splitContract(lines, legsOf.get(key) ?? [], undecidedOf.get(key) ?? []))
  }
  return splits
}

/** One row of the book: the broker's whole position, or one holder's part of it. */
export interface PositionRow {
  /** The broker's line. Close acts on the whole of its contract. */
  position: Position
  /** Null until the strategies of this contract are read. */
  split: ContractSplit | null
  /** Whose part the row is, or null for the whole position. */
  holder: string | null
  /** The holders a filter finds the row by: more than one when it is several pages' together. */
  choices: string[]
  quantity: Position['quantity']
  averagePrice: number | null
  pnl: number | null
  pnlPercent: number | null
}

function brokerPnlPercent(position: Position): number {
  if (position.pnlpercent !== undefined && position.pnlpercent !== null) {
    return Number(position.pnlpercent) || 0
  }
  const investment = Math.abs(
    (Number(position.average_price) || 0) * (Number(position.quantity) || 0)
  )
  // A closed position no longer says what it cost, so its percentage reads 0 as brokers show it.
  return investment > 0 ? ((Number(position.pnl) || 0) / investment) * 100 : 0
}

function sharePercent(quantity: number, cost: number, pnl: number | null): number | null {
  if (pnl === null) return null
  if (quantity === 0) return 0
  return cost === 0 ? null : (pnl / cost) * 100
}

function wholeRow(
  position: Position,
  split: ContractSplit | null,
  share: Share | null
): PositionRow {
  return {
    position,
    split,
    holder: share?.holder ?? null,
    choices: share ? choicesOf(share) : [],
    quantity: position.quantity,
    averagePrice: position.average_price,
    pnl: position.pnl,
    pnlPercent: brokerPnlPercent(position),
  }
}

/** One row per line the broker reports, with its own figures. */
export function brokerRows(
  positions: Position[],
  splitOf: (position: Position) => ContractSplit | null
): PositionRow[] {
  return positions.map((position) => wholeRow(position, splitOf(position), null))
}

/**
 * One row per share. A contract only one holder has traded keeps the broker's own lines and
 * figures, and one whose strategies are not read yet stays whole, with no holder.
 */
export function shareRows(
  positions: Position[],
  splitOf: (position: Position) => ContractSplit | null
): PositionRow[] {
  const drawn = new Set<ContractSplit>()
  return positions.flatMap((position): PositionRow[] => {
    const split = splitOf(position)
    if (!split) return [wholeRow(position, null, null)]
    const parts = [...split.shares, ...split.left]
    if (parts.length === 1) return [wholeRow(position, split, parts[0])]
    if (drawn.has(split)) return []
    drawn.add(split)
    return parts.map((share) => {
      const { holder, quantity, averagePrice, pnl } = share
      const cost = Math.abs((averagePrice ?? 0) * quantity) * (nonZero(position.lot_size) ?? 1)
      return {
        position: split.line,
        split,
        holder,
        choices: choicesOf(share),
        quantity,
        averagePrice,
        pnl,
        pnlPercent: sharePercent(quantity, cost, pnl),
      }
    })
  })
}

/** Rows with a key each: the broker's line, and whose part of it the row is. */
export function keyedPositions(rows: PositionRow[]) {
  return keyedRows(rows, ({ position, holder }) => {
    const line = `${position.exchange}:${position.symbol}:${position.product}`
    return holder === null ? line : `${line}|${holder}`
  })
}

/**
 * The holders of a position as a list shows them: who holds it, or who traded it when it is closed.
 * Pages that make up a share are listed each with its own part, and as one when they do not add up
 * to it, because another page sold some of theirs.
 */
export function namedHolders({ shares, left }: ContractSplit): Part[] {
  return (shares.length > 0 ? shares : left).flatMap((share) => {
    const named = namedIn(share)
    return quantityOf(named) === share.quantity ? named : [share]
  })
}

const NOT_EXPLAINED = 'Not known: no recorded order explains all of it'

/** Why a row has no average price, P&L or percent. */
export function whyNoFigure({ position, quantity, averagePrice, pnl }: PositionRow): string {
  if (pnl !== null) {
    return quantity === 0
      ? 'Nothing of it is held now'
      : 'Its orders both bought and sold, so it has no single average price'
  }
  return averagePrice !== null && !nonZero(position.ltp)
    ? 'The last price is not known'
    : NOT_EXPLAINED
}

/** Why the rows have no total P&L, or no percent of it. */
export function whyNoTotal(rows: PositionRow[]): string {
  const row =
    rows.find((each) => each.pnl === null) ??
    rows.find((each) => each.averagePrice === null && each.quantity !== 0)
  return row ? whyNoFigure(row) : NOT_EXPLAINED
}

/** Why a part of a position is nobody's for certain. */
export function whyNotConfirmed({ unconfirmedBy, undecidedBy }: ContractSplit): string {
  const reasons = []
  if (unconfirmedBy.length > 0) {
    reasons.push(
      `${unconfirmedBy.join(', ')} sent an order here and OpenAlgo has not seen whether it filled. This part may come from that order or from another one, in OpenAlgo or in the broker's own app.`
    )
  }
  if (undecidedBy.length > 0) {
    reasons.push(
      `This part may be what ${undecidedBy.join(', ')} held before OpenAlgo kept Live and Sandbox apart. Answer the notice above the positions to settle it.`
    )
  }
  return reasons.join(' ')
}

/** The name of a Close button, which tells the shares of one position apart. */
export function closeLabel({ position, split, holder }: PositionRow, isCrypto: boolean): string {
  const { symbol, exchange, product } = position
  if (!holder || split?.shares.length === 1) return `Close ${symbol} position`
  const contract = isCrypto ? exchange : `${exchange}, ${product}`
  return `Close ${symbol} position (${contract}), ${holderName(holder)} share`
}

/**
 * Whether more than one holder had a part of a position when the strategies were read, so that Close
 * ends another's part too. It still says so while a changed quantity waits to be split again. What
 * is no strategy's is the trader's own, from however many pages, and counts as one.
 */
export function isShared(position: Position, read: ReadStrategies): boolean {
  const key = contractKey(position, read.mode)
  const isOfIt = (leg: Contract) => contractKey(leg, read.mode) === key
  const asRead = { ...position, quantity: read.quantities.get(key) ?? 0 }
  const split = splitContract([asRead], read.legs.filter(isOfIt), read.undecided.filter(isOfIt))
  const strategies = split.shares.filter(isStrategy).length
  return strategies > 1 || (strategies === 1 && split.shares.length > 1)
}
