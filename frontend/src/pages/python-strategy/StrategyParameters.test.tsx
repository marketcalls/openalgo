import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { webClient } from '@/api/client'
import { TooltipProvider } from '@/components/ui/tooltip'
import { render, screen, userEvent, waitFor } from '@/test/test-utils'
import NewPythonStrategy from './NewPythonStrategy'
import PythonStrategyIndex from './PythonStrategyIndex'

vi.mock('@/api/client', () => ({ webClient: { get: vi.fn(), post: vi.fn() } }))
vi.mock('@/utils/toast', () => ({ showToast: { success: vi.fn(), error: vi.fn() } }))

const get = vi.mocked(webClient.get)
const post = vi.mocked(webClient.post)
const cards = [
  { id: 'a', name: 'Morning', status: 'running', parameter_count: 1 },
  { id: 'b', name: 'Evening', status: 'scheduled', parameter_count: 0 },
]

function renderPage(page = <PythonStrategyIndex />) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <TooltipProvider>{page}</TooltipProvider>
    </QueryClientProvider>
  )
  return userEvent.setup()
}

beforeEach(() => {
  vi.stubGlobal(
    'EventSource',
    class {
      close() {}
    }
  )
  get.mockImplementation(async (url) => {
    switch (url) {
      case '/python/api/strategies':
        return { data: { strategies: cards } }
      case '/python/status':
        return { data: { ready: true } }
      case '/python/api/exchanges':
        return { data: { exchanges: [{ value: 'NSE', label: 'NSE' }], default: 'NSE' } }
      case '/python/env/a':
        return { data: { parameters: { LOT_SIZE: '25' } } }
      case '/python/env/b':
        return { data: { parameters: {} } }
      default:
        throw new Error('Unexpected request')
    }
  })
  post.mockResolvedValue({ data: { status: 'success' } })
})

afterEach(() => {
  vi.unstubAllGlobals()
  get.mockReset()
  post.mockReset()
  window.history.pushState(null, '', '/')
})

it('sends optional parameters in the same upload as the file and schedule', async () => {
  const user = renderPage(<NewPythonStrategy />)
  const file = new File(['# inert'], 'example.py', { type: 'text/x-python' })
  await user.upload(screen.getByLabelText('Python Script'), file)
  await user.click(screen.getByRole('button', { name: 'Add parameter' }))
  await user.type(screen.getByLabelText('Parameter name 1'), 'LABEL')
  await user.type(screen.getByLabelText('Parameter value 1'), ' a=b ')
  await user.click(screen.getByRole('button', { name: 'Upload Strategy' }))
  await waitFor(() => expect(post).toHaveBeenCalledOnce())
  const [url, form] = post.mock.calls[0]
  expect(url).toBe('/python/new')
  expect(form).toBeInstanceOf(FormData)
  expect((form as FormData).get('parameters')).toBe(JSON.stringify({ LABEL: ' a=b ' }))
})

it('loads one card at a time and discards unsaved changes when switching cards', async () => {
  const user = renderPage()
  const first = await screen.findByRole('button', { name: 'Parameters for Morning' })
  expect(first).toHaveTextContent('1 configured')
  expect(get).not.toHaveBeenCalledWith('/python/env/a')
  await user.click(first)
  expect(await screen.findByLabelText('Parameter value 1')).toHaveValue('25')
  await user.type(screen.getByLabelText('Parameter value 1'), '0')
  await user.click(screen.getByRole('button', { name: 'Cancel' }))
  await user.click(screen.getByRole('button', { name: 'Parameters for Evening' }))
  await user.click(await screen.findByRole('button', { name: 'Add parameter' }))
  expect(screen.getByLabelText('Parameter value 1')).toHaveValue('')
  await user.type(screen.getByLabelText('Parameter name 1'), 'SYMBOL')
  await user.click(screen.getByRole('button', { name: 'Save parameters' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(post).toHaveBeenCalledOnce()
  expect(post).toHaveBeenCalledWith('/python/env/b', { parameters: { SYMBOL: '' } })
})

it('rejects duplicate names, keeps unsaved edits on failure and can clear all overrides', async () => {
  const user = renderPage()
  await user.click(await screen.findByRole('button', { name: 'Parameters for Morning' }))
  await user.click(await screen.findByRole('button', { name: 'Add parameter' }))
  await user.type(screen.getByLabelText('Parameter name 2'), 'lot_size')
  const save = screen.getByRole('button', { name: 'Save parameters' })
  await user.click(save)
  expect(await screen.findByRole('alert')).toHaveTextContent('Duplicate parameter name')
  expect(post).not.toHaveBeenCalled()
  await user.click(screen.getByRole('button', { name: 'Remove parameter 2' }))
  await user.type(screen.getByLabelText('Parameter value 1'), '0')
  post.mockRejectedValueOnce(new Error('Could not save parameters.'))
  await user.click(save)
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not save parameters.')
  expect(screen.getByLabelText('Parameter value 1')).toHaveValue('250')
  await user.click(screen.getByRole('button', { name: 'Remove parameter 1' }))
  await user.click(save)
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(post).toHaveBeenLastCalledWith('/python/env/a', { parameters: {} })
})

it('offers a retry instead of saving an empty form after a failed read', async () => {
  const user = renderPage()
  const first = await screen.findByRole('button', { name: 'Parameters for Morning' })
  get.mockRejectedValueOnce(new Error('Unavailable'))
  await user.click(first)
  expect(await screen.findByRole('alert')).toHaveTextContent('Unavailable')
  expect(screen.queryByRole('button', { name: 'Save parameters' })).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByLabelText('Parameter value 1')).toHaveValue('25')
  expect(post).not.toHaveBeenCalled()
})
