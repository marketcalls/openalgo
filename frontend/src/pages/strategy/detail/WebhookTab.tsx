import type { ReactNode } from 'react'
import { Note, StratPanel } from '@/components/strategy-module/StrategyParts'
import { HINT, MICRO } from '@/components/strategy-module/strategyLook'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { cn } from '@/lib/utils'
import type { Strategy } from '@/types/strategy_module'

const PAYLOAD = 'bg-pressed text-foreground overflow-x-auto rounded-md p-3 font-mono text-xs'

/** One signal payload under its action tag: entries in their side's hue, exits quiet. */
function SignalPayload({
  label,
  tone,
  children,
}: {
  label: string
  tone: 'buy' | 'sell' | 'neutral'
  children: ReactNode
}) {
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <Badge
        variant="outline"
        className={cn(
          'w-fit uppercase',
          tone === 'buy' && 'border-buy text-buy',
          tone === 'sell' && 'border-sell text-sell'
        )}
      >
        {label}
      </Badge>
      <pre className={PAYLOAD}>{children}</pre>
    </div>
  )
}

export function WebhookTab({
  strategy,
  onRotate,
  rotating,
}: {
  strategy: Strategy
  onRotate: () => void
  rotating: boolean
}) {
  const isSignal = strategy.strategy_kind === 'signal'
  const sampleLegId = strategy.legs[0]?.id ?? 1

  return (
    <StratPanel
      title="TradingView webhook"
      meta="The URL carries a per-strategy secret token. The token is shown once on create or rotate, and stored only as a hash."
      contentClassName="flex flex-col gap-4"
    >
      <div className="flex max-w-[600px] flex-col gap-1.5">
        <Label className={MICRO}>Webhook URL (token redacted)</Label>
        <Input
          readOnly
          value={`${window.location.origin}/strategy/webhook/••••••••••••`}
          className="font-mono text-xs max-md:h-11"
        />
        <p className={HINT}>
          Lost the token? Rotate it below; the previous one stops working immediately.
        </p>
      </div>

      {isSignal ? (
        <>
          <div className="flex flex-col gap-1.5">
            <Label className={MICRO}>TradingView alert payloads (one per signal action)</Label>
            <p className="text-text-2 text-xs leading-4">
              Each TradingView alert sends one of the four payloads below. Mismatched signals (a{' '}
              <span className="font-mono">long_exit</span> on a flat leg) are no-ops, so a repeated
              alert is safe.
            </p>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <SignalPayload label="Long entry" tone="buy">
              {`{"action":"long_entry","leg_id":${sampleLegId}}`}
            </SignalPayload>
            <SignalPayload label="Long exit" tone="neutral">
              {`{"action":"long_exit","leg_id":${sampleLegId}}`}
            </SignalPayload>
            <SignalPayload label="Short entry" tone="sell">
              {`{"action":"short_entry","leg_id":${sampleLegId}}`}
            </SignalPayload>
            <SignalPayload label="Short exit" tone="neutral">
              {`{"action":"short_exit","leg_id":${sampleLegId}}`}
            </SignalPayload>
          </div>
        </>
      ) : (
        <div className="flex max-w-[600px] flex-col gap-1.5">
          <Label className={MICRO}>TradingView alert message body</Label>
          <pre className={PAYLOAD}>{'{"action":"start","mode":"sandbox"}'}</pre>
          <p className={HINT}>
            Send <span className="font-mono">{'{"action":"stop"}'}</span> to square off and finalize
            the run.
          </p>
        </div>
      )}

      {strategy.webhook_locked && (
        <Note tone="loss" as="p">
          The webhook is locked. Every inbound signal is refused and audited until it is unlocked
          from the header.
        </Note>
      )}

      <div className="flex justify-end">
        <Button
          variant="secondary"
          className="max-md:h-11 max-md:w-full"
          onClick={onRotate}
          disabled={rotating}
        >
          {rotating ? 'Rotating…' : 'Rotate token'}
        </Button>
      </div>
    </StratPanel>
  )
}
