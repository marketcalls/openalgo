import { CircleAlert, Power, RefreshCcw, Send } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'

import { whatsappApi } from '@/api/whatsapp'
import { useSocketContext } from '@/components/socket/SocketProvider'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Spinner } from '@/components/ui/page-loader'
import { Textarea } from '@/components/ui/textarea'
import { cn } from '@/lib/utils'
import type {
  WhatsAppConfigBundle,
  WhatsAppPairCodeEvent,
  WhatsAppPairedEvent,
  WhatsAppPairState,
  WhatsAppQrEvent,
  WhatsAppStatusEvent,
} from '@/types/whatsapp'
import { showToast } from '@/utils/toast'

/** A hairline that turns dashed in Analyzer. */
const RULE = '[--tw-border-style:var(--rule-style)]'

/**
 * The page reaches the frame's edges so its panels tile on hairlines (decision 9): the
 * margins undo the frame's padding, and the height keeps the column rule running to the
 * status strip.
 */
const PAGE =
  '-mx-3 -mt-3 flex min-h-[calc(100%+0.75rem)] flex-col md:-mb-3 md:min-h-[calc(100%+1.5rem)] xl:-m-4 xl:min-h-[calc(100%+2rem)]'

/** The status column beside the QR or the message form: 360 on a tablet, 400 from 1280. */
const COLUMNS =
  'grid flex-1 content-start md:grid-cols-[360px_minmax(0,1fr)] md:content-stretch xl:grid-cols-[400px_minmax(0,1fr)]'

/** A strip for a sentence the server sent about a fault. */
const FAULT =
  'flex items-start gap-2 rounded-md border border-destructive/40 bg-loss-soft p-3 text-sm leading-5 text-foreground'

/** Every control reaches 44 on a phone. */
const TOUCH = 'max-md:h-11 max-md:px-[15px] max-md:text-sm'

/** A command set in running text. */
const CODE = 'font-mono text-xs text-foreground'

/**
 * Single-user WhatsApp bot page. The paired device is the operator; once
 * the QR is scanned the bot auto-starts and is implicitly "connected" — no
 * separate start/stop UX. The only lifecycle action exposed is Disconnect,
 * which wipes the encrypted session blob and stops the bot.
 *
 * The QR rotates ~every 30 seconds while pairing. Each `whatsapp_qr`
 * SocketIO event carries a fresh data URL which we drop straight into
 * state so the <img> re-renders automatically.
 */
export default function WhatsAppIndex() {
  const [bundle, setBundle] = useState<WhatsAppConfigBundle | null>(null)
  const [pairState, setPairState] = useState<WhatsAppPairState | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [sendPhone, setSendPhone] = useState('')
  const [sendMessage, setSendMessage] = useState('')
  const { socket } = useSocketContext()

  const refresh = useCallback(async () => {
    try {
      const b = await whatsappApi.getConfig()
      setBundle(b)
      setPairState(b.pair_state)
    } catch {
      showToast.error('Failed to load WhatsApp data', 'whatsapp')
    }
  }, [])

  useEffect(() => {
    refresh()
  }, [refresh])

  // Pairing events arrive on the app-wide connection SocketProvider owns. This
  // page used to open a second connection of its own, with the same settings,
  // which the server had to keep waiting alongside the first.
  useEffect(() => {
    if (!socket) return

    const onQr = (data: WhatsAppQrEvent) => {
      setPairState((prev) => ({
        ...(prev ?? {
          status: 'awaiting_scan',
          qr_data_url: null,
          pair_code: null,
          error: null,
          started_at: null,
          paired_at: null,
        }),
        status: 'awaiting_scan',
        qr_data_url: data.data_url,
        error: null,
      }))
    }

    const onPairCode = (data: WhatsAppPairCodeEvent) => {
      setPairState((prev) => ({
        ...(prev ?? {
          status: 'awaiting_scan',
          qr_data_url: null,
          pair_code: null,
          error: null,
          started_at: null,
          paired_at: null,
        }),
        status: 'awaiting_scan',
        pair_code: data.code,
      }))
    }

    const onPaired = (_data: WhatsAppPairedEvent) => {
      // Don't surface the owner's phone in the toast — privacy.
      setPairState((prev) => ({
        ...(prev ?? {
          status: 'paired',
          qr_data_url: null,
          pair_code: null,
          error: null,
          started_at: null,
          paired_at: null,
        }),
        status: 'paired',
        qr_data_url: null,
        paired_at: new Date().toISOString(),
      }))
      showToast.success('WhatsApp paired successfully', 'whatsapp')
      refresh()
    }

    const onPairStatus = (s: WhatsAppPairState) => {
      setPairState(s)
      if (s.status === 'failed' && s.error) {
        showToast.error(s.error, 'whatsapp')
      } else if (s.status === 'paired') {
        refresh()
      }
    }

    const onStatus = (s: WhatsAppStatusEvent) => {
      setBundle((prev) => {
        if (!prev) return prev
        return {
          ...prev,
          config: {
            ...prev.config,
            is_running: s.is_running,
            is_paired: s.is_paired,
            status_message: s.status_message ?? null,
          },
        }
      })
    }

    socket.on('whatsapp_qr', onQr)
    socket.on('whatsapp_pair_code', onPairCode)
    socket.on('whatsapp_paired', onPaired)
    socket.on('whatsapp_pair_status', onPairStatus)
    socket.on('whatsapp_status', onStatus)

    // Remove only this page's handlers: the connection is shared with the
    // rest of the app and stays open.
    return () => {
      socket.off('whatsapp_qr', onQr)
      socket.off('whatsapp_pair_code', onPairCode)
      socket.off('whatsapp_paired', onPaired)
      socket.off('whatsapp_pair_status', onPairStatus)
      socket.off('whatsapp_status', onStatus)
    }
  }, [socket, refresh])

  const startPair = async () => {
    setBusy('pair')
    try {
      const resp = await whatsappApi.startPair()
      if (resp.status !== 'success') {
        showToast.error(resp.message || 'Pair failed to start', 'whatsapp')
      } else if (resp.data) {
        setPairState(resp.data)
      }
    } catch {
      showToast.error('Pair request failed', 'whatsapp')
    } finally {
      setBusy(null)
    }
  }

  const disconnect = async () => {
    if (
      !window.confirm(
        'Disconnect WhatsApp? The paired device will be removed. You will need to scan a new QR to receive alerts again.'
      )
    ) {
      return
    }
    setBusy('disconnect')
    try {
      const resp = await whatsappApi.unlinkDevice()
      showToast.success(resp.message || 'Disconnected', 'whatsapp')
      setPairState({
        status: 'idle',
        qr_data_url: null,
        pair_code: null,
        error: null,
        started_at: null,
        paired_at: null,
      })
      await refresh()
    } catch {
      showToast.error('Disconnect failed', 'whatsapp')
    } finally {
      setBusy(null)
    }
  }

  const sendToOne = async () => {
    if (!sendPhone || !sendMessage) {
      showToast.error('Phone and message are required', 'whatsapp')
      return
    }
    setBusy('send')
    try {
      const resp = await whatsappApi.sendToPhone({
        phone: sendPhone,
        message: sendMessage,
      })
      if (resp.status === 'success') {
        showToast.success(resp.message || 'Sent', 'whatsapp')
        setSendMessage('')
      } else {
        showToast.error(resp.message || 'Send failed', 'whatsapp')
      }
    } finally {
      setBusy(null)
    }
  }

  const cfg = bundle?.config
  const pairing = pairState?.status === 'starting' || pairState?.status === 'awaiting_scan'
  const isPaired = cfg?.is_paired

  const statusLine = (
    <CardDescription className="text-sm leading-5">
      {/* Privacy: the owner's WhatsApp number is intentionally never
          rendered in the UI. We only surface whether a device is
          paired and which OpenAlgo user owns it. */}
      {isPaired
        ? cfg?.owner_username
          ? `Device paired (owner: ${cfg.owner_username})`
          : 'Device paired'
        : 'No device linked yet'}
    </CardDescription>
  )

  const statusMessage = cfg?.status_message && (
    <div className={FAULT}>
      <CircleAlert className="mt-0.5 size-4 shrink-0 text-destructive" />
      <span>{cfg.status_message}</span>
    </div>
  )

  const showQr = pairState?.status === 'awaiting_scan' && !!pairState.qr_data_url
  const showCode = pairState?.status === 'awaiting_scan' && !!pairState.pair_code

  return (
    <div className={PAGE}>
      <header
        className={cn(
          'flex min-h-14 items-center border-b border-line bg-surface p-3 xl:px-4',
          RULE
        )}
      >
        <h1 className="sr-only">WhatsApp Bot</h1>
        <p className="text-sm leading-5 text-text-2">
          Pair your phone once. Receive order alerts and run slash-command queries ({' '}
          <code className={CODE}>/orderbook</code>, <code className={CODE}>/positions</code>,{' '}
          <code className={CODE}>/quote</code>, ... ) from your own device.
        </p>
      </header>

      {isPaired ? (
        <div className={COLUMNS}>
          <Card className={cn('border-0 border-b md:border-r md:border-b-0', RULE)}>
            <CardHeader>
              <CardTitle>Status</CardTitle>
              <CardAction>
                <Badge variant="profit">Connected</Badge>
              </CardAction>
            </CardHeader>
            <CardContent className="space-y-4">
              {statusLine}
              {statusMessage}
              <Button
                variant="danger-outline"
                className={cn(TOUCH, 'max-md:w-full')}
                onClick={disconnect}
                disabled={busy === 'disconnect'}
              >
                <Power /> Disconnect
              </Button>
            </CardContent>
          </Card>

          <Card className="border-0">
            <CardHeader>
              <CardTitle>Send a one-off message</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <CardDescription className="text-sm leading-5">
                Send a WhatsApp message to any number, directly from this page. The recipient does
                not need to be linked.
              </CardDescription>
              <Input
                placeholder="E.164 digits, e.g. 919876543210"
                value={sendPhone}
                onChange={(e) => setSendPhone(e.target.value)}
                className="h-9 font-mono max-md:h-11"
              />
              <Textarea
                placeholder="Message"
                rows={3}
                value={sendMessage}
                onChange={(e) => setSendMessage(e.target.value)}
              />
              <div className="flex justify-end">
                <Button
                  className={cn(TOUCH, 'max-md:w-full')}
                  onClick={sendToOne}
                  disabled={busy === 'send'}
                >
                  <Send /> Send
                </Button>
              </div>
            </CardContent>
          </Card>
        </div>
      ) : (
        <Card className="flex-1 border-0">
          <CardHeader>
            <CardTitle>Status</CardTitle>
            <CardAction>
              <Badge variant="secondary">Not paired</Badge>
            </CardAction>
          </CardHeader>
          <div className={cn(COLUMNS, 'gap-0')}>
            <div
              className={cn(
                'space-y-4 p-(--card-pad)',
                (showQr || showCode) && 'md:border-r',
                RULE
              )}
            >
              {statusLine}
              {statusMessage}
              <div className="flex flex-col gap-2 md:flex-row md:items-center md:justify-between">
                <div className="text-sm leading-5 font-medium text-foreground">
                  Pair this device
                </div>
                <Button className={TOUCH} onClick={startPair} disabled={busy === 'pair' || pairing}>
                  {busy === 'pair' || pairing ? <Spinner /> : <RefreshCcw />}
                  <span>{pairing ? 'Pairing…' : 'Start pairing'}</span>
                </Button>
              </div>
              {pairState?.status === 'failed' && pairState.error && (
                <div className={FAULT}>
                  <CircleAlert className="mt-0.5 size-4 shrink-0 text-destructive" />
                  <span>{pairState.error}</span>
                </div>
              )}
            </div>

            {(showQr || showCode) && (
              <div
                className={cn(
                  'flex flex-col items-center gap-3 border-t border-line p-(--card-pad) md:border-t-0 md:pt-6',
                  RULE
                )}
              >
                {showQr && (
                  <>
                    <img
                      src={pairState.qr_data_url ?? undefined}
                      alt="WhatsApp pairing QR"
                      // The plate stays white in every look: a QR needs a light quiet zone to scan.
                      className="size-64 rounded-md border border-line bg-white p-2"
                    />
                    <p className="max-w-80 text-center text-xs leading-4 text-text-2">
                      Open WhatsApp → Linked devices → Link a device → scan. The QR refreshes
                      automatically every ~30 seconds.
                    </p>
                  </>
                )}
                {showCode && (
                  <div className="w-full max-w-80 rounded-md bg-raised p-3 text-center">
                    <div className="text-xs leading-4 text-text-2">Or use this pair code</div>
                    <div className="font-mono text-lg leading-7 tracking-widest text-foreground">
                      {pairState.pair_code}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        </Card>
      )}
    </div>
  )
}
