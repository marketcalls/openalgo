import { fireEvent, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type {
  Routine,
  RoutineSchedule,
  RoutineScheduleWords,
  RoutineValues,
  SchedulePreview,
} from '@/api/agent'
import { EVERY_MARKET_MINUTE, routine, WEEKDAYS_PREVIEW } from '@/test/automationFixtures'
import { renderWithQuery } from '@/test/queryRender'
import { AutomationEditor } from './AutomationEditor'

const server = vi.hoisted(() => ({
  preview: null as SchedulePreview | null,
  previewRefuse: null as string | null,
  previewed: [] as Array<Partial<RoutineSchedule> | RoutineScheduleWords>,
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  previewSchedule: async (schedule: Partial<RoutineSchedule> | RoutineScheduleWords) => {
    server.previewed.push(schedule)
    if (server.previewRefuse) throw new Error(server.previewRefuse)
    return server.preview ?? WEEKDAYS_PREVIEW
  },
}))

function renderEditor(stored: Routine | null = null) {
  const onSave = vi.fn<(values: RoutineValues, onError: (message: string) => void) => void>()
  const onClose = vi.fn()
  renderWithQuery(
    <AutomationEditor
      routine={stored}
      botName="Options desk"
      saving={false}
      onSave={onSave}
      onClose={onClose}
    />
  )
  return { onSave, onClose }
}

async function choose(label: string, option: string) {
  const user = userEvent.setup()
  await user.click(screen.getByRole('combobox', { name: label }))
  await user.click(await screen.findByRole('option', { name: option }))
}

beforeEach(() => {
  server.preview = null
  server.previewRefuse = null
  server.previewed = []
})

describe('AutomationEditor', () => {
  it('makes a monthly automation on the last day of each month', async () => {
    const user = userEvent.setup()
    const { onSave } = renderEditor()

    await user.type(screen.getByLabelText('Name'), 'Month end')
    await user.type(screen.getByLabelText('What to do each run'), 'Review my holdings')
    await choose('Repeats', 'Monthly')
    await choose('Day of the month', 'Last day')
    fireEvent.change(screen.getByLabelText('Time'), { target: { value: '15:30' } })
    await user.click(screen.getByRole('button', { name: 'Add automation' }))

    expect(onSave.mock.calls[0]?.[0]).toMatchObject({
      name: 'Month end',
      task: 'Review my holdings',
      trigger: 'schedule',
      schedule: { kind: 'cron', cron: '30 15 L * *', trading_days: true },
      ai_runs_per_day: 24,
    })
  })

  it('keeps the exact schedule when only the name changes', async () => {
    const user = userEvent.setup()
    const cron = routine(1, {
      schedule: {
        kind: 'cron',
        at: '',
        days: '',
        every_minutes: 0,
        until: '',
        trading_days: true,
        cron: '*/15 9-15 * * MON-FRI',
        repeat: 4,
      },
    })
    const { onSave } = renderEditor(cron)

    const name = screen.getByLabelText('Name')
    await user.clear(name)
    await user.type(name, 'Tape')
    await user.click(screen.getByRole('button', { name: 'Save' }))

    expect(onSave.mock.calls[0]?.[0]).toEqual({ name: 'Tape' })
  })

  it('closes without a change when nothing was changed', async () => {
    const user = userEvent.setup()
    const { onSave, onClose } = renderEditor(routine(1))

    await user.click(screen.getByRole('button', { name: 'Save' }))

    expect(onSave).not.toHaveBeenCalled()
    expect(onClose).toHaveBeenCalled()
  })

  it('previews the next three runs, and warns before saving a schedule past its limit', async () => {
    server.preview = EVERY_MARKET_MINUTE
    renderEditor()

    await choose('Repeats', 'Every N minutes')

    const shown = await screen.findByRole('status', { name: 'When it runs' })
    expect(shown).toHaveTextContent(EVERY_MARKET_MINUTE.described)
    expect(within(shown).getAllByRole('listitem')).toHaveLength(3)
    expect(shown).toHaveTextContent('Comes due up to 376 times a day.')
    expect(
      screen.getByText(
        'It comes due up to 376 times a day, more than its limit of 24 AI runs a day, so runs past the limit are skipped. Choose fewer runs, or a higher limit below.'
      )
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Raise/ })).toBeNull()
    expect(screen.getByLabelText('AI runs a day, at most')).toHaveValue(24)
  })

  it('says plainly why the server cannot read a schedule', async () => {
    server.previewRefuse = 'That time has passed: choose one ahead.'
    renderEditor()

    await choose('Repeats', 'One time')

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'That time has passed: choose one ahead.'
    )
  })

  it('sends a custom phrase as typed with its repeat count', async () => {
    const user = userEvent.setup()
    const { onSave } = renderEditor()
    await user.type(screen.getByLabelText('Name'), 'Tape')
    await user.type(screen.getByLabelText('What to do each run'), 'Read the tape')

    await choose('Repeats', 'Custom')
    await user.type(screen.getByLabelText('When, in words or cron'), 'every 15m')
    const repeat = screen.getByLabelText('Stop after this many runs')
    await user.clear(repeat)
    await user.type(repeat, '5')
    await user.click(screen.getByRole('button', { name: 'Add automation' }))

    expect(onSave.mock.calls[0]?.[0].schedule).toEqual({
      text: 'every 15m',
      trading_days: true,
      repeat: 5,
    })
  })
})
