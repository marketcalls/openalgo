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
