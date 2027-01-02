import { expect, type Page, test } from '@playwright/test'

// Exercise the real OpenScript compiler and panel. Only static files come from
// Vite. No request reaches a runner, broker, or other backend.
const strategy = [
  '//@version=1',
  ...Array.from({ length: 24 }, (_, i) => `period${i} = input(${i + 1}, "Period ${i + 1}")`),
  'strategy("Many inputs")',
  '',
].join('\n')

async function openStrategies(page: Page) {
  const responses: Record<string, unknown> = {
    '/auth/session-status': {
      status: 'success',
      logged_in: true,
      authenticated: true,
      broker: 'angel',
      user: 'e2e',
      api_key: 'e2e',
      active_sessions: 1,
    },
    '/auth/csrf-token': { csrf_token: 'e2e' },
    '/auth/analyzer-mode': { status: 'success', data: { analyze_mode: true } },
    '/api/websocket/apikey': { status: 'success', api_key: 'e2e' },
    '/api/websocket/config': { status: 'success', websocket_url: 'ws://127.0.0.1:9' },
    '/openscript/index.json': [{ file: 'periods.oscript', program: true }],
    '/openscript/runner/status': { status: 'success', settings: [], running: [] },
    '/openscript/runner/intervals': { status: 'success', data: ['1m', '5m'] },
  }
  await page.route('**/*', (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (request.method() !== 'GET') return route.fulfill({ status: 404, json: {} })
    if (path === '/openscript/periods.oscript')
      return route.fulfill({ contentType: 'text/plain', body: strategy })
    if (path in responses) return route.fulfill({ json: responses[path] })
    if (path === '/trading' || /^\/(src|node_modules|@)/.test(path)) return route.continue()
    return route.fulfill({ status: 404, json: { status: 'error' } })
  })
  await page.routeWebSocket(/socket\.io|127\.0\.0\.1:9/, (socket) => socket.close())
  await page.addInitScript(() => localStorage.setItem('oa-trading-panel', 'strategies'))
  await page.goto('/trading')
  const panel = page.locator('#trading-strategies-panel')
  await panel.getByRole('button', { name: 'Deploy a strategy' }).click({ timeout: 60_000 })
  return panel
}

test.describe.configure({ timeout: 120_000 })

test('a tall strategy scrolls while its deployment controls stay in reach', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 540 })
  const panel = await openStrategies(page)
  const deploy = panel.getByRole('button', { name: 'Deploy', exact: true })
  const picker = panel.getByLabel('Strategy', { exact: true })
  const last = panel.getByLabel('Period 24', { exact: true })
  await expect(last).toBeAttached()
  const cancel = panel.getByRole('button', { name: 'Cancel', exact: true }).last()
  await expect(deploy).toBeInViewport({ ratio: 1 })
  await expect(cancel).toBeInViewport({ ratio: 1 })
  await expect(last).not.toBeInViewport()

  const instrument = panel.getByLabel('Instrument', { exact: true })
  await instrument.fill('')
  await instrument.press('Enter')
  await expect(deploy).toBeDisabled()
  await instrument.fill('DEMO')
  await instrument.press('Enter')
  await panel.getByLabel('Exchange', { exact: true }).selectOption('BSE')
  await panel.getByLabel('Interval', { exact: true }).selectOption('5m')
  await expect(deploy).toBeEnabled()

  // A wheel must move the fields without moving the action row. Tabbing alone
  // can bring a button in a clipped, non-scrollable container into view.
  const top = (await deploy.boundingBox())?.y
  await picker.hover()
  await page.mouse.wheel(0, 3000)
  await expect(picker).not.toBeInViewport()
  await last.scrollIntoViewIfNeeded()
  await expect(last).toBeInViewport({ ratio: 1 })
  await expect(deploy).toBeInViewport({ ratio: 1 })
  await expect(cancel).toBeInViewport({ ratio: 1 })
  expect((await deploy.boundingBox())?.y).toEqual(top)

  await last.fill('42')
  await page.keyboard.press('Tab')
  await expect(deploy).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(cancel).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(deploy).not.toBeAttached()
})
