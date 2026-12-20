import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { BrokerKeyField, BrokerList } from '@/api/broker-config'
import { brokerEntry, brokerList, saved } from '@/test/brokerList'
import { renderWithQuery } from '@/test/queryRender'
import { fireEvent, screen, waitFor } from '@/test/test-utils'
import BrokerConfig from './BrokerConfig'

// Broker Configuration, as in OpenAlgo Desktop. One key set per broker;
// saved values are shown masked, with separate replacement inputs where a
// blank one keeps what is saved.

interface Call {
  url: string
  method: string
  body: unknown
}

let calls: Call[] = []
let list: BrokerList

const MARKET: BrokerKeyField[] = [
  {
    key: 'api_key_market',
    label: 'Market Data App Key',
    hint: 'Quotes and the live feed need it.',
    secret: false,
    required: false,
    saved: null,
  },
  {
    key: 'api_secret_market',
    label: 'Market Data Secret Key',
    hint: 'From the same XTS account.',
    secret: true,
    required: false,
    saved: null,
  },
]

function serve(answer: Record<string, unknown> = { status: 'success', message: 'Saved.' }) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })
      if (url === '/api/broker/list') return json({ status: 'success', data: list })
      if (url === '/auth/csrf-token') return json({ csrf_token: 'tok' })
      // The footer's version label, read by the frame on every page before the app opens.
      if (url === '/auth/app-info') return json({ status: 'success', version: '2.0.4.3' })
      const method = init?.method ?? 'GET'
      calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined })
      return json(answer)
    })
  )
}

function renderPage(broker?: string) {
  window.history.pushState({}, '', broker ? `/broker/config?broker=${broker}` : '/broker/config')
  return renderWithQuery(<BrokerConfig />)
}

const select = () => screen.findByRole('combobox', { name: 'Broker' })

beforeEach(() => {
  calls = []
  list = brokerList([
    brokerEntry('zerodha', 'Zerodha', 'redirect'),
    brokerEntry('angel', 'Angel One', 'form', {
      fields: [
        {
          key: 'api_key',
          label: 'SmartAPI Key',
          hint: 'The API key of your SmartAPI app.',
          secret: false,
          required: true,
          saved: null,
        },
      ],
    }),
    brokerEntry('fivepaisaxts', '5 Paisa (XTS)', 'saved_keys', {
      fields: [...brokerEntry('x', 'x', 'saved_keys').fields, ...MARKET],
    }),
    saved(brokerEntry('fyers', 'Fyers', 'redirect'), { api_key: 'APP***100', api_secret: '***' }),
  ])
})

afterEach(() => {
  vi.unstubAllGlobals()
  window.history.pushState({}, '', '/')
})

describe('Broker Configuration', () => {
  it('gives the broker list a solid background, so the open list can be read', async () => {
    // Issue 2432. The browser paints a native select's open list with the
    // select's own background over white, and its text in the select's colour.
    // With the text input look (transparent, and the input token at 30% in
    // dark mode) the list came out white with near-white broker names on it.
    serve()
    renderPage()
    const classes = (await select()).className.split(/\s+/)
    expect(classes).toContain('bg-background')
    expect(classes).toContain('text-foreground')
    // No see-through background in any variant: bg-transparent, dark:bg-input/30.
    expect(classes.filter((c) => /bg-transparent|bg-[\w-]+\/\d+/.test(c))).toEqual([])
  })

  it('lists every broker and marks the configured and the active one', async () => {
    list = brokerList([
      brokerEntry('zerodha', 'Zerodha', 'redirect'),
      saved(brokerEntry('fyers', 'Fyers', 'redirect'), {}),
      { ...saved(brokerEntry('angel', 'Angel One', 'form'), {}), active: true },
    ])
    serve()
    renderPage()
    const options = [...(await select()).querySelectorAll('option')].map((o) => o.textContent)
    expect(options).toEqual([
      'Select a broker...',
      'Angel One (Active)',
      'Fyers (Configured)',
      'Zerodha',
    ])
  })

  it('asks a redirect broker for its keys and redirect URL, prefilled with the automatic one', async () => {
    serve()
    renderPage('zerodha')
    expect(await screen.findByTestId('broker-banner')).toHaveTextContent(
      "Login with Zerodha takes you to Zerodha's login page"
    )
    expect(screen.getByLabelText('API Key')).toBeInTheDocument()
    expect(screen.getByLabelText('API Secret')).toHaveAttribute('type', 'password')
    expect(screen.getByLabelText('Redirect URL')).toHaveValue(
      'http://127.0.0.1:5000/zerodha/callback'
    )
    expect(screen.queryByLabelText('Market Data App Key')).toBeNull()
  })

  it("shows only a form broker's own keys, labelled its way, and no redirect URL", async () => {
    serve()
    renderPage('angel')
    expect(await screen.findByLabelText('SmartAPI Key')).toBeInTheDocument()
    expect(screen.queryByLabelText('API Secret')).toBeNull()
    expect(screen.queryByLabelText('Redirect URL')).toBeNull()
    expect(screen.getByTestId('broker-banner')).toHaveTextContent('opens a short form')
  })

  it('asks an XTS broker for its market data keys too', async () => {
    serve()
    renderPage('fivepaisaxts')
    expect(await screen.findByLabelText(/Market Data App Key/)).toBeInTheDocument()
    expect(screen.getByLabelText(/Market Data Secret Key/)).toHaveAttribute('type', 'password')
    expect(screen.getByTestId('broker-banner')).toHaveTextContent('one click')
  })

  it('shows what is saved masked, with empty replacement inputs', async () => {
    serve()
    renderPage('fyers')
    expect(await screen.findByTestId('saved-api_key')).toHaveTextContent('Saved: APP***100')
    const key = screen.getByLabelText('API Key')
    expect(key).toHaveValue('')
    expect(key).toHaveAttribute('placeholder', 'Leave blank to keep the saved value.')
    expect(screen.getByLabelText('API Secret')).toHaveValue('')
  })

  it('saves only what was typed: a blank key keeps the saved value', async () => {
    serve({ status: 'success', message: 'Saved your Fyers settings.' })
    renderPage('fyers')
    fireEvent.change(await screen.findByLabelText('API Secret'), { target: { value: 'newsecret' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Saved your Fyers settings.')).toBeInTheDocument()
    expect(calls).toEqual([
      {
        url: '/api/broker/credentials/fyers',
        method: 'PUT',
        body: { api_secret: 'newsecret' },
      },
    ])
  })

  it("needs every required key on a broker's first save", async () => {
    serve()
    renderPage('zerodha')
    fireEvent.change(await screen.findByLabelText('API Key'), { target: { value: 'k1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Enter the API Secret to save Zerodha.')).toBeInTheDocument()
    expect(calls).toEqual([])
  })

  it('clears what was typed when the broker changes', async () => {
    serve()
    renderPage('fyers')
    fireEvent.change(await screen.findByLabelText('API Key'), {
      target: { value: 'typed-for-fyers' },
    })
    fireEvent.change(await select(), { target: { value: 'zerodha' } })
    await waitFor(() =>
      expect(screen.getByTestId('broker-banner')).toHaveTextContent('Login with Zerodha')
    )
    expect(screen.getByLabelText('API Key')).toHaveValue('')
    fireEvent.change(await select(), { target: { value: 'fyers' } })
    await waitFor(() =>
      expect(screen.getByTestId('broker-banner')).toHaveTextContent('Login with Fyers')
    )
    expect(screen.getByLabelText('API Key')).toHaveValue('')
  })

  it('goes back to the automatic redirect URL by sending it empty', async () => {
    list = brokerList([
      {
        ...saved(brokerEntry('zerodha', 'Zerodha', 'redirect'), {}),
        redirect_url: 'https://abc.ngrok.app/zerodha/callback',
        redirect_url_is_default: false,
      },
    ])
    serve()
    renderPage('zerodha')
    expect(await screen.findByLabelText('Redirect URL')).toHaveValue(
      'https://abc.ngrok.app/zerodha/callback'
    )
    fireEvent.click(screen.getByRole('button', { name: /use automatic/i }))
    expect(screen.getByLabelText('Redirect URL')).toHaveValue(
      'http://127.0.0.1:5000/zerodha/callback'
    )
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() =>
      expect(calls).toEqual([
        { url: '/api/broker/credentials/zerodha', method: 'PUT', body: { redirect_url: '' } },
      ])
    )
  })

  it('forgets a broker after confirming', async () => {
    serve({ status: 'success', message: 'Forgot your Fyers keys.' })
    renderPage('fyers')
    fireEvent.click(await screen.findByRole('button', { name: 'Forget this broker' }))
    expect(await screen.findByText('Forget Fyers?')).toBeInTheDocument()
    expect(screen.queryByText(/signs you out of Fyers/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Forget' }))
    expect(await screen.findByText('Forgot your Fyers keys.')).toBeInTheDocument()
    expect(calls).toEqual([
      { url: '/api/broker/credentials/fyers', method: 'DELETE', body: undefined },
    ])
  })

  it('confirms that forgetting the logged-in broker signs out of it', async () => {
    list = brokerList([{ ...saved(brokerEntry('fyers', 'Fyers', 'redirect'), {}), active: true }])
    serve({ status: 'success', message: 'Signed out of Fyers and forgot its keys.' })
    renderPage('fyers')
    fireEvent.click(await screen.findByRole('button', { name: 'Forget this broker' }))
    expect(
      await screen.findByText(/Forgetting it signs you out of Fyers first/)
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByText('Forget Fyers?')).toBeNull())
    expect(calls).toEqual([])
    fireEvent.click(screen.getByRole('button', { name: 'Forget this broker' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Sign out and forget' }))
    await waitFor(() =>
      expect(calls).toEqual([
        {
          url: '/api/broker/credentials/fyers?sign_out=true',
          method: 'DELETE',
          body: undefined,
        },
      ])
    )
  })

  // FLOW-04: a session belongs to the keys it signed in with.
  it("confirms that new keys end the logged-in broker's session, then saves", async () => {
    list = brokerList([{ ...saved(brokerEntry('fyers', 'Fyers', 'redirect'), {}), active: true }])
    serve({
      status: 'success',
      message: 'Saved your Fyers keys and ended its session.',
      signed_out: true,
    })
    renderPage('fyers')
    fireEvent.change(await screen.findByLabelText('API Secret'), { target: { value: 'rotated' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(
      await screen.findByText(
        /Saving new keys for Fyers ends your Fyers session. Open positions and orders stay with Fyers./
      )
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByText('End your Fyers session?')).toBeNull())
    expect(calls).toEqual([])
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    fireEvent.click(await screen.findByRole('button', { name: 'End session and save' }))
    await waitFor(() =>
      expect(calls).toEqual([
        {
          url: '/api/broker/credentials/fyers?sign_out=true',
          method: 'PUT',
          body: { api_secret: 'rotated' },
        },
      ])
    )
    expect(await screen.findByText(/ended its session/)).toBeInTheDocument()
  })

  it("saves a logged-in broker's redirect URL without ending its session", async () => {
    list = brokerList([{ ...saved(brokerEntry('fyers', 'Fyers', 'redirect'), {}), active: true }])
    serve()
    renderPage('fyers')
    fireEvent.change(await screen.findByLabelText('Redirect URL'), {
      target: { value: 'https://abc.ngrok.app/fyers/callback' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() =>
      expect(calls).toEqual([
        {
          url: '/api/broker/credentials/fyers',
          method: 'PUT',
          body: { redirect_url: 'https://abc.ngrok.app/fyers/callback' },
        },
      ])
    )
    expect(screen.queryByText('End your Fyers session?')).toBeNull()
  })

  it('says the automatic redirect URL is the Host Server URL', async () => {
    serve()
    renderPage('zerodha')
    expect(await screen.findByText(/Automatic: your Host Server URL\./)).toBeInTheDocument()
  })

  it('says forgetting removes the keys from OpenAlgo', async () => {
    serve()
    renderPage('fyers')
    fireEvent.click(await screen.findByRole('button', { name: 'Forget this broker' }))
    expect(
      await screen.findByText(/This removes the saved Fyers keys from OpenAlgo\./)
    ).toBeInTheDocument()
  })

  it('offers no API plan for a broker with one plan', async () => {
    serve()
    renderPage('fyers')
    expect(await screen.findByLabelText('API Key')).toBeInTheDocument()
    expect(screen.queryByLabelText('API plan')).toBeNull()
  })

  it("saves the broker's API plan at once, without ending its session", async () => {
    const PLANS = [
      { id: 'standard', label: 'Standard', hint: 'Market data: 5 requests a second.' },
      { id: 'prime', label: 'Prime', hint: 'Market data: 10 requests a second.' },
    ]
    list = brokerList([
      {
        ...saved(brokerEntry('fyers', 'Fyers', 'redirect'), {}),
        active: true,
        rate_plans: PLANS,
        rate_plan: 'standard',
      },
      brokerEntry('zerodha', 'Zerodha', 'redirect'),
    ])
    serve({ status: 'success', message: 'Fyers requests are now paced for the Prime plan.' })
    renderPage('fyers')
    const plan = await screen.findByLabelText('API plan')
    expect(plan).toHaveValue('standard')
    expect(screen.getByTestId('rate-plan-hint')).toHaveTextContent(
      'Market data: 5 requests a second. OpenAlgo paces Fyers requests to stay within these limits.'
    )
    fireEvent.change(plan, { target: { value: 'prime' } })
    expect(
      await screen.findByText('Fyers requests are now paced for the Prime plan.')
    ).toBeInTheDocument()
    expect(calls).toEqual([
      { url: '/api/broker/rate-plan/fyers', method: 'PUT', body: { plan: 'prime' } },
    ])
    expect(screen.queryByText('End your Fyers session?')).toBeNull()
  })
})

const FIVEPAISA_KEY: BrokerKeyField = {
  key: 'api_key',
  label: 'User Key, User ID and Client Code',
  hint: 'The User Key and User ID of your 5paisa app and your client code.',
  parts: [
    { label: 'User Key', hint: 'The User Key of your 5paisa Xstream API app.' },
    { label: 'User ID', hint: 'The User ID of your 5paisa Xstream API app.' },
    { label: 'Client Code', hint: 'Your 5paisa client code, shown in the profile menu.' },
  ],
  secret: false,
  required: true,
  saved: null,
}
const ENCRYPTION_KEY: BrokerKeyField = {
  key: 'api_secret',
  label: 'Encryption Key',
  hint: 'The encryption key of your 5paisa app.',
  secret: true,
  required: true,
  saved: null,
}
const FIVEPAISA_DOCS = 'https://docs.openalgo.in/connect-brokers/brokers/5paisa'

function fivepaisa() {
  return brokerEntry('fivepaisa', '5 Paisa', 'form', {
    fields: [FIVEPAISA_KEY, ENCRYPTION_KEY],
    docs_url: FIVEPAISA_DOCS,
  })
}

describe('A key the broker reads as several values', () => {
  it('asks for each value in its own box and saves them joined as the broker reads them', async () => {
    list = brokerList([fivepaisa()])
    serve({ status: 'success', message: 'Saved your 5 Paisa settings.' })
    renderPage('fivepaisa')
    fireEvent.change(await screen.findByLabelText('User Key'), { target: { value: ' ukey ' } })
    fireEvent.change(screen.getByLabelText('User ID'), { target: { value: 'uid' } })
    fireEvent.change(screen.getByLabelText('Client Code'), { target: { value: 'code' } })
    fireEvent.change(screen.getByLabelText('Encryption Key'), { target: { value: 'enc' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Saved your 5 Paisa settings.')).toBeInTheDocument()
    expect(calls).toEqual([
      {
        url: '/api/broker/credentials/fivepaisa',
        method: 'PUT',
        body: { api_key: 'ukey:::uid:::code', api_secret: 'enc' },
      },
    ])
    expect(screen.queryByText(/:::/)).toBeNull()
  })

  it('names the boxes still empty instead of saving part of a key', async () => {
    list = brokerList([saved(fivepaisa(), { api_key: 'ukey12********', api_secret: '********' })])
    serve()
    renderPage('fivepaisa')
    fireEvent.change(await screen.findByLabelText('Client Code'), { target: { value: 'code2' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(
      await screen.findByText(
        'Enter the User Key and User ID too. 5 Paisa needs the User Key, User ID and Client Code together.'
      )
    ).toBeInTheDocument()
    expect(calls).toEqual([])
  })

  it('keeps a saved key when its boxes are left blank', async () => {
    list = brokerList([saved(fivepaisa(), { api_key: 'ukey12********', api_secret: '********' })])
    serve({ status: 'success', message: 'Saved your 5 Paisa settings.' })
    renderPage('fivepaisa')
    expect(await screen.findByTestId('saved-api_key')).toHaveTextContent('Saved: ukey12')
    fireEvent.change(screen.getByLabelText('Encryption Key'), { target: { value: 'enc2' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Saved your 5 Paisa settings.')).toBeInTheDocument()
    expect(calls.map((c) => c.body)).toEqual([{ api_secret: 'enc2' }])
  })

  it('refuses a box that holds more than its own value', async () => {
    list = brokerList([fivepaisa()])
    serve()
    renderPage('fivepaisa')
    fireEvent.change(await screen.findByLabelText('User Key'), {
      target: { value: 'ukey:::uid:::code' },
    })
    fireEvent.change(screen.getByLabelText('User ID'), { target: { value: 'uid' } })
    fireEvent.change(screen.getByLabelText('Client Code'), { target: { value: 'code' } })
    fireEvent.change(screen.getByLabelText('Encryption Key'), { target: { value: 'enc' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Enter only the User Key in its box.')).toBeInTheDocument()
    expect(calls).toEqual([])
  })
})

describe("The broker's setup guide", () => {
  it('links to the page that says where the broker shows each key', async () => {
    list = brokerList([fivepaisa()])
    serve()
    renderPage('fivepaisa')
    const guide = await screen.findByRole('link', { name: 'How to get your 5 Paisa keys' })
    expect(guide).toHaveAttribute('href', FIVEPAISA_DOCS)
    expect(guide).toHaveAttribute('target', '_blank')
    expect(guide).toHaveAttribute('rel', 'noopener noreferrer')
  })

  it('offers no link for a broker without a page', async () => {
    list = brokerList([brokerEntry('coindcx', 'CoinDCX', 'saved_keys', { docs_url: null })])
    serve()
    renderPage('coindcx')
    expect(await screen.findByTestId('broker-banner')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /How to get your/ })).toBeNull()
  })
})
