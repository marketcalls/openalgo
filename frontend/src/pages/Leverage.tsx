import { Gauge, Loader2, RefreshCw, Save } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { webClient } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { cn } from '@/lib/utils'
import { showToast } from '@/utils/toast'

// 36 on desktop and tablet, 44 on a phone. The select trigger sets its own
// height through data-size, so its class has to name that attribute to win.
const CONTROL = 'h-11 md:h-9'
const SELECT_CONTROL = 'data-[size=default]:h-11 md:data-[size=default]:h-9'

const LEVERAGE_OPTIONS = [
  { value: '0', label: 'Default (Broker Setting)' },
  { value: '1', label: '1x' },
  { value: '2', label: '2x' },
  { value: '3', label: '3x' },
  { value: '5', label: '5x' },
  { value: '10', label: '10x' },
  { value: '20', label: '20x' },
  { value: '50', label: '50x' },
]

export default function Leverage() {
  const [currentLeverage, setCurrentLeverage] = useState('0')
  const [selectedLeverage, setSelectedLeverage] = useState('0')
  const [isLoading, setIsLoading] = useState(true)
  const [isSaving, setIsSaving] = useState(false)
  const [fetchError, setFetchError] = useState(false)

  const fetchCurrent = useCallback(async () => {
    setIsLoading(true)
    setFetchError(false)
    try {
      const res = await webClient.get('/leverage/api/current')
      if (res.data.status === 'success') {
        const lev = String(Math.floor(res.data.leverage || 0))
        setCurrentLeverage(lev)
        setSelectedLeverage(lev)
      }
    } catch {
      setFetchError(true)
      showToast.error('Failed to fetch leverage setting')
    } finally {
      setIsLoading(false)
    }
  }, [])

  useEffect(() => {
    fetchCurrent()
  }, [fetchCurrent])

  const handleSave = async () => {
    setIsSaving(true)
    try {
      const res = await webClient.post('/leverage/api/update', {
        leverage: Number(selectedLeverage),
      })
      if (res.data.status === 'success') {
        showToast.success(res.data.message)
        setCurrentLeverage(selectedLeverage)
      } else {
        showToast.error(res.data.message || 'Failed to save')
      }
    } catch {
      showToast.error('Failed to save leverage')
    } finally {
      setIsSaving(false)
    }
  }

  const isModified = selectedLeverage !== currentLeverage

  const description = (
    <p className="text-text-2 flex items-start gap-2 text-sm leading-5">
      <Gauge className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <span>
        Set leverage for crypto futures. This leverage is applied before every order via the Delta
        Exchange leverage API.
      </span>
    </p>
  )

  return (
    <div data-page-flush>
      <Card className="border-0 border-b">
        <CardHeader>
          <CardTitle>Leverage Configuration</CardTitle>
        </CardHeader>
        <CardContent className="p-0">
          <div className="border-line border-b px-(--card-pad) py-3 [--tw-border-style:var(--rule-style)]">
            {description}
          </div>
          {/* One hint in the DOM: under the label from 768 up, under the controls on a phone. */}
          <div className="grid gap-x-6 gap-y-2 px-(--card-pad) py-(--card-pad) md:min-h-18 md:grid-cols-[280px_minmax(0,1fr)] md:content-center md:gap-y-1 xl:grid-cols-[320px_minmax(0,1fr)]">
            <Label htmlFor="leverage" className="md:col-start-1 md:row-start-1">
              Default Leverage
            </Label>
            {isLoading ? (
              <div className="flex gap-2 md:col-start-2 md:row-span-2 md:row-start-1 md:self-center">
                <Skeleton className="h-11 flex-1 md:h-9 md:w-64 md:flex-none" />
                <Skeleton className="h-11 w-22 md:h-9 md:w-16" />
              </div>
            ) : (
              <div className="flex gap-2 md:col-start-2 md:row-span-2 md:row-start-1 md:self-center">
                <Select
                  value={selectedLeverage}
                  onValueChange={setSelectedLeverage}
                  disabled={fetchError}
                >
                  <SelectTrigger
                    className={cn(SELECT_CONTROL, 'min-w-0 flex-1 md:w-64 md:flex-none')}
                    id="leverage"
                  >
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent position="popper">
                    {LEVERAGE_OPTIONS.map((opt) => (
                      <SelectItem
                        key={opt.value}
                        value={opt.value}
                        className="min-h-11 md:min-h-9 xl:min-h-8"
                      >
                        {/* Multipliers are codes, so mono; the default is words. */}
                        <span className={opt.value === '0' ? undefined : 'font-mono'}>
                          {opt.label}
                        </span>
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                {fetchError ? (
                  <Button
                    variant="danger-outline"
                    className={cn(CONTROL, 'w-22 md:w-auto')}
                    onClick={fetchCurrent}
                  >
                    <RefreshCw />
                    Retry
                  </Button>
                ) : (
                  <Button
                    variant={isModified ? 'default' : 'secondary'}
                    className={cn(CONTROL, 'w-22 md:w-auto')}
                    onClick={handleSave}
                    disabled={isSaving}
                  >
                    {isSaving ? <Loader2 className="animate-spin" /> : <Save />}
                    Set
                  </Button>
                )}
              </div>
            )}
            <p className="text-text-2 text-xs leading-4 md:col-start-1 md:row-start-2">
              Default uses the leverage already set on your Delta Exchange account. Other values
              will set leverage before every order.
            </p>
          </div>
        </CardContent>
      </Card>
    </div>
  )
}
