/**
 * Pure freeze-quantity slice planning and trader-facing outcome formatting
 * shared across order entry, basket execution, chart trading, scalping, and
 * position square-off.
 */

export interface OrderSlicePlan {
  isSliced: boolean
  slices: number
  sliceQty: number
  remainder: number
  effectiveCap: number
}

export interface SlicedOrderRow {
  symbol?: string
  status?: string
  orderid?: string
  orderids?: string[]
  unsent_quantity?: number
  uncertain_quantity?: number
  uncertain_quantity_unknown?: boolean
  uncertain?: boolean
  message?: string
}

export interface SlicedOrderReply {
  status?: string
  orderid?: string
  orderids?: string[]
  sliced?: boolean
  total_quantity?: number
  unsent_quantity?: number
  uncertain_quantity?: number
  uncertain_quantity_unknown?: boolean
  message?: string
  results?: SlicedOrderRow[]
}

export interface SlicedOrderOutcome {
  kind: 'success' | 'partial' | 'error'
  orderId?: string
  orderIds: string[]
  placedQty: number
  unsentQty: number
  uncertainQty: number
  hasUncertain: boolean
  message: string
}

/**
 * Compute whole-lot slice count and per-order cap for a requested quantity.
 * Matches server-side whole-lot flooring: floor(freezeQty / lotSize) * lotSize.
 */
export function planOrderSlices(
  quantity: number,
  lotSize: number,
  freezeQty: number
): OrderSlicePlan {
  const qty = Math.max(0, Math.floor(Number.isFinite(quantity) ? quantity : 0))
  const lot = Math.max(1, Math.floor(Number.isFinite(lotSize) && lotSize > 0 ? lotSize : 1))
  const freeze = Math.max(0, Math.floor(Number.isFinite(freezeQty) ? freezeQty : 0))
  const effectiveCap = freeze > 0 ? Math.floor(freeze / lot) * lot : 0

  if (qty <= 0) {
    return { isSliced: false, slices: 0, sliceQty: 0, remainder: 0, effectiveCap }
  }

  if (effectiveCap <= 0 || qty <= effectiveCap) {
    return { isSliced: false, slices: 1, sliceQty: qty, remainder: 0, effectiveCap }
  }

  const full = Math.floor(qty / effectiveCap)
  const remainder = qty % effectiveCap
  const slices = full + (remainder > 0 ? 1 : 0)
  return {
    isSliced: slices > 1,
    slices,
    sliceQty: effectiveCap,
    remainder,
    effectiveCap,
  }
}

function collectOrderIds(res: SlicedOrderReply): string[] {
  if (Array.isArray(res.orderids) && res.orderids.length > 0) {
    return res.orderids.filter(Boolean).map(String)
  }
  if (res.orderid) return [String(res.orderid)]
  if (Array.isArray(res.results)) {
    const ids: string[] = []
    for (const row of res.results) {
      if (Array.isArray(row.orderids) && row.orderids.length > 0) {
        for (const id of row.orderids) {
          if (id) ids.push(String(id))
        }
      } else if ((row.status === 'success' || row.status === 'partial') && row.orderid) {
        ids.push(String(row.orderid))
      }
    }
    return ids
  }
  return []
}

function sumRowField(
  rows: readonly SlicedOrderRow[] | undefined,
  field: 'unsent_quantity' | 'uncertain_quantity'
): number {
  if (!Array.isArray(rows)) return 0
  let total = 0
  for (const row of rows) {
    const value = Number(row[field])
    if (Number.isFinite(value) && value > 0) total += value
  }
  return total
}

function formatIdsBrief(ids: string[]): string {
  if (ids.length <= 3) return ids.join(', ')
  return `${ids.slice(0, 3).join(', ')} and ${ids.length - 3} more`
}

function hasUncertainState(res: SlicedOrderReply, uncertainQty: number): boolean {
  return (
    uncertainQty > 0 ||
    Boolean(res.uncertain_quantity_unknown) ||
    Boolean(
      res.results?.some(
        (r) =>
          Boolean(r.uncertain) ||
          (Number(r.uncertain_quantity) || 0) > 0 ||
          Boolean(r.uncertain_quantity_unknown)
      )
    )
  )
}

/**
 * Pull a partial or uncertain sliced-order body out of a rejected HTTP error so
 * callers can still show the cause and Order Book check instruction.
 */
export function extractSlicedErrorReply(error: unknown): SlicedOrderReply | null {
  if (!error || typeof error !== 'object') return null
  const data = (error as { response?: { data?: unknown } }).response?.data
  if (!data || typeof data !== 'object') return null
  const reply = data as SlicedOrderReply
  const uncertainQty =
    reply.uncertain_quantity !== undefined
      ? Math.max(0, Number(reply.uncertain_quantity) || 0)
      : sumRowField(reply.results, 'uncertain_quantity')
  if (reply.status === 'partial' || hasUncertainState(reply, uncertainQty)) {
    return reply
  }
  return null
}

/**
 * Plain-English cause and next-action summary for single, sliced, partial, or
 * failed order replies. Never includes status codes or protocol jargon.
 */
export function formatSlicedOrderOutcome(
  res: SlicedOrderReply,
  requestedQty?: number
): SlicedOrderOutcome {
  const orderIds = collectOrderIds(res)
  const orderId = orderIds[0]
  const unsentQty =
    res.unsent_quantity !== undefined
      ? Math.max(0, Number(res.unsent_quantity) || 0)
      : sumRowField(res.results, 'unsent_quantity')
  const uncertainQty =
    res.uncertain_quantity !== undefined
      ? Math.max(0, Number(res.uncertain_quantity) || 0)
      : sumRowField(res.results, 'uncertain_quantity')
  const hasUncertain = hasUncertainState(res, uncertainQty)
  const totalQty = Math.max(0, Number(requestedQty ?? res.total_quantity) || 0)
  const placedQty = totalQty > 0 ? Math.max(0, totalQty - unsentQty - uncertainQty) : 0

  if (res.status === 'success') {
    const message =
      orderIds.length > 1
        ? `Order placed in ${orderIds.length} slices (${formatIdsBrief(orderIds)}).`
        : orderId
          ? `Order placed (${orderId}).`
          : res.message || 'Order placed.'
    return {
      kind: 'success',
      orderId,
      orderIds,
      placedQty: totalQty,
      unsentQty: 0,
      uncertainQty: 0,
      hasUncertain: false,
      message,
    }
  }

  if (res.status === 'partial') {
    const qtyNote = placedQty > 0 ? ` (${placedQty} qty)` : ''
    const unsentClause = unsentQty > 0 ? ` and ${unsentQty} qty was not sent` : ''
    let message: string
    if (hasUncertain) {
      if (orderIds.length > 0) {
        const placedLead = `${orderIds.length} ${orderIds.length === 1 ? 'slice' : 'slices'} placed`
        const uncertainClause =
          uncertainQty > 0
            ? `${uncertainQty} qty had no reply from the broker`
            : 'one or more slices had no reply from the broker'
        message = `${placedLead}${qtyNote}; ${uncertainClause}${unsentClause}. Check the Order Book before placing again.`
      } else {
        const uncertainLead =
          uncertainQty > 0
            ? `${uncertainQty} qty had no reply from the broker`
            : 'One or more slices had no reply from the broker'
        message = `${uncertainLead}${unsentClause}. Check the Order Book before placing again.`
      }
    } else {
      const placedLead =
        orderIds.length > 0
          ? `${orderIds.length} ${orderIds.length === 1 ? 'slice' : 'slices'} placed`
          : 'Order placed in part'
      message = `${placedLead}${qtyNote}${
        unsentQty > 0 ? `; ${unsentQty} qty was not sent` : ''
      }. Check the Order Book and place only the remaining quantity.`
    }
    return {
      kind: 'partial',
      orderId,
      orderIds,
      placedQty,
      unsentQty,
      uncertainQty,
      hasUncertain,
      message,
    }
  }

  const message = hasUncertain
    ? `${uncertainQty > 0 ? `${uncertainQty} qty` : 'The order'} had no reply from the broker${
        unsentQty > 0 ? ` and ${unsentQty} qty was not sent` : ''
      }. Check the Order Book before placing again.`
    : res.message || 'Order could not be placed. Check the order details and try again.'

  return {
    kind: 'error',
    orderId,
    orderIds,
    placedQty: 0,
    unsentQty,
    uncertainQty,
    hasUncertain,
    message,
  }
}
