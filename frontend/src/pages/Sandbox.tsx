import { CircleAlert, Loader2, RotateCcw, Save, Undo2 } from 'lucide-react'
import { type ReactNode, useEffect, useState } from 'react'
import { fetchCSRFToken } from '@/api/client'
import {
  SandboxBand,
  SandboxBandText,
  SandboxPanelHead,
  SandboxSectionNav,
} from '@/components/sandbox/SandboxParts'
import { CONTROL, INSET, RULE } from '@/components/sandbox/sandboxLook'
import { Alert, AlertDescription } from '@/components/ui/alert'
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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { PHONE_QUERY } from '@/lib/breakpoints'
import { readJsonReply } from '@/lib/jsonReply'
import { cn } from '@/lib/utils'
import { showToast } from '@/utils/toast'

interface ConfigItem {
  value: string
  description: string
}

interface ConfigCategory {
  title: string
  configs: Record<string, ConfigItem>
}

type Configs = Record<string, ConfigCategory>

const DAYS_OF_WEEK = [
  'Never',
  'Monday',
  'Tuesday',
  'Wednesday',
  'Thursday',
  'Friday',
  'Saturday',
  'Sunday',
]

const CAPITAL_OPTIONS = [
  { value: '100000', label: '1,00,000 (1 Lakh)' },
  { value: '500000', label: '5,00,000 (5 Lakhs)' },
  { value: '1000000', label: '10,00,000 (10 Lakhs)' },
  { value: '2500000', label: '25,00,000 (25 Lakhs)' },
  { value: '5000000', label: '50,00,000 (50 Lakhs)' },
  { value: '10000000', label: '1,00,00,000 (1 Crore)' },
]

function formatConfigLabel(key: string): string {
  return key
    .split('_')
    .map((word) => {
      const upper = word.toUpperCase()
      if (
        ['NSE', 'BSE', 'CDS', 'BCD', 'MCX', 'NCDEX', 'NCO', 'MIS', 'CNC', 'NRML'].includes(upper)
      ) {
        return upper
      }
      return word.charAt(0).toUpperCase() + word.slice(1)
    })
    .join(' ')
}

/** The two expiry selects hold long options, so their rows go inline only in a wide column. */
const WIDE_CONTROLS = new Set(['expiry_settlement_timing', 'option_expiry_settlement'])

/** The select trigger's height lives on its data-size variant, so it is overridden there. */
const SELECT_CONTROL = 'data-[size=default]:h-11 md:data-[size=default]:h-8'

/**
 * Where the second column starts: after the categories that hold about half
 * the settings, so the two columns end near the same height.
 */
function secondColumnStart(counts: number[]): number {
  const total = counts.reduce((sum, count) => sum + count, 0)
  let running = 0
  for (let index = 0; index < counts.length; index++) {
    running += counts[index]
    if (running >= total / 2) return index + 1
  }
  return counts.length
}

export default function Sandbox() {
  const [configs, setConfigs] = useState<Configs>({})
  const [modifiedConfigs, setModifiedConfigs] = useState<Set<string>>(new Set())
  const [isLoading, setIsLoading] = useState(true)
  const [isResetting, setIsResetting] = useState(false)
  const [showResetDialog, setShowResetDialog] = useState(false)
  // Below 768 the reset moves to the end of the page, away from the thumb.
  const phone = useMediaQuery(PHONE_QUERY)

  // Fetch configs on mount
  // biome-ignore lint/correctness/useExhaustiveDependencies: one-time config load on mount; fetchConfigs has no reactive inputs // react-doctor-disable-next-line react-doctor/no-fetch-in-effect -- runs once on mount with no dependencies, so no stale reply can land; fetchConfigs checks response.ok
  useEffect(() => {
    fetchConfigs()
  }, [])

  const fetchConfigs = async () => {
    try {
      const response = await fetch('/sandbox/api/configs', {
        credentials: 'include',
      })
      if (response.ok) {
        const data = await response.json()
        if (data.status === 'success') {
          setConfigs(data.configs)
        }
      }
    } catch (_error) {
      showToast.error('Failed to load configuration', 'analyzer')
    } finally {
      setIsLoading(false)
    }
  }

  const updateConfig = (configKey: string, value: string) => {
    // Update local state. Copied down to the changed entry: the previous state
    // is never written to, since React may run this updater twice.
    setConfigs((prev) => {
      for (const categoryKey in prev) {
        const category = prev[categoryKey]
        const entry = category.configs[configKey]
        if (entry) {
          return {
            ...prev,
            [categoryKey]: {
              ...category,
              configs: { ...category.configs, [configKey]: { ...entry, value } },
            },
          }
        }
      }
      return prev
    })
    setModifiedConfigs((prev) => new Set(prev).add(configKey))
  }

  const saveConfig = async (configKey: string) => {
    // Find the value
    let value = ''
    for (const categoryKey in configs) {
      if (configs[categoryKey].configs[configKey]) {
        value = configs[categoryKey].configs[configKey].value
        break
      }
    }

    try {
      const csrfToken = await fetchCSRFToken()

      const response = await fetch('/sandbox/update', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': csrfToken,
        },
        credentials: 'include',
        body: JSON.stringify({
          config_key: configKey,
          config_value: value,
        }),
      })

      const data = await readJsonReply(response)

      if (data.status === 'success') {
        showToast.success(data.message, 'analyzer')
        setModifiedConfigs((prev) => {
          const updated = new Set(prev)
          updated.delete(configKey)
          return updated
        })
      } else {
        showToast.error(data.message, 'analyzer')
      }
    } catch (_error) {
      showToast.error('Failed to save configuration', 'analyzer')
    }
  }

  const resetConfiguration = async () => {
    setIsResetting(true)
    try {
      const csrfToken = await fetchCSRFToken()

      const response = await fetch('/sandbox/reset', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': csrfToken,
        },
        credentials: 'include',
      })

      const data = await readJsonReply(response)

      if (data.status === 'success') {
        showToast.success(data.message, 'analyzer')
        setShowResetDialog(false)
        // Reload configs
        setTimeout(() => {
          fetchConfigs()
        }, 1000)
      } else {
        showToast.error(data.message, 'analyzer')
      }
    } catch (_error) {
      showToast.error('Failed to reset configuration', 'analyzer')
    } finally {
      setIsResetting(false)
    }
  }

  // The control for one setting. Which one follows the key; the
  // Set button beside it is drawn once by the row.
  const renderConfigControl = (configKey: string, configData: ConfigItem): ReactNode => {
    // Reset Day selector
    if (configKey === 'reset_day') {
      return (
        <Select value={configData.value} onValueChange={(value) => updateConfig(configKey, value)}>
          <SelectTrigger id={configKey} className={cn('min-w-0 flex-1', SELECT_CONTROL)}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {DAYS_OF_WEEK.map((day) => (
              <SelectItem key={day} value={day}>
                {day}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      )
    }

    // F&O expiry settlement selectors
    if (configKey === 'expiry_settlement_timing' || configKey === 'option_expiry_settlement') {
      const options =
        configKey === 'expiry_settlement_timing'
          ? [
              { value: 'expiry_day_close', label: 'On expiry day at market close' },
              { value: 'next_day', label: 'Next day after expiry (legacy)' },
            ]
          : [
              { value: 'ltp', label: 'Last traded price (keeps ITM value)' },
              { value: 'zero', label: 'Zero - all options expire worthless' },
            ]
      return (
        <Select value={configData.value} onValueChange={(value) => updateConfig(configKey, value)}>
          <SelectTrigger id={configKey} className={cn('min-w-0 flex-1', SELECT_CONTROL)}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {options.map((option) => (
              <SelectItem key={option.value} value={option.value}>
                {option.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      )
    }

    // Time inputs
    if (configKey === 'reset_time' || configKey.endsWith('_square_off_time')) {
      return (
        <Input
          id={configKey}
          type="time"
          value={configData.value || ''}
          onChange={(e) => updateConfig(configKey, e.target.value)}
          className={cn('min-w-0 flex-1 font-mono tabular-nums', CONTROL)}
        />
      )
    }

    // Leverage inputs
    if (configKey.endsWith('_leverage')) {
      return (
        <Input
          id={configKey}
          type="number"
          value={configData.value || ''}
          onChange={(e) => updateConfig(configKey, e.target.value)}
          min="1"
          max="50"
          step="0.1"
          className={cn('min-w-0 flex-1 text-right font-mono tabular-nums', CONTROL)}
        />
      )
    }

    // Short-option margin percentage
    if (configKey === 'option_sell_margin_percent') {
      return (
        <Input
          id={configKey}
          type="number"
          value={configData.value || ''}
          onChange={(e) => updateConfig(configKey, e.target.value)}
          min="0.1"
          max="100"
          step="0.1"
          className={cn('min-w-0 flex-1 text-right font-mono tabular-nums', CONTROL)}
        />
      )
    }

    // Starting capital selector
    if (configKey === 'starting_capital') {
      const currentValue = parseFloat(configData.value || '10000000').toFixed(0)
      return (
        <Select value={currentValue} onValueChange={(value) => updateConfig(configKey, value)}>
          <SelectTrigger id={configKey} className={cn('min-w-0 flex-1', SELECT_CONTROL)}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {CAPITAL_OPTIONS.map((option) => (
              <SelectItem key={option.value} value={option.value}>
                {option.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      )
    }

    // Order check interval / MTM update interval
    if (configKey === 'order_check_interval' || configKey === 'mtm_update_interval') {
      return (
        <Input
          id={configKey}
          type="number"
          value={configData.value || ''}
          onChange={(e) => updateConfig(configKey, e.target.value)}
          min={configKey === 'mtm_update_interval' ? 0 : 1}
          max={configKey === 'mtm_update_interval' ? 60 : 30}
          step="1"
          className={cn('min-w-0 flex-1 text-right font-mono tabular-nums', CONTROL)}
        />
      )
    }

    // Default text input
    return (
      <Input
        id={configKey}
        type="text"
        value={configData.value || ''}
        onChange={(e) => updateConfig(configKey, e.target.value)}
        className={cn('min-w-0 flex-1', CONTROL)}
      />
    )
  }

  const renderSetting = (configKey: string, configData: ConfigItem) => {
    const isModified = modifiedConfigs.has(configKey)
    // A row goes inline once its column has room for the label beside the
    // control; until then the control drops under the helper.
    const wide = WIDE_CONTROLS.has(configKey)
    // Every row's button reads "Set"; the description names the setting it saves.
    const labelId = `${configKey}-label`
    return (
      <div
        key={configKey}
        className={cn(
          'border-grid grid grid-cols-1 gap-y-1 border-b py-3 md:py-2.5',
          INSET,
          wide
            ? '@xl:grid-cols-[minmax(0,1fr)_auto] @xl:gap-x-4'
            : '@md:grid-cols-[minmax(0,1fr)_auto] @md:gap-x-4'
        )}
      >
        <Label
          id={labelId}
          htmlFor={configKey}
          className={cn('row-start-1 min-w-0', wide ? '@xl:self-center' : '@md:self-center')}
        >
          {formatConfigLabel(configKey)}
        </Label>
        <div
          className={cn(
            'row-start-3 mt-2 flex min-w-0 gap-2',
            wide
              ? '@xl:col-start-2 @xl:row-start-1 @xl:mt-0 @xl:w-[22.5rem]'
              : '@md:col-start-2 @md:row-start-1 @md:mt-0 @md:w-[16.5rem]'
          )}
        >
          {renderConfigControl(configKey, configData)}
          <Button
            variant={isModified ? 'default' : 'secondary'}
            aria-describedby={labelId}
            onClick={() => saveConfig(configKey)}
            className="h-11 px-[15px] md:h-8 md:px-[11px]"
          >
            <Save />
            Set
          </Button>
        </div>
        <p
          className={cn(
            'text-text-2 row-start-2 text-xs leading-4',
            wide ? '@xl:col-span-2' : '@md:col-span-2'
          )}
        >
          {configData.description}
        </p>
      </div>
    )
  }

  const resetButton = (
    <Button
      variant="danger-outline"
      onClick={() => setShowResetDialog(true)}
      className={cn(phone ? 'h-11 w-full' : 'md:h-9 xl:h-8')}
    >
      <Undo2 />
      Reset to Defaults
    </Button>
  )

  if (isLoading) {
    return (
      <div data-page-flush className="flex min-w-0 flex-col">
        <SandboxSectionNav />
        <div aria-hidden="true">
          <SandboxBand>
            <Skeleton className="h-4 w-60" />
            <Skeleton className="ml-auto hidden h-8 w-36 md:block" />
          </SandboxBand>
          <div className="grid lg:grid-cols-2">
            {[0, 1].map((column) => (
              <div key={column} className={cn('min-w-0', column === 1 && 'lg:border-l', RULE)}>
                {[0, 1, 2, 3, 4, 5, 6, 7].map((row) => (
                  <div
                    key={row}
                    className={cn(
                      'border-grid flex flex-col gap-2 border-b py-3 md:flex-row md:items-center md:justify-between',
                      INSET
                    )}
                  >
                    <div className="flex flex-col gap-2">
                      <Skeleton className="h-3.5 w-30" />
                      <Skeleton className="h-3 w-60 max-w-full" />
                    </div>
                    <Skeleton className="h-11 w-full md:h-8 md:w-[16.5rem]" />
                  </div>
                ))}
              </div>
            ))}
          </div>
        </div>
      </div>
    )
  }

  const categories = Object.entries(configs)
  const split = secondColumnStart(
    categories.map(([, category]) => Object.keys(category.configs).length)
  )
  const renderCategory = ([categoryKey, category]: [string, ConfigCategory]) => (
    <div key={categoryKey}>
      <SandboxPanelHead title={category.title} />
      {Object.entries(category.configs).map(([configKey, configData]) =>
        renderSetting(configKey, configData)
      )}
    </div>
  )

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      <h1 className="sr-only">Sandbox Configuration</h1>
      <SandboxSectionNav />
      <SandboxBand>
        <SandboxBandText>Configure sandbox environment settings</SandboxBandText>
        {!phone && resetButton}
      </SandboxBand>

      {/* Configuration Sections: two columns from 1024, each sized by its own width. */}
      <div className="grid lg:grid-cols-2">
        <div className="@container min-w-0">{categories.slice(0, split).map(renderCategory)}</div>
        <div className={cn('@container min-w-0 lg:border-l', RULE)}>
          {categories.slice(split).map(renderCategory)}
        </div>
      </div>

      {phone && <div className="p-3">{resetButton}</div>}

      {/* Reset Confirmation Dialog */}
      <Dialog open={showResetDialog} onOpenChange={setShowResetDialog}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle className="text-loss flex items-center gap-2">
              <RotateCcw className="size-4" />
              Reset ALL Sandbox Data
            </DialogTitle>
            <DialogDescription asChild>
              <div className="flex flex-col gap-4 pt-3">
                <Alert variant="destructive">
                  <CircleAlert />
                  <AlertDescription>This action cannot be undone!</AlertDescription>
                </Alert>

                <div className="text-foreground flex flex-col gap-2">
                  <p className="font-semibold">This action will:</p>
                  <ul className="flex list-disc flex-col gap-1 pl-5 text-sm">
                    <li>Delete all orders, trades, positions, and holdings</li>
                    <li>Reset funds to starting capital (1.00 Crore)</li>
                    <li>
                      Reset all configuration values to defaults, including the brokerage plan
                    </li>
                    <li>Clear all historical data</li>
                  </ul>
                </div>

                <p className="text-text-2">Are you absolutely sure you want to reset everything?</p>
              </div>
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              variant="ghost"
              onClick={() => setShowResetDialog(false)}
              className="h-11 sm:h-8"
            >
              Cancel
            </Button>
            <Button
              variant="destructive"
              onClick={resetConfiguration}
              disabled={isResetting}
              className="h-11 sm:h-8"
            >
              {isResetting ? (
                <>
                  <Loader2 className="animate-spin" />
                  Resetting...
                </>
              ) : (
                'Yes, Reset Everything'
              )}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
