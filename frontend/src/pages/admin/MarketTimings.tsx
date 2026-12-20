import { Pencil, Save, Search, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { adminApi } from '@/api/admin'
import { Button } from '@/components/ui/button'
import { CodeTag, SkeletonRows } from '@/components/ui/data-parts'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { cn } from '@/lib/utils'
import type { MarketTiming, TodayTiming } from '@/types/admin'
import { showToast } from '@/utils/toast'
import {
  AdminBand,
  AdminPage,
  AdminPanel,
  BackArrow,
  PanelNote,
  ROW_ICON,
  RULE,
  TABLE_INSET,
} from './AdminParts'

/** One exchange's session as sent: the code at the left, its hours at the right. */
function SessionRows({ timings }: { timings: TodayTiming[] }) {
  return (
    <ul>
      {timings.map((timing) => (
        <li
          key={timing.exchange}
          className="border-grid flex min-h-9 items-center justify-between gap-3 border-b px-(--card-pad) py-1 last:border-b-0 md:min-h-7"
        >
          <CodeTag>{timing.exchange}</CodeTag>
          <span className="font-mono text-sm leading-5 font-medium tabular-nums">
            {timing.start_time} - {timing.end_time}
          </span>
        </li>
      ))}
    </ul>
  )
}

function SessionSkeleton() {
  return (
    <ul aria-hidden="true">
      {Array.from({ length: 8 }, (_, row) => (
        <li
          key={row}
          className="border-grid flex h-9 items-center justify-between border-b px-(--card-pad) md:h-7"
        >
          <Skeleton className="h-3.5 w-9" />
          <Skeleton className="h-3.5 w-24" />
        </li>
      ))}
    </ul>
  )
}

const ABOUT = [
  {
    heading: 'Equity Markets (NSE, BSE)',
    lines: [
      'Pre-open session: 09:00 - 09:15',
      'Normal market: 09:15 - 15:30',
      'Closing auction for stocks with derivatives: 15:30 - 15:45',
      'Post-close session: 15:50 - 16:00',
    ],
  },
  {
    heading: 'F&O Markets (NFO, BFO)',
    lines: [
      'Normal market: 09:15 - 15:45',
      'Index futures and options stop at 15:30 on their expiry day',
    ],
  },
  {
    heading: 'Currency Markets (CDS, BCD)',
    lines: ['Normal market: 09:00 - 17:00', 'Extended hours compared to equity'],
  },
  {
    heading: 'Commodity Market (MCX)',
    lines: ['Normal market: 09:00 - 23:55', 'Extended trading into late evening'],
  },
]

export default function MarketTimingsPage() {
  const [timings, setTimings] = useState<MarketTiming[]>([])
  const [todayTimings, setTodayTimings] = useState<TodayTiming[]>([])
  const [today, setToday] = useState('')
  const [isLoading, setIsLoading] = useState(true)

  // Edit state
  const [editingExchange, setEditingExchange] = useState<string | null>(null)
  const [editStartTime, setEditStartTime] = useState('')
  const [editEndTime, setEditEndTime] = useState('')
  const [isSaving, setIsSaving] = useState(false)

  // Check timings state
  const [checkDate, setCheckDate] = useState('')
  const [checkTimings, setCheckTimings] = useState<TodayTiming[] | null>(null)
  const [isChecking, setIsChecking] = useState(false)

  // biome-ignore lint/correctness/useExhaustiveDependencies: one-time fetch of timings on mount; fetchTimings is recreated each render and adding it would re-run the fetch on every render
  useEffect(() => {
    fetchTimings()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const fetchTimings = async () => {
    try {
      const response = await adminApi.getTimings()
      setTimings(response.data)
      setTodayTimings(response.today_timings)
      setToday(response.today)
    } catch (_error) {
      showToast.error('Failed to load market timings', 'admin')
    } finally {
      setIsLoading(false)
    }
  }

  const handleEdit = (timing: MarketTiming) => {
    setEditingExchange(timing.exchange)
    setEditStartTime(timing.start_time)
    setEditEndTime(timing.end_time)
  }

  const handleSaveEdit = async (exchange: string) => {
    if (!editStartTime || !editEndTime) {
      showToast.error('Please enter both start and end times', 'admin')
      return
    }

    // Validate time format
    const timeRegex = /^([0-1]?[0-9]|2[0-3]):[0-5][0-9]$/
    if (!timeRegex.test(editStartTime) || !timeRegex.test(editEndTime)) {
      showToast.error('Invalid time format. Use HH:MM', 'admin')
      return
    }

    setIsSaving(true)
    try {
      const response = await adminApi.editTiming(exchange, {
        start_time: editStartTime,
        end_time: editEndTime,
      })

      if (response.status === 'success') {
        showToast.success(response.message || 'Timing updated successfully', 'admin')
        setEditingExchange(null)
        fetchTimings()
      } else {
        showToast.error(response.message || 'Failed to update timing', 'admin')
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { message?: string } } }
      showToast.error(err.response?.data?.message || 'Failed to update timing', 'admin')
    } finally {
      setIsSaving(false)
    }
  }

  const handleCheckTimings = async () => {
    if (!checkDate) {
      showToast.error('Please select a date', 'admin')
      return
    }

    setIsChecking(true)
    try {
      const response = await adminApi.checkTimings(checkDate)
      setCheckTimings(response.timings)
    } catch (error: unknown) {
      const err = error as { response?: { data?: { message?: string } } }
      showToast.error(err.response?.data?.message || 'Failed to check timings', 'admin')
    } finally {
      setIsChecking(false)
    }
  }

  return (
    <AdminPage
      title="Market Timings"
      aria-busy={isLoading || undefined}
      // The first load blocks the page, so nothing is acted on before the data arrives.
      inert={isLoading || undefined}
    >
      <AdminBand
        back={<BackArrow />}
        description="Configure trading session timings for each exchange"
      />

      {/* Panels on hairlines, drawn in source order at every width. */}
      <div className="overflow-hidden">
        <div className="-mr-px grid grid-cols-1 md:grid-cols-2 lg:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)_minmax(0,1.1fr)] xl:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)_minmax(0,1fr)]">
          <AdminPanel
            title="Default Timings"
            className={cn('border-r border-b border-line md:col-span-2 lg:col-span-1', RULE)}
          >
            <PanelNote>Configure the default trading session timings for each exchange</PanelNote>
            <Table className={TABLE_INSET}>
              <TableHeader>
                <TableRow className="hover:bg-transparent">
                  <TableHead>Exchange</TableHead>
                  <TableHead>Start Time</TableHead>
                  <TableHead>End Time</TableHead>
                  <TableHead className="max-md:text-right">Actions</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {isLoading ? (
                  <SkeletonRows rows={9} widths={['w-9', 'w-10', 'w-10', 'w-4']} />
                ) : (
                  timings.map((timing) => (
                    <TableRow
                      key={timing.exchange}
                      className={cn(
                        'md:[&>td]:py-1.5',
                        editingExchange === timing.exchange && 'bg-raised hover:bg-raised'
                      )}
                    >
                      <TableCell>
                        <CodeTag>{timing.exchange}</CodeTag>
                      </TableCell>
                      <TableCell>
                        {editingExchange === timing.exchange ? (
                          <Input
                            type="time"
                            value={editStartTime}
                            onChange={(e) => setEditStartTime(e.target.value)}
                            className="h-11 w-28 font-mono md:h-7 md:text-xs"
                            aria-label={`Start time for ${timing.exchange}`}
                          />
                        ) : (
                          <span className="font-mono font-medium">{timing.start_time}</span>
                        )}
                      </TableCell>
                      <TableCell>
                        {editingExchange === timing.exchange ? (
                          <Input
                            type="time"
                            value={editEndTime}
                            onChange={(e) => setEditEndTime(e.target.value)}
                            className="h-11 w-28 font-mono md:h-7 md:text-xs"
                            aria-label={`End time for ${timing.exchange}`}
                          />
                        ) : (
                          <span className="font-mono font-medium">{timing.end_time}</span>
                        )}
                      </TableCell>
                      <TableCell>
                        {editingExchange === timing.exchange ? (
                          <div className="flex items-center justify-end md:justify-start md:gap-1">
                            <Button
                              size="icon-xs"
                              variant="ghost"
                              className={ROW_ICON}
                              onClick={() => handleSaveEdit(timing.exchange)}
                              disabled={isSaving}
                              title="Save changes"
                              aria-label={`Save timing changes for ${timing.exchange}`}
                            >
                              <Save />
                            </Button>
                            <Button
                              size="icon-xs"
                              variant="ghost"
                              className={ROW_ICON}
                              onClick={() => setEditingExchange(null)}
                              title="Cancel editing"
                              aria-label={`Cancel editing ${timing.exchange}`}
                            >
                              <X />
                            </Button>
                          </div>
                        ) : (
                          <div className="flex justify-end md:justify-start">
                            <Button
                              size="icon-xs"
                              variant="ghost"
                              className={ROW_ICON}
                              onClick={() => handleEdit(timing)}
                              title="Edit timing"
                              aria-label={`Edit timing for ${timing.exchange}`}
                            >
                              <Pencil />
                            </Button>
                          </div>
                        )}
                      </TableCell>
                    </TableRow>
                  ))
                )}
              </TableBody>
            </Table>
          </AdminPanel>

          <AdminPanel title="Today's Timings" className={cn('border-r border-b border-line', RULE)}>
            <PanelNote>
              Actual market timings for <span className="font-mono">{today}</span>
            </PanelNote>
            {isLoading ? (
              <SessionSkeleton />
            ) : todayTimings.length === 0 ? (
              <p className="text-text-2 px-(--card-pad) py-6 text-center text-sm leading-5">
                Markets are closed today (Weekend/Holiday)
              </p>
            ) : (
              <SessionRows timings={todayTimings} />
            )}
          </AdminPanel>

          <AdminPanel
            title="Check Timings for Date"
            className={cn('border-r border-b border-line', RULE)}
          >
            <PanelNote>Look up market timings for a specific date</PanelNote>
            <div className="flex flex-col gap-2 px-(--card-pad) pb-3 sm:flex-row">
              <Input
                type="date"
                value={checkDate}
                onChange={(e) => {
                  setCheckDate(e.target.value)
                  setCheckTimings(null)
                }}
                className="h-11 flex-1 font-mono md:h-8"
              />
              <Button
                variant="secondary"
                className="h-11 md:h-8"
                onClick={handleCheckTimings}
                disabled={isChecking || !checkDate}
              >
                <Search />
                {isChecking ? 'Checking...' : 'Check'}
              </Button>
            </div>

            {checkTimings !== null && (
              <div className={cn('border-t border-line', RULE)}>
                {checkTimings.length === 0 ? (
                  <p className="text-text-2 px-(--card-pad) py-6 text-center text-sm leading-5">
                    Markets are closed on <span className="font-mono">{checkDate}</span>{' '}
                    (Weekend/Holiday)
                  </p>
                ) : (
                  <>
                    <p className="text-foreground px-(--card-pad) pt-2 pb-1 text-sm leading-5 font-medium">
                      Timings for <span className="font-mono">{checkDate}</span>:
                    </p>
                    <SessionRows timings={checkTimings} />
                  </>
                )}
              </div>
            )}
          </AdminPanel>
        </div>
      </div>

      <AdminPanel title="About Market Timings" className={cn('border-b border-line', RULE)}>
        <div className="grid grid-cols-1 gap-x-6 gap-y-4 px-(--card-pad) py-3 md:grid-cols-2 xl:grid-cols-4">
          {ABOUT.map((group) => (
            <div key={group.heading}>
              <h3 className="text-foreground mb-1.5 text-sm leading-5 font-semibold">
                {group.heading}
              </h3>
              <ul className="text-text-2 space-y-1 text-sm leading-5">
                {group.lines.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      </AdminPanel>
    </AdminPage>
  )
}
