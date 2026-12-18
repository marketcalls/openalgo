import { fireEvent, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type {
  ReportChannel,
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
  channels: Promise.resolve([]) as Promise<ReportChannel[]>,
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  previewSchedule: async (schedule: Partial<RoutineSchedule> | RoutineScheduleWords) => {
    server.previewed.push(schedule)
    if (server.previewRefuse) throw new Error(server.previewRefuse)
    return server.preview ?? WEEKDAYS_PREVIEW
  },
  listReportChannels: () => server.channels,
}))

vi.mock('@/components/ui/python-editor', () => ({
  PythonEditor: (props: { value: string; onChange?(value: string): void; label?: string }) => (
    <textarea
      aria-label={props.label}
      value={props.value}
      onChange={(event) => props.onChange?.(event.target.value)}
    />
  ),
}))

const CODE = 'print("positions")\n'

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
  server.channels = Promise.resolve([])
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

  describe('what runs', () => {
    async function writeCode(label: string, code: string) {
      fireEvent.change(await screen.findByRole('textbox', { name: label }), {
        target: { value: code },
      })
    }

    it('offers Code, AI and Check then AI, with AI chosen', () => {
      renderEditor()

      const group = screen.getByRole('radiogroup', { name: 'What runs' })
      const choices = within(group).getAllByRole('radio')
      expect(choices.map((choice) => choice.getAttribute('value'))).toEqual(['code', 'ai', 'check'])
      expect(within(group).getByRole('radio', { name: 'AI' })).toBeChecked()
    })

    it('makes a code routine with no AI run limit and no web search', async () => {
      const user = userEvent.setup()
      const { onSave } = renderEditor()

      await user.click(screen.getByRole('radio', { name: 'Code' }))
      await user.type(screen.getByLabelText('Name'), 'Positions')
      await writeCode('Code', CODE)
      expect(screen.queryByLabelText('AI runs a day, at most')).toBeNull()
      expect(screen.queryByLabelText('May search the web')).toBeNull()
      await user.click(screen.getByRole('button', { name: 'Add automation' }))

      expect(onSave.mock.calls[0]?.[0]).toMatchObject({
        name: 'Positions',
        kind: 'code',
        code: CODE,
        trigger: 'schedule',
        options: { web_search: false, trading_enabled: false },
      })
    })

    it('refuses to save a code routine with no code', async () => {
      const user = userEvent.setup()
      const { onSave } = renderEditor()

      await user.click(screen.getByRole('radio', { name: 'Code' }))
      await user.type(screen.getByLabelText('Name'), 'Positions')
      await user.click(screen.getByRole('button', { name: 'Add automation' }))

      expect(onSave).not.toHaveBeenCalled()
      expect(screen.getByText('Write the code it runs.')).toBeInTheDocument()
    })

    it('shows the code to confirm before it may place orders, and sends it confirmed', async () => {
      const user = userEvent.setup()
      const { onSave } = renderEditor()

      await user.click(screen.getByRole('radio', { name: 'Code' }))
      await user.type(screen.getByLabelText('Name'), 'Rebalance')
      await writeCode('Code', CODE)
      await user.click(screen.getByRole('switch', { name: 'Places orders' }))
      await user.click(screen.getByRole('button', { name: 'Add automation' }))

      const asked = await screen.findByRole('alertdialog', { name: 'Let this code place orders?' })
      expect(asked).toHaveTextContent('print("positions")')
      expect(onSave).not.toHaveBeenCalled()
      await user.click(
        within(asked).getByRole('button', { name: 'I read it: it may place orders' })
      )

      expect(onSave.mock.calls[0]?.[0]).toMatchObject({
        kind: 'code',
        confirm_code: CODE,
        options: { trading_enabled: true, may_trade: true },
      })
    })

    it('saves nothing when the trader does not confirm the code', async () => {
      const user = userEvent.setup()
      const { onSave } = renderEditor()

      await user.click(screen.getByRole('radio', { name: 'Code' }))
      await user.type(screen.getByLabelText('Name'), 'Rebalance')
      await writeCode('Code', CODE)
      await user.click(screen.getByRole('switch', { name: 'Places orders' }))
      await user.click(screen.getByRole('button', { name: 'Add automation' }))
      await user.click(await screen.findByRole('button', { name: 'Not now' }))

      expect(onSave).not.toHaveBeenCalled()
    })

    it('lets only scheduled code place orders', async () => {
      const user = userEvent.setup()
      renderEditor()

      await user.click(screen.getByRole('radio', { name: 'Code' }))
      await user.click(screen.getByRole('tab', { name: 'Webhook' }))

      expect(screen.queryByRole('switch', { name: 'Places orders' })).toBeNull()
      expect(screen.getByText(/Only scheduled code places orders/)).toBeInTheDocument()
    })

    it('asks again when the code of a routine that places orders changes, and not for a rename', async () => {
      const user = userEvent.setup()
      const approved = routine(2, {
        kind: 'code',
        code: CODE,
        code_approved: true,
        options: { web_search: false, trading_enabled: true, may_trade: true },
      })
      const { onSave } = renderEditor(approved)

      expect(screen.queryByRole('radiogroup', { name: 'What runs' })).toBeNull()
      const name = screen.getByLabelText('Name')
      await user.clear(name)
      await user.type(name, 'Rebalance')
      await user.click(screen.getByRole('button', { name: 'Save' }))
      expect(onSave.mock.calls[0]?.[0]).toEqual({ name: 'Rebalance' })

      await writeCode('Code', 'print("sell")\n')
      await user.click(screen.getByRole('button', { name: 'Save' }))
      await user.click(
        await screen.findByRole('button', { name: 'I read it: it may place orders' })
      )

      expect(onSave.mock.calls[1]?.[0]).toEqual({
        name: 'Rebalance',
        code: 'print("sell")\n',
        confirm_code: 'print("sell")\n',
      })
    })

    it('makes a page watch on a schedule, counting only the runs that wake the bot', async () => {
      const user = userEvent.setup()
      const { onSave } = renderEditor()

      await user.click(screen.getByRole('radio', { name: 'Check then AI' }))
      expect(screen.queryByRole('tablist', { name: 'Started by' })).toBeNull()
      expect(screen.getByText(/Only runs where the check wakes the bot count/)).toBeInTheDocument()
      await user.type(screen.getByLabelText('Name'), 'Notices')
      await user.type(
        screen.getByLabelText('What the bot does when the check wakes it'),
        'Tell me if it matters'
      )
      await user.type(screen.getByLabelText('Page to watch'), 'https://example.com/notices')
      await user.click(screen.getByRole('button', { name: 'Add automation' }))

      expect(onSave.mock.calls[0]?.[0]).toMatchObject({
        kind: 'check',
        trigger: 'schedule',
        check: { type: 'url', url: 'https://example.com/notices' },
        task: 'Tell me if it matters',
      })
    })

    it('never offers a check to trade on its own', async () => {
      const user = userEvent.setup()
      renderEditor()
      await user.click(screen.getByLabelText('May offer orders'))
      expect(screen.getByLabelText('May trade on its own')).toBeInTheDocument()

      await user.click(screen.getByRole('radio', { name: 'Check then AI' }))

      expect(screen.getByLabelText('May offer orders')).toBeChecked()
      expect(screen.queryByLabelText('May trade on its own')).toBeNull()
    })

    it('makes a check that runs code', async () => {
      const user = userEvent.setup()
      const { onSave } = renderEditor()

      await user.click(screen.getByRole('radio', { name: 'Check then AI' }))
      await user.click(screen.getByRole('tab', { name: 'Run code' }))
      await user.type(screen.getByLabelText('Name'), 'Crossing')
      await user.type(
        screen.getByLabelText('What the bot does when the check wakes it'),
        'Explain the move'
      )
      await writeCode('Check code', CODE)
      await user.click(screen.getByRole('button', { name: 'Add automation' }))

      expect(onSave.mock.calls[0]?.[0]).toMatchObject({
        kind: 'check',
        check: { type: 'code' },
        code: CODE,
      })
    })
  })

  it('says the alert channels are being read rather than asking to set one up', async () => {
    let answer: (channels: ReportChannel[]) => void = () => {}
    server.channels = new Promise((resolve) => {
      answer = resolve
    })
    renderEditor()

    expect(screen.getByText('Reading which alert channels are set up')).toBeInTheDocument()
    expect(screen.queryByText(/Set up Telegram/)).toBeNull()

    answer([])

    expect(await screen.findByText(/Set up Telegram/)).toBeInTheDocument()
    expect(screen.queryByText('Reading which alert channels are set up')).toBeNull()
  })
})
