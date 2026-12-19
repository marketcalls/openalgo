import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { ExecutionModeSelect } from './ExecutionModeSelect'

afterEach(() => vi.restoreAllMocks())

it('requires confirmation to leave sandbox for either potentially live mode', async () => {
  const user = userEvent.setup()
  const change = vi.fn()
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
  render(<ExecutionModeSelect value="sandbox" onChange={change} />)
  const selector = screen.getByRole('combobox')
  await user.selectOptions(selector, 'live')
  await user.selectOptions(selector, 'default')
  expect(change).not.toHaveBeenCalled()
  confirm.mockReturnValue(true)
  await user.selectOptions(selector, 'live')
  expect(change).toHaveBeenCalledWith('live')
})

it('locks mode during execution', () => {
  render(<ExecutionModeSelect value="live" disabled onChange={vi.fn()} />)
  expect(screen.getByRole('combobox')).toBeDisabled()
})
