import { FIELD_TOUCH, MICRO } from '@/components/strategy-module/strategyLook'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { cn } from '@/lib/utils'
import { showToast } from '@/utils/toast'

/**
 * The webhook token of a strategy just created, shown once. Closing the dialog
 * any way goes on to the new strategy, because the token cannot be shown again.
 */
export function TokenRevealDialog({
  revealed,
  phone,
  onContinue,
}: {
  revealed: { token: string; strategyId: number } | null
  phone: boolean
  onContinue: (strategyId: number) => void
}) {
  return (
    <Dialog
      open={revealed !== null}
      onOpenChange={(open) => {
        if (!open && revealed) onContinue(revealed.strategyId)
      }}
    >
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Strategy created: copy your webhook token</DialogTitle>
          <DialogDescription>
            This token is stored as a hash and cannot be shown again. If you lose it, rotate the
            token from the Webhook tab.
          </DialogDescription>
        </DialogHeader>

        {revealed && (
          <div className="flex flex-col gap-3">
            <div className="flex flex-col gap-1.5">
              <Label className={MICRO}>Webhook URL</Label>
              <div className="flex items-center gap-2">
                <Input
                  readOnly
                  value={`${window.location.origin}/strategy/webhook/${revealed.token}`}
                  className={cn('font-mono text-xs', FIELD_TOUCH)}
                />
                <Button
                  variant="secondary"
                  size={phone ? 'touch' : 'default'}
                  onClick={() => {
                    navigator.clipboard.writeText(
                      `${window.location.origin}/strategy/webhook/${revealed.token}`
                    )
                    showToast.success('Copied URL')
                  }}
                >
                  Copy
                </Button>
              </div>
            </div>
            <div className="flex flex-col gap-1.5">
              <Label className={MICRO}>TradingView alert message body</Label>
              <pre className="bg-pressed text-foreground overflow-x-auto rounded-md p-3 font-mono text-xs">
                {'{"action":"start","mode":"sandbox"}'}
              </pre>
            </div>
            <p className="text-text-2 text-xs">
              Token:{' '}
              <Badge variant="outline" className="font-mono">
                {revealed.token}
              </Badge>
            </p>
          </div>
        )}

        <DialogFooter>
          <Button
            size={phone ? 'touch' : 'default'}
            onClick={() => {
              if (revealed) onContinue(revealed.strategyId)
            }}
          >
            I've copied it, continue
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
