import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { AgentModel } from '@/api/agent'
import { render, screen, userEvent, waitFor } from '@/test/test-utils'
import { BACKUP_MODEL_TITLE, BackupModelRow } from './BackupModelRow'
import { backupChoices, backupStatus } from './settingsStatus'

const api = vi.hoisted(() => ({
  getSettings: vi.fn(),
  updateSettings: vi.fn(),
  listModels: vi.fn(),
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  ...api,
}))

function model(id: number, display_name: string, fields: Partial<AgentModel> = {}): AgentModel {
  return {
    id,
    provider_kind: 'openai',
    model_name: display_name.toLowerCase(),
    display_name,
    base_url: null,
    enabled: true,
    is_default: false,
    supports_reasoning: false,
    default_reasoning_effort: 'off',
    supports_vision: false,
    tools_unreliable: false,
    last_tested_at: null,
    last_test_ok: null,
    last_test_error: null,
    has_api_key: true,
    api_key_fingerprint: null,
    api_key_source: null,
    created_at: '',
    updated_at: '',
    ...fields,
  }
}

const MODELS = [
  model(1, 'GPT Test'),
  model(2, 'Claude Code', { provider_kind: 'engine' }),
  model(3, 'Switched Off', { enabled: false }),
]

function renderRow() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <BackupModelRow />
    </QueryClientProvider>
  )
}

describe('the backup model choice', () => {
  beforeEach(() => {
    api.getSettings.mockReset()
    api.updateSettings.mockReset()
    api.listModels.mockReset()
    api.listModels.mockResolvedValue(MODELS)
  })

  it('is off on a fresh install and saves the API model chosen', async () => {
    const stored = { backup_model_id: 0 }
    api.getSettings.mockImplementation(async () => ({ status: 'success', data: { ...stored } }))
    api.updateSettings.mockImplementation(async (values: { backup_model_id: number }) => {
      stored.backup_model_id = values.backup_model_id
      return { ...stored }
    })
    const user = userEvent.setup()
    renderRow()

    const control = await screen.findByRole('combobox', { name: BACKUP_MODEL_TITLE })
    await waitFor(() => expect(control).toBeEnabled())
    expect(screen.getAllByText('Off').length).toBeGreaterThan(0)
    await user.click(control)
    expect(screen.queryByRole('option', { name: 'Claude Code' })).toBeNull()
    expect(screen.queryByRole('option', { name: 'Switched Off' })).toBeNull()
    await user.click(screen.getByRole('option', { name: 'GPT Test' }))

    expect(api.updateSettings).toHaveBeenCalledWith({ backup_model_id: 1 })
    await waitFor(() => expect(control).toHaveTextContent('GPT Test'))
  })

  it('says the server refused the choice', async () => {
    api.getSettings.mockResolvedValue({ status: 'success', data: { backup_model_id: 0 } })
    api.updateSettings.mockRejectedValue(new Error('That model is not in your models'))
    const user = userEvent.setup()
    renderRow()

    const control = await screen.findByRole('combobox', { name: BACKUP_MODEL_TITLE })
    await waitFor(() => expect(control).toBeEnabled())
    await user.click(control)
    await user.click(screen.getByRole('option', { name: 'GPT Test' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('That model is not in your models')
  })
})

describe('the backup model line', () => {
  it('offers only switched-on API models', () => {
    expect(backupChoices(MODELS).map((row) => row.id)).toEqual([1])
    expect(backupChoices(undefined)).toEqual([])
  })

  it('names the model, or says when it is gone', () => {
    expect(backupStatus(0, MODELS)).toEqual({ tone: null, text: 'Off' })
    expect(backupStatus(1, undefined)).toEqual({ tone: null, text: 'Checking' })
    expect(backupStatus(1, MODELS)).toEqual({ tone: 'ready', text: 'GPT Test' })
    expect(backupStatus(3, MODELS).tone).toBe('attention')
  })
})
