import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { webClient } from '@/api/client'
import { readUpdateStatus } from '@/api/updateCheck'
import { UPDATE_DISMISSED_KEY, UpdateBadge } from './UpdateBadge'

vi.mock('@/api/client', () => ({ webClient: { get: vi.fn() } }))

const get = vi.mocked(webClient.get)

const TAG_PAGE = 'https://github.com/marketcalls/openalgo/releases/tag/openalgo-next-release'
const GUIDE = 'https://docs.openalgo.in/installation-guidelines/getting-started/upgrade'

function update(fields: Record<string, unknown> = {}) {
  return {
    version: '2.0.4.3',
    name: 'v2.0.4.3',
    published_at: '2026-12-20T10:00:00Z',
    url: TAG_PAGE,
    highlights: ['Update alerts: the header says when a newer release is out.'],
    install: { kind: 'git', label: 'Git checkout' },
    steps: [
      {
        text: 'In the OpenAlgo folder, run the update script.',
        commands: ['bash install/update.sh'],
      },
      { text: 'Then stop OpenAlgo and start it again.', commands: ['uv run app.py'] },
    ],
    guide_url: GUIDE,
    ...fields,
  }
}

function reply(data: unknown) {
  return { status: 'success', data }
}

function serverSays(body: unknown) {
  get.mockResolvedValue({ data: body })
}

function renderBadge() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <UpdateBadge />
    </QueryClientProvider>
  )
}

const badge = (version = '2.0.4.3') =>
  screen.findByRole('button', { name: `OpenAlgo ${version} is available` })

async function settled() {
  await waitFor(() => expect(get).toHaveBeenCalled())
  await new Promise((resolve) => setTimeout(resolve, 0))
}

beforeEach(() => {
  window.localStorage.clear()
  get.mockReset()
})

afterEach(() => {
  window.localStorage.clear()
})

describe('UpdateBadge', () => {
  it('shows a newer release in the header', async () => {
    serverSays(reply({ enabled: true, current_version: '2.0.4.2', update: update() }))
    renderBadge()

    const button = await badge()

    expect(get).toHaveBeenCalledWith('/updates/status')
    expect(button).toHaveTextContent('v2.0.4.3 available')
    expect(button).toHaveTextContent('Update')
  })

  it('opens a panel with what is new and the steps for this install', async () => {
    const user = userEvent.setup()
    serverSays(reply({ enabled: true, current_version: '2.0.4.2', update: update() }))
    renderBadge()

    await user.click(await badge())
    const panel = await screen.findByRole('dialog')

    expect(
      within(panel).getByRole('heading', { name: 'OpenAlgo 2.0.4.3 is available' })
    ).toBeInTheDocument()
    expect(panel).toHaveTextContent('v2.0.4.3, published 20 Dec 2026. This install runs 2.0.4.2.')
    expect(panel).toHaveTextContent('Update alerts: the header says when a newer release is out.')
    expect(within(panel).getByText('How to update (Git checkout)')).toBeInTheDocument()
    expect(within(panel).getByText('bash install/update.sh')).toBeInTheDocument()
    expect(within(panel).getByText('uv run app.py')).toBeInTheDocument()
    for (const [name, href] of [
      ['Release notes', TAG_PAGE],
      ['Upgrade guide', GUIDE],
    ]) {
      const link = within(panel).getByRole('link', { name })
      expect(link).toHaveAttribute('href', href)
      expect(link).toHaveAttribute('target', '_blank')
      expect(link).toHaveAttribute('rel', 'noopener noreferrer')
    }
  })

  it('shows the notes as text, never as HTML', async () => {
    const user = userEvent.setup()
    const html = '<img src=x onerror="alert(1)"><b>bold</b>'
    serverSays(
      reply({ enabled: true, current_version: '2.0.4.2', update: update({ highlights: [html] }) })
    )
    renderBadge()

    await user.click(await badge())
    const panel = await screen.findByRole('dialog')

    expect(panel).toHaveTextContent(html)
    expect(panel.querySelector('img')).toBeNull()
    expect(panel.querySelector('b')).toBeNull()
  })

  it('hides a release once dismissed, until a newer one is out', async () => {
    const user = userEvent.setup()
    serverSays(reply({ enabled: true, current_version: '2.0.4.2', update: update() }))
    const first = renderBadge()

    await user.click(await badge())
    await user.click(await screen.findByRole('button', { name: 'Not now' }))

    await waitFor(() => expect(screen.queryByRole('button', { name: /is available/ })).toBeNull())
    expect(window.localStorage.getItem(UPDATE_DISMISSED_KEY)).toBe('2.0.4.3')
    first.unmount()

    renderBadge()
    await settled()
    expect(screen.queryByRole('button', { name: /is available/ })).toBeNull()
  })

  it('shows a newer release after an older one was dismissed', async () => {
    window.localStorage.setItem(UPDATE_DISMISSED_KEY, '2.0.4.3')
    serverSays(
      reply({
        enabled: true,
        current_version: '2.0.4.2',
        update: update({ version: '2.0.4.4', name: 'v2.0.4.4' }),
      })
    )
    renderBadge()

    expect(await badge('2.0.4.4')).toBeInTheDocument()
  })

  it.each([
    ['no newer release', reply({ enabled: true, current_version: '2.0.4.2', update: null })],
    ['the check switched off', reply({ enabled: false, current_version: '2.0.4.2', update: null })],
    ['a page in place of the reply', '<!doctype html><html></html>'],
    ['a reply in another shape', { status: 'error', message: 'no' }],
    [
      'a release page off GitHub',
      reply({
        enabled: true,
        current_version: '2.0.4.2',
        update: update({ url: 'https://example.com/releases/tag/x' }),
      }),
    ],
    [
      'a guide off the docs site',
      reply({
        enabled: true,
        current_version: '2.0.4.2',
        update: update({ guide_url: 'javascript:alert(1)' }),
      }),
    ],
  ])('shows nothing for %s', async (_case, body) => {
    serverSays(body)
    const { container } = renderBadge()

    await settled()

    expect(container).toBeEmptyDOMElement()
  })

  it('shows nothing when the request fails', async () => {
    get.mockRejectedValue(new Error('Not Found'))
    const { container } = renderBadge()

    await settled()

    expect(container).toBeEmptyDOMElement()
  })
})

describe('readUpdateStatus', () => {
  it('keeps no update when the check is off, whatever the reply carries', () => {
    expect(
      readUpdateStatus(reply({ enabled: false, current_version: '2.0.4.2', update: update() }))
    ).toEqual({ enabled: false, current_version: '2.0.4.2', update: null })
  })

  it('reads a step without commands, and drops a repeated highlight', () => {
    const status = readUpdateStatus(
      reply({
        enabled: true,
        current_version: '2.0.4.2',
        update: update({ highlights: ['Same', 'Same'], steps: [{ text: 'Note', commands: [] }] }),
      })
    )

    expect(status?.update?.highlights).toEqual(['Same'])
    expect(status?.update?.steps).toEqual([{ text: 'Note', commands: [] }])
  })

  it('reads a step in another shape as no update', () => {
    const status = readUpdateStatus(
      reply({
        enabled: true,
        current_version: '2.0.4.2',
        update: update({ steps: [{ text: 'Run', commands: 'rm -rf /' }] }),
      })
    )

    expect(status?.update).toBeNull()
  })
})
