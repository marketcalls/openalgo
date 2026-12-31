import { Info } from 'lucide-react'
import { useState } from 'react'
import { useNavigate } from 'react-router'
import { chartinkApi } from '@/api/chartink'
import { PageBand, PageRoot, RULE } from '@/components/platforms/parts'
import { CONTROL, TRIGGER } from '@/components/platforms/WebhookBuilder'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Spinner } from '@/components/ui/page-loader'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { cn } from '@/lib/utils'
import { showToast } from '@/utils/toast'

/** A settings section: its title and description at the left, the fields at the right. */
const SECTION = cn(
  'grid gap-4 border-b border-line p-3 md:grid-cols-[200px_minmax(0,560px)] md:gap-6 md:py-4 lg:grid-cols-[240px_minmax(0,560px)] xl:grid-cols-[320px_minmax(0,560px)] xl:p-4',
  RULE
)

const FIELDS = 'min-w-0 space-y-4'

/**
 * A time field: mono at every width, since a time is a figure. Below 768 the native clock
 * button keeps its place but loses its own spacing, so a 12-hour value's AM or PM still
 * fits in a third of a 390 phone.
 */
const TIME = cn(
  CONTROL,
  'font-mono max-md:px-2 max-md:[&::-webkit-calendar-picker-indicator]:ms-0 max-md:[&::-webkit-calendar-picker-indicator]:p-0'
)

export default function NewChartinkStrategy() {
  const navigate = useNavigate()
  const [loading, setLoading] = useState(false)
  const [formData, setFormData] = useState({
    name: '',
    strategy_type: 'intraday',
    start_time: '09:15',
    end_time: '15:00',
    squareoff_time: '15:15',
  })
  const [errors, setErrors] = useState<Record<string, string>>({})

  const validateForm = () => {
    const newErrors: Record<string, string> = {}

    // Name validation
    if (!formData.name.trim()) {
      newErrors.name = 'Strategy name is required'
    } else if (formData.name.length < 3 || formData.name.length > 50) {
      newErrors.name = 'Name must be between 3 and 50 characters'
    } else if (!/^[a-zA-Z0-9\s\-_]+$/.test(formData.name)) {
      newErrors.name = 'Name can only contain letters, numbers, spaces, hyphens, and underscores'
    }

    // Time validation for intraday
    if (formData.strategy_type === 'intraday') {
      const start = formData.start_time
      const end = formData.end_time
      const squareoff = formData.squareoff_time

      if (!start || !end || !squareoff) {
        newErrors.time = 'All time fields are required for intraday strategies'
      } else if (start >= end) {
        newErrors.time = 'Start time must be before end time'
      } else if (end >= squareoff) {
        newErrors.time = 'End time must be before square off time'
      }
    }

    setErrors(newErrors)
    return Object.keys(newErrors).length === 0
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()

    if (!validateForm()) {
      showToast.error('Please fix the form errors', 'chartink')
      return
    }

    try {
      setLoading(true)
      const response = await chartinkApi.createStrategy({
        name: formData.name,
        strategy_type: formData.strategy_type as 'intraday' | 'positional',
        ...(formData.strategy_type === 'intraday' && {
          start_time: formData.start_time,
          end_time: formData.end_time,
          squareoff_time: formData.squareoff_time,
        }),
      })

      if (response.status === 'success') {
        showToast.success('Chartink strategy created successfully', 'chartink')
        navigate(`/chartink/${response.data?.strategy_id}`)
      } else {
        showToast.error(response.message || 'Failed to create strategy', 'chartink')
      }
    } catch (error: unknown) {
      const errorMessage = error instanceof Error ? error.message : 'Failed to create strategy'
      showToast.error(errorMessage, 'chartink')
    } finally {
      setLoading(false)
    }
  }

  const finalName = formData.name
    ? `chartink_${formData.name.toLowerCase().replace(/\s+/g, '_')}`
    : ''

  return (
    <PageRoot>
      <PageBand
        title="Create Chartink Strategy"
        description="Set up a new Chartink webhook strategy to receive screener alerts"
        back={{ to: '/chartink', label: 'Back to Chartink Strategies' }}
      />

      {/* Form: each section has its description at the left and its fields at the right */}
      <form onSubmit={handleSubmit}>
        <div className={SECTION}>
          <div className="space-y-1">
            <div className="text-sm leading-5 font-semibold text-foreground">Strategy Details</div>
            <div className="text-sm leading-5 text-text-2">
              Configure your Chartink strategy settings (NSE/BSE only)
            </div>
          </div>
          <div className={FIELDS}>
            {/* Strategy Name */}
            <div className="space-y-2">
              <Label htmlFor="name">Strategy Name</Label>
              <Input
                id="name"
                placeholder="My Chartink Strategy"
                value={formData.name}
                onChange={(e) => setFormData({ ...formData, name: e.target.value })}
                className={cn(CONTROL, errors.name && 'border-loss')}
              />
              {errors.name && <p className="text-xs leading-4 text-loss">{errors.name}</p>}
              <p className="text-xs leading-4 text-text-2">
                3-50 characters. Letters, numbers, spaces, hyphens, and underscores only.
              </p>
            </div>

            {/* Final Name Preview */}
            {finalName && (
              <Alert>
                <Info />
                <AlertDescription>
                  Final strategy name:{' '}
                  <code className="rounded-sm bg-pressed px-1 font-mono text-xs wrap-anywhere">
                    {finalName}
                  </code>
                </AlertDescription>
              </Alert>
            )}

            {/* Strategy Type */}
            <div className="space-y-2">
              <Label htmlFor="strategy_type">Strategy Type</Label>
              <Select
                value={formData.strategy_type}
                onValueChange={(value) => setFormData({ ...formData, strategy_type: value })}
              >
                <SelectTrigger className={TRIGGER}>
                  <SelectValue placeholder="Select type" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="intraday">Intraday</SelectItem>
                  <SelectItem value="positional">Positional</SelectItem>
                </SelectContent>
              </Select>
              <p className="text-xs leading-4 text-text-2">
                Intraday strategies have trading hours and auto square-off.
              </p>
            </div>
          </div>
        </div>

        {/* Intraday Time Settings */}
        {formData.strategy_type === 'intraday' && (
          <div className={SECTION}>
            <div className="space-y-1">
              <h4 className="text-sm leading-5 font-semibold text-foreground">Trading Hours</h4>
              <p className="text-sm leading-5 text-text-2">
                Orders will only be placed during trading hours. Positions will be squared off at
                the specified time.
              </p>
            </div>
            <div className={FIELDS}>
              <div className="grid grid-cols-3 gap-2 md:gap-4">
                <div className="space-y-2">
                  <Label htmlFor="start_time">Start Time</Label>
                  <Input
                    id="start_time"
                    type="time"
                    value={formData.start_time}
                    onChange={(e) => setFormData({ ...formData, start_time: e.target.value })}
                    className={TIME}
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="end_time">End Time</Label>
                  <Input
                    id="end_time"
                    type="time"
                    value={formData.end_time}
                    onChange={(e) => setFormData({ ...formData, end_time: e.target.value })}
                    className={TIME}
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="squareoff_time">Square Off</Label>
                  <Input
                    id="squareoff_time"
                    type="time"
                    value={formData.squareoff_time}
                    onChange={(e) => setFormData({ ...formData, squareoff_time: e.target.value })}
                    className={TIME}
                  />
                </div>
              </div>

              {errors.time && <p className="text-xs leading-4 text-loss">{errors.time}</p>}
            </div>
          </div>
        )}

        {/* Submit */}
        <div className={cn(SECTION, 'py-3 md:py-3 xl:py-3')}>
          <div className="max-md:hidden" />
          <div className={'flex min-w-0 gap-2 md:justify-end'}>
            <Button
              type="button"
              variant="secondary"
              size="lg"
              className="max-md:h-11 max-md:flex-1"
              onClick={() => navigate('/chartink')}
            >
              Cancel
            </Button>
            <Button
              type="submit"
              size="lg"
              className="max-md:h-11 max-md:flex-1"
              disabled={loading}
            >
              {loading && <Spinner />}
              {loading ? 'Creating...' : 'Create Strategy'}
            </Button>
          </div>
        </div>
      </form>
    </PageRoot>
  )
}
