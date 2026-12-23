import { toast } from 'sonner'

/** What the server says about an order: the payload of `order_notification`. */
export interface OrderNotice {
  symbol?: string
  status?: string
  message?: string
  /** A later notice with the same id takes the place of the earlier one. */
  id?: string
  /** Shown until the trader closes it, whichever alerts they have switched off. */
  stays?: boolean
  /** Sent to a browser that connects, which may have shown it before. */
  seen_before?: boolean
}

/** Orders that were placed: the payload of `order_event`. */
export interface OrderEventData {
  symbol: string
  action: string
  orderid: string
  batch_order?: boolean
  is_last_order?: boolean
  /** How many orders of a split order were placed, of `total`. */
  successful?: number
  total?: number
  /** Whoever ordered it tells the trader when fewer were placed than wanted. */
  caller_tells?: boolean
}

export type NoticeType = 'success' | 'error' | 'warning' | 'info'

const CLOSED_KEY = 'closed-order-notices'

function closedNotices(): Record<string, string> {
  try {
    return JSON.parse(sessionStorage.getItem(CLOSED_KEY) ?? '{}')
  } catch {
    return {}
  }
}

function rememberClosed(id: string, message: string | undefined) {
  try {
    sessionStorage.setItem(CLOSED_KEY, JSON.stringify({ ...closedNotices(), [id]: message }))
  } catch {
    // Without storage a closed notice shows again on the next connection.
  }
}

/** What to show for placed orders, or null when somebody else tells the trader. */
export function placedNotice(data: OrderEventData): { type: NoticeType; message: string } | null {
  const action = data.action.toUpperCase()
  if (data.total === undefined) {
    const message = `${action} Order Placed for Symbol: ${data.symbol}, Order ID: ${data.orderid}`
    return { type: action === 'BUY' ? 'success' : 'error', message }
  }
  const wentOut = data.successful === data.total
  if (!wentOut && data.caller_tells) return null
  const message = `${data.successful} of ${data.total} ${action} orders placed for ${data.symbol}`
  return { type: wentOut ? 'success' : 'error', message }
}

export function noticeType(status: string | undefined): NoticeType {
  const said = String(status ?? '').toLowerCase()
  if (said.includes('success')) return 'success'
  if (said.includes('error') || said.includes('reject')) return 'error'
  if (said.includes('pending') || said.includes('warning')) return 'warning'
  return 'info'
}

/** Whether this tab's trader has already closed this very notice. */
export function wasClosed(notice: OrderNotice, message: string): boolean {
  return !!notice.seen_before && !!notice.id && closedNotices()[notice.id] === message
}

/** Shows a notice that stays, in place of the one before it with the same id. */
export function showUntilClosed(id: string, type: NoticeType, message: string) {
  rememberClosed(id, undefined)
  toast[type](message, {
    id,
    duration: Number.POSITIVE_INFINITY,
    closeButton: true,
    onDismiss: () => rememberClosed(id, message),
  })
}

/** Shows a notice for a moment, or only takes the one before it away when `isMuted`. */
export function showInPlace(
  id: string,
  type: NoticeType,
  message: string,
  { isMuted, duration }: { isMuted: boolean; duration: number }
) {
  if (isMuted) toast.dismiss(id)
  else toast[type](message, { id, duration, onDismiss: undefined })
}

/** Takes away what is shown about one stop. The server uses the same id. */
export const clearStopNotice = (stopKey: string) => toast.dismiss(`stop-exit:${stopKey}`)
