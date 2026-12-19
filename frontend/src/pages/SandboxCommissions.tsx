import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Calculator, CircleAlert, Loader2 } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import {
  CHARGE_SETTINGS_KEY,
  type ChargeSettings,
  chargesErrorMessage,
  sandboxChargesApi,
} from '@/api/sandbox-charges'
import { PlanTab } from '@/components/sandbox/ChargesPlan'
import { ReportTab } from '@/components/sandbox/ChargesReport'
import { type Draft, sameAmount } from '@/components/sandbox/planDraft'
import { SandboxBand, SandboxSectionNav } from '@/components/sandbox/SandboxParts'
import { INSET, SEGMENTED_LIST, SEGMENTED_TRIGGER } from '@/components/sandbox/sandboxLook'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { PHONE_QUERY } from '@/lib/breakpoints'
import { CHARGE_WORDS, moneyOf } from '@/lib/sandboxCharges'
import { cn, makeFormatCurrency } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { showToast } from '@/utils/toast'

const TABS = ['plan', 'report'] as const
type TabName = (typeof TABS)[number]

function draftFrom(settings: ChargeSettings): Draft {
  return Object.fromEntries(
    settings.segments.map((segment) => [
      segment.key,
      { flat: segment.flat, percent: segment.percent },
    ])
  )
}

export default function SandboxCommissions() {
  const { user } = useAuthStore()
  const money = useMemo(() => moneyOf(makeFormatCurrency(user?.broker)), [user?.broker])
  const queryClient = useQueryClient()
  const [searchParams, setSearchParams] = useSearchParams()
  const requested = searchParams.get('tab') as TabName | null
  const tab: TabName = requested && TABS.includes(requested) ? requested : 'plan'

  const settings = useQuery({ queryKey: CHARGE_SETTINGS_KEY, queryFn: sandboxChargesApi.settings })
  const [draft, setDraft] = useState<Draft>({})
  const [enabled, setEnabled] = useState(true)

  /** Put the stored plan in the fields, in place of whatever was typed. */
  const adopt = (stored: ChargeSettings) => {
    setDraft(draftFrom(stored))
    setEnabled(stored.enabled)
  }

  // On load, the fields take the stored plan.
  useEffect(() => {
    if (settings.data) {
      setDraft(draftFrom(settings.data))
      setEnabled(settings.data.enabled)
    }
  }, [settings.data])

  // A save and a reset both answer with the stored plan, and it is adopted
  // here rather than left to the effect above. The query cache keeps the same
  // object when the plan it is given is equal to the one it holds, so a reset
  // that restores what was already stored would never reach the effect, and a
  // value typed but not saved would stay on screen as if the reset had failed.
  const store = (result: { settings: ChargeSettings; message: string }) => {
    queryClient.setQueryData(CHARGE_SETTINGS_KEY, result.settings)
    adopt(result.settings)
    showToast.success(result.message, 'analyzer')
  }

  const save = useMutation({
    mutationFn: () => sandboxChargesApi.save({ enabled, segments: draft }),
    onSuccess: store,
    onError: (error) =>
      showToast.error(chargesErrorMessage(error, 'The charges could not be saved.'), 'analyzer'),
  })

  const reset = useMutation({
    mutationFn: sandboxChargesApi.reset,
    onSuccess: store,
    onError: (error) =>
      showToast.error(
        chargesErrorMessage(error, 'The defaults could not be restored.'),
        'analyzer'
      ),
  })

  // Below 768 the plan and the report become blocks and rows in place of tables.
  const phone = useMediaQuery(PHONE_QUERY)

  if (settings.isLoading) {
    return (
      <div data-page-flush className="flex min-w-0 flex-col">
        <SandboxSectionNav />
        <div className="text-text-2 flex items-center justify-center gap-2 py-24 text-sm">
          <Loader2 className="size-4 animate-spin" />
          Loading sandbox charges
        </div>
      </div>
    )
  }

  if (settings.isError || !settings.data) {
    return (
      <div data-page-flush className="flex min-w-0 flex-col">
        <SandboxSectionNav />
        <div className={cn('py-3', INSET)}>
          <Alert variant="destructive">
            <CircleAlert />
            <AlertDescription>
              {chargesErrorMessage(settings.error, 'The sandbox charges could not be loaded.')}
            </AlertDescription>
          </Alert>
        </div>
      </div>
    )
  }

  const saved = settings.data
  const crypto = saved.market === 'crypto'
  const words = CHARGE_WORDS[saved.market]
  const dirty =
    enabled !== saved.enabled ||
    saved.segments.some((segment) => {
      const typed = draft[segment.key]
      return (
        typed !== undefined &&
        (!sameAmount(typed.flat, segment.flat) || !sameAmount(typed.percent, segment.percent))
      )
    })

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      <h1 className="sr-only">Sandbox Charges</h1>
      <SandboxSectionNav />
      <Tabs
        value={tab}
        onValueChange={(value) => setSearchParams(value === 'plan' ? {} : { tab: value })}
        className="gap-0"
      >
        {/* Phone: the line, then the views. 768 to 1279: the views and the link, then the line. */}
        <SandboxBand>
          <TabsList className={cn(SEGMENTED_LIST, 'order-2 md:order-1 md:h-8')}>
            <TabsTrigger value="plan" className={SEGMENTED_TRIGGER}>
              {words.plan}
            </TabsTrigger>
            <TabsTrigger value="report" className={SEGMENTED_TRIGGER}>
              Transaction Costs
            </TabsTrigger>
          </TabsList>
          <p className="text-text-2 order-1 min-w-0 basis-full text-sm leading-5 md:order-3 xl:order-2 xl:flex-1 xl:basis-0">
            {crypto
              ? 'The venue fee on every sandbox trade, and what it has cost so far'
              : 'Brokerage and statutory charges on every sandbox trade, and what they have cost so far'}
          </p>
          {!phone && (
            <Button asChild variant="outline" className="order-2 ml-auto md:h-9 xl:order-3 xl:h-8">
              <Link to="/sandbox/calculator">
                <Calculator />
                {words.calculator}
              </Link>
            </Button>
          )}
        </SandboxBand>

        <TabsContent value="plan">
          <PlanTab
            saved={saved}
            draft={draft}
            enabled={enabled}
            dirty={dirty}
            money={money}
            saving={save.isPending}
            resetting={reset.isPending}
            phone={phone}
            onEnabled={setEnabled}
            onChange={(key, field, value) =>
              setDraft((current) => ({ ...current, [key]: { ...current[key], [field]: value } }))
            }
            onSave={() => save.mutate()}
            onReset={() => reset.mutateAsync()}
          />
        </TabsContent>

        <TabsContent value="report">
          <ReportTab money={money} market={saved.market} phone={phone} />
        </TabsContent>
      </Tabs>
    </div>
  )
}
