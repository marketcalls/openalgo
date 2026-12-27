import { CalendarX, ChevronLeft, ChevronRight, Plus, Trash2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { adminApi } from '@/api/admin'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Badge } from '@/components/ui/badge'
import { Button, buttonVariants } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { CodeTag, SkeletonRows } from '@/components/ui/data-parts'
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
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { cn } from '@/lib/utils'
import type { Holiday, SpecialSessionExchange } from '@/types/admin'
import { showToast } from '@/utils/toast'
import {
  AdminBand,
  AdminPage,
  AdminPanel,
  AdminSummaryStrip,
  BAND_BUTTON,
  BackArrow,
  FIELD,
  ROW_ICON,
  TABLE_INSET,
} from './AdminParts'

const HOLIDAY_TYPES = [
  { value: 'TRADING_HOLIDAY', label: 'Trading Holiday' },
  { value: 'SETTLEMENT_HOLIDAY', label: 'Settlement Holiday' },
  { value: 'SPECIAL_SESSION', label: 'Special Session' },
]

export default function HolidaysPage() {
  const [holidays, setHolidays] = useState<Holiday[]>([])
  const [years, setYears] = useState<number[]>([])
  const [exchanges, setExchanges] = useState<string[]>([])
  const [currentYear, setCurrentYear] = useState(new Date().getFullYear())
  const [isLoading, setIsLoading] = useState(true)

  // Add dialog state
  const [showAddDialog, setShowAddDialog] = useState(false)
  const [newHoliday, setNewHoliday] = useState<{
    date: string
    description: string
    holiday_type: 'TRADING_HOLIDAY' | 'SETTLEMENT_HOLIDAY' | 'SPECIAL_SESSION'
    closed_exchanges: string[]
    open_exchanges: SpecialSessionExchange[]
  }>({
    date: '',
    description: '',
    holiday_type: 'TRADING_HOLIDAY',
    closed_exchanges: [],
    open_exchanges: [],
  })
  const [isAdding, setIsAdding] = useState(false)

  // Delete dialog state
  const [deleteHoliday, setDeleteHoliday] = useState<Holiday | null>(null)
  const [isDeleting, setIsDeleting] = useState(false)

  // biome-ignore lint/correctness/useExhaustiveDependencies: fetch is intentionally keyed only on currentYear; fetchHolidays is recreated each render and adding it would re-run the fetch on every render
  useEffect(() => {
    fetchHolidays(currentYear)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentYear])

  // Only the newest request may fill the table. Stepping through years quickly
  // leaves several requests out at once, and one answering late would show an
  // earlier year's holidays under the year now selected.
  const holidaysRequest = useRef(0)
  const fetchHolidays = async (year: number) => {
    const request = ++holidaysRequest.current
    setIsLoading(true)
    try {
      const response = await adminApi.getHolidays(year)
      if (request !== holidaysRequest.current) return
      setHolidays(response.data)
      setYears(response.years)
      setExchanges(response.exchanges)
    } catch (_error) {
      if (request === holidaysRequest.current) showToast.error('Failed to load holidays', 'admin')
    } finally {
      if (request === holidaysRequest.current) setIsLoading(false)
    }
  }

  // Convert HH:MM time string to epoch milliseconds for a given date
  const timeToEpochMs = (dateStr: string, timeStr: string): number => {
    const [hours, minutes] = timeStr.split(':').map(Number)
    const date = new Date(`${dateStr}T00:00:00+05:30`) // IST timezone
    date.setHours(hours, minutes, 0, 0)
    return date.getTime()
  }

  const handleAdd = async () => {
    if (!newHoliday.date || !newHoliday.description) {
      showToast.error('Please fill in date and description', 'admin')
      return
    }

    if (newHoliday.holiday_type === 'TRADING_HOLIDAY' && newHoliday.closed_exchanges.length === 0) {
      showToast.error('Please select at least one exchange to close', 'admin')
      return
    }

    if (newHoliday.holiday_type === 'SPECIAL_SESSION') {
      if (newHoliday.open_exchanges.length === 0) {
        showToast.error('Please add at least one exchange with timings', 'admin')
        return
      }
      // Validate all exchanges have valid timings
      for (const ex of newHoliday.open_exchanges) {
        if (!ex.start_time || !ex.end_time) {
          showToast.error(`Please enter start and end time for ${ex.exchange}`, 'admin')
          return
        }
      }
    }

    setIsAdding(true)
    try {
      // Convert open_exchanges times to epoch milliseconds
      const openExchangesWithEpoch = newHoliday.open_exchanges.map((ex) => ({
        exchange: ex.exchange,
        start_time: timeToEpochMs(newHoliday.date, ex.start_time),
        end_time: timeToEpochMs(newHoliday.date, ex.end_time),
      }))

      const response = await adminApi.addHoliday({
        date: newHoliday.date,
        description: newHoliday.description,
        holiday_type: newHoliday.holiday_type,
        closed_exchanges: newHoliday.closed_exchanges,
        open_exchanges:
          newHoliday.holiday_type === 'SPECIAL_SESSION' ? openExchangesWithEpoch : undefined,
      })

      if (response.status === 'success') {
        showToast.success(response.message || 'Holiday added successfully', 'admin')
        setShowAddDialog(false)
        setNewHoliday({
          date: '',
          description: '',
          holiday_type: 'TRADING_HOLIDAY',
          closed_exchanges: [],
          open_exchanges: [],
        })
        fetchHolidays(currentYear)
      } else {
        showToast.error(response.message || 'Failed to add holiday', 'admin')
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { message?: string } } }
      showToast.error(err.response?.data?.message || 'Failed to add holiday', 'admin')
    } finally {
      setIsAdding(false)
    }
  }

  const handleDelete = async () => {
    if (!deleteHoliday) return

    setIsDeleting(true)
    try {
      const response = await adminApi.deleteHoliday(deleteHoliday.id)

      if (response.status === 'success') {
        showToast.success(response.message || 'Holiday deleted successfully', 'admin')
        setDeleteHoliday(null)
        fetchHolidays(currentYear)
      } else {
        showToast.error(response.message || 'Failed to delete holiday', 'admin')
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { message?: string } } }
      showToast.error(err.response?.data?.message || 'Failed to delete holiday', 'admin')
    } finally {
      setIsDeleting(false)
    }
  }

  const toggleExchange = (exchange: string) => {
    setNewHoliday((prev) => ({
      ...prev,
      closed_exchanges: prev.closed_exchanges.includes(exchange)
        ? prev.closed_exchanges.filter((e) => e !== exchange)
        : [...prev.closed_exchanges, exchange],
    }))
  }

  const selectAllExchanges = () => {
    setNewHoliday((prev) => ({
      ...prev,
      closed_exchanges: exchanges,
    }))
  }

  // Special session exchange management
  const addSpecialSessionExchange = (exchange: string) => {
    if (newHoliday.open_exchanges.find((e) => e.exchange === exchange)) {
      return // Already added
    }
    setNewHoliday((prev) => ({
      ...prev,
      open_exchanges: [
        ...prev.open_exchanges,
        { exchange, start_time: '18:00', end_time: '19:15' }, // Default Muhurat timings
      ],
    }))
  }

  const removeSpecialSessionExchange = (exchange: string) => {
    setNewHoliday((prev) => ({
      ...prev,
      open_exchanges: prev.open_exchanges.filter((e) => e.exchange !== exchange),
    }))
  }

  const updateSpecialSessionTime = (
    exchange: string,
    field: 'start_time' | 'end_time',
    value: string
  ) => {
    setNewHoliday((prev) => ({
      ...prev,
      open_exchanges: prev.open_exchanges.map((e) =>
        e.exchange === exchange ? { ...e, [field]: value } : e
      ),
    }))
  }

  const addAllExchangesForSpecialSession = () => {
    const newExchanges = exchanges
      .filter((ex) => !newHoliday.open_exchanges.find((e) => e.exchange === ex))
      .map((ex) => ({ exchange: ex, start_time: '18:00', end_time: '19:15' }))
    setNewHoliday((prev) => ({
      ...prev,
      open_exchanges: [...prev.open_exchanges, ...newExchanges],
    }))
  }

  // Neutral tags: a trading holiday is the ordinary row, so only a special session takes a tone.
  const getHolidayTypeBadge = (type: string, className?: string) => {
    switch (type) {
      case 'TRADING_HOLIDAY':
        return (
          <Badge variant="secondary" className={className}>
            Trading Holiday
          </Badge>
        )
      case 'SETTLEMENT_HOLIDAY':
        return (
          <Badge variant="outline" className={className}>
            Settlement Holiday
          </Badge>
        )
      case 'SPECIAL_SESSION':
        return (
          <Badge variant="info" className={className}>
            Special Session
          </Badge>
        )
      default:
        return (
          <Badge variant="outline" className={cn('font-mono', className)}>
            {type}
          </Badge>
        )
    }
  }

  return (
    <AdminPage
      title="Market Holidays"
      aria-busy={isLoading || undefined}
      // Each load blocks the page, so nothing is acted on while the data is read.
      inert={isLoading || undefined}
    >
      <AdminBand
        back={<BackArrow />}
        description="Manage trading holidays for all supported exchanges"
        actions={
          <Button className={BAND_BUTTON} onClick={() => setShowAddDialog(true)}>
            <Plus />
            Add Holiday
          </Button>
        }
      />

      <AdminSummaryStrip
        loading={isLoading}
        items={[
          { label: `Total Holidays (${currentYear})`, value: holidays.length },
          {
            label: 'Trading Holidays',
            value: holidays.filter((h) => h.holiday_type === 'TRADING_HOLIDAY').length,
          },
          {
            label: 'Special Days',
            value: holidays.filter((h) => h.holiday_type !== 'TRADING_HOLIDAY').length,
          },
        ]}
      />

      <AdminPanel
        title="Holiday Calendar"
        className="md:flex-1"
        meta={isLoading ? null : `${holidays.length} holidays in ${currentYear}`}
        stackActions
        actions={
          <div className="flex w-full items-center gap-1 md:w-auto">
            <Button
              variant="ghost"
              size="icon-sm"
              className="size-11 md:size-7"
              onClick={() => setCurrentYear((y) => y - 1)}
              disabled={!years.includes(currentYear - 1)}
              title="Previous year"
              aria-label="Previous year"
            >
              <ChevronLeft />
            </Button>
            <Select
              value={currentYear.toString()}
              onValueChange={(v) => setCurrentYear(parseInt(v, 10))}
            >
              <SelectTrigger
                size="sm"
                className="flex-1 font-mono max-md:h-11! md:w-24 md:flex-none"
              >
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {years.map((year) => (
                  <SelectItem key={year} value={year.toString()} className="font-mono">
                    {year}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Button
              variant="ghost"
              size="icon-sm"
              className="size-11 md:size-7"
              onClick={() => setCurrentYear((y) => y + 1)}
              disabled={!years.includes(currentYear + 1)}
              title="Next year"
              aria-label="Next year"
            >
              <ChevronRight />
            </Button>
          </div>
        }
      >
        <Table className={TABLE_INSET}>
          {/* On phones the heads are out of sight but still name each cell; the Day head goes
              with its cell, since the day is read with the date there. */}
          <TableHeader className="max-md:sr-only">
            <TableRow className="hover:bg-transparent">
              <TableHead className="w-28">Date</TableHead>
              <TableHead className="w-22 max-md:hidden">Day</TableHead>
              <TableHead>Description</TableHead>
              <TableHead className="w-34">Type</TableHead>
              <TableHead>Closed Exchanges</TableHead>
              <TableHead className="w-20 text-right">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {isLoading ? (
              <SkeletonRows
                rows={10}
                widths={['w-20', 'w-16', 'w-48', 'w-24', 'w-40', 'ml-auto w-4']}
              />
            ) : holidays.length === 0 ? (
              <TableRow className="hover:bg-transparent">
                <TableCell colSpan={6} className="py-12">
                  <div className="flex flex-col items-center gap-3 text-center">
                    <CalendarX aria-hidden="true" className="text-text-3 size-6" />
                    <p className="text-foreground text-sm leading-5 font-medium">
                      No holidays configured for {currentYear}
                    </p>
                  </div>
                </TableCell>
              </TableRow>
            ) : (
              holidays.map((holiday) => (
                // On phones each row is a block: date and day with the delete button, the
                // description, then the type and the closed exchanges in one wrapping line.
                <TableRow
                  key={holiday.id}
                  className="max-md:flex max-md:flex-wrap max-md:items-center max-md:gap-1 max-md:py-2 max-md:pr-1 max-md:pl-3 max-md:[&>td]:p-0! md:[&>td]:py-1.5"
                >
                  <TableCell className="font-mono font-medium max-md:order-1 max-md:flex-1">
                    {holiday.date}
                    <span className="text-text-2 ml-2 font-sans text-xs font-normal md:hidden">
                      {holiday.day_name}
                    </span>
                  </TableCell>
                  <TableCell className="text-text-2 max-md:hidden">{holiday.day_name}</TableCell>
                  <TableCell className="whitespace-normal max-md:order-3 max-md:basis-full max-md:pb-1">
                    {holiday.description}
                  </TableCell>
                  <TableCell className="max-md:contents">
                    {getHolidayTypeBadge(holiday.holiday_type, 'max-md:order-4')}
                  </TableCell>
                  <TableCell className="max-md:contents">
                    <div className="flex flex-wrap gap-1 max-md:contents">
                      {holiday.closed_exchanges.length === 0 ? (
                        <span className="text-text-3 font-mono text-xs max-md:hidden">--</span>
                      ) : (
                        holiday.closed_exchanges.map((ex) => (
                          <CodeTag key={ex} outline className="max-md:order-5">
                            {ex}
                          </CodeTag>
                        ))
                      )}
                    </div>
                  </TableCell>
                  <TableCell className="text-right max-md:order-2">
                    <Button
                      size="icon-xs"
                      variant="ghost"
                      className={cn(ROW_ICON, 'text-loss hover:text-loss')}
                      onClick={() => setDeleteHoliday(holiday)}
                      title="Delete holiday"
                      aria-label={`Delete holiday ${holiday.description}`}
                    >
                      <Trash2 />
                    </Button>
                  </TableCell>
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </AdminPanel>

      {/* Add Dialog */}
      <Dialog open={showAddDialog} onOpenChange={setShowAddDialog}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Add Holiday</DialogTitle>
            <DialogDescription>Add a new market holiday entry.</DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <div className="space-y-1.5">
              <Label>Date</Label>
              <Input
                type="date"
                value={newHoliday.date}
                onChange={(e) => setNewHoliday({ ...newHoliday, date: e.target.value })}
                className={cn('font-mono', FIELD)}
              />
            </div>
            <div className="space-y-1.5">
              <Label>Description</Label>
              <Input
                placeholder="e.g., Republic Day"
                value={newHoliday.description}
                onChange={(e) => setNewHoliday({ ...newHoliday, description: e.target.value })}
                className={FIELD}
              />
            </div>
            <div className="space-y-1.5">
              <Label>Holiday Type</Label>
              <Select
                value={newHoliday.holiday_type}
                onValueChange={(
                  value: 'TRADING_HOLIDAY' | 'SETTLEMENT_HOLIDAY' | 'SPECIAL_SESSION'
                ) => setNewHoliday({ ...newHoliday, holiday_type: value })}
              >
                <SelectTrigger className={FIELD}>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {HOLIDAY_TYPES.map((type) => (
                    <SelectItem key={type.value} value={type.value}>
                      {type.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            {newHoliday.holiday_type === 'TRADING_HOLIDAY' && (
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <Label>Closed Exchanges</Label>
                  <Button
                    variant="link"
                    size="sm"
                    className="h-auto p-0 max-md:min-h-11"
                    onClick={selectAllExchanges}
                  >
                    Select All
                  </Button>
                </div>
                <div className="grid grid-cols-3 gap-x-2 gap-y-1 sm:grid-cols-4">
                  {exchanges.map((exchange) => (
                    <div key={exchange} className="flex min-h-11 items-center gap-2 md:min-h-7">
                      <Checkbox
                        id={exchange}
                        checked={newHoliday.closed_exchanges.includes(exchange)}
                        onCheckedChange={() => toggleExchange(exchange)}
                      />
                      <label
                        htmlFor={exchange}
                        className="font-mono text-sm leading-5 peer-disabled:cursor-not-allowed peer-disabled:opacity-70"
                      >
                        {exchange}
                      </label>
                    </div>
                  ))}
                </div>
              </div>
            )}
            {newHoliday.holiday_type === 'SPECIAL_SESSION' && (
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <Label>Exchanges with Special Timings</Label>
                  <Button
                    variant="link"
                    size="sm"
                    className="h-auto p-0 max-md:min-h-11"
                    onClick={addAllExchangesForSpecialSession}
                  >
                    Add All
                  </Button>
                </div>
                <p className="text-text-2 text-xs leading-4">
                  Set trading hours for each exchange during this special session (e.g., Muhurat
                  Trading 18:00-19:15)
                </p>
                {/* Add exchange selector */}
                <Select onValueChange={(value) => addSpecialSessionExchange(value)} value="">
                  <SelectTrigger className={cn('w-full', FIELD)}>
                    <SelectValue placeholder="Select exchange to add..." />
                  </SelectTrigger>
                  <SelectContent>
                    {exchanges
                      .filter((ex) => !newHoliday.open_exchanges.find((e) => e.exchange === ex))
                      .map((exchange) => (
                        <SelectItem key={exchange} value={exchange} className="font-mono">
                          {exchange}
                        </SelectItem>
                      ))}
                  </SelectContent>
                </Select>
                {/* List of added exchanges with timings */}
                {newHoliday.open_exchanges.length > 0 && (
                  <div className="divide-grid divide-y rounded-md border border-line">
                    {newHoliday.open_exchanges.map((ex) => (
                      // On phones the two times take a full line of their own, so a 12-hour clock's
                      // AM or PM is not cut off; the remove button follows them, as it is read.
                      <div
                        key={ex.exchange}
                        className="flex flex-wrap items-center gap-x-2 gap-y-1 px-2 py-1.5 sm:flex-nowrap"
                      >
                        <CodeTag className="min-w-12">{ex.exchange}</CodeTag>
                        <div className="flex min-w-0 basis-full items-center gap-2 sm:flex-1 sm:basis-auto">
                          <Input
                            type="time"
                            value={ex.start_time}
                            onChange={(e) =>
                              updateSpecialSessionTime(ex.exchange, 'start_time', e.target.value)
                            }
                            className={cn('min-w-0 flex-1 font-mono', FIELD)}
                            aria-label={`Start time for ${ex.exchange}`}
                          />
                          <span className="text-text-2 text-xs">to</span>
                          <Input
                            type="time"
                            value={ex.end_time}
                            onChange={(e) =>
                              updateSpecialSessionTime(ex.exchange, 'end_time', e.target.value)
                            }
                            className={cn('min-w-0 flex-1 font-mono', FIELD)}
                            aria-label={`End time for ${ex.exchange}`}
                          />
                        </div>
                        <Button
                          variant="ghost"
                          size="icon-xs"
                          className={cn(ROW_ICON, 'text-loss hover:text-loss ml-auto shrink-0')}
                          onClick={() => removeSpecialSessionExchange(ex.exchange)}
                          title="Remove exchange"
                          aria-label={`Remove ${ex.exchange} from special session`}
                        >
                          <Trash2 />
                        </Button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
          <DialogFooter>
            <Button variant="outline" className={FIELD} onClick={() => setShowAddDialog(false)}>
              Cancel
            </Button>
            <Button className={FIELD} onClick={handleAdd} disabled={isAdding}>
              {isAdding ? 'Adding...' : 'Add Holiday'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Delete Confirmation Dialog */}
      <AlertDialog open={!!deleteHoliday} onOpenChange={() => setDeleteHoliday(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete Holiday?</AlertDialogTitle>
            <AlertDialogDescription>
              Are you sure you want to delete &quot;{deleteHoliday?.description}&quot; on{' '}
              <span className="font-mono">{deleteHoliday?.date}</span>? This action cannot be
              undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className={FIELD}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={handleDelete}
              disabled={isDeleting}
              className={cn(buttonVariants({ variant: 'destructive' }), FIELD)}
            >
              {isDeleting ? 'Deleting...' : 'Delete'}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </AdminPage>
  )
}
