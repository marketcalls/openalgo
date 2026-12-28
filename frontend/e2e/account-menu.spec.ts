import { expect, type Page, test } from '@playwright/test'

const STATIC = /\.(js|mjs|ts|tsx|css|woff2?|png|svg|ico|json)$/

/** The Tools page signed in, in one navigation style. No other request leaves the browser. */
async function openTools(page: Page, nav: 'rail' | 'top') {
  await page.route('**/*', (route) => {
    const request = route.request()
    const { pathname } = new URL(request.url())
    if (pathname === '/auth/session-status') {
      return route.fulfill({
        json: { status: 'success', logged_in: true, authenticated: true, broker: 'zerodha' },
      })
    }
    const page = request.resourceType() === 'document'
    const source = /^\/(src|node_modules|@)/.test(pathname) || STATIC.test(pathname)
    return page || source ? route.continue() : route.abort()
  })
  await page.addInitScript((style) => {
    const state = { mode: 'dark', color: 'zinc', nav: style, railExpanded: null, appMode: 'live' }
    localStorage.setItem('openalgo-theme', JSON.stringify({ state, version: 1 }))
  }, nav)
  await page.goto('/tools')
}

for (const [nav, width, height] of [
  ['top', 1366, 650],
  ['top', 800, 600],
  ['rail', 1366, 650],
  ['top', 390, 664],
] as const) {
  test(`the account menu shows Logout without scrolling (${nav}, ${width} by ${height})`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height })
    await openTools(page, nav)

    await page.getByRole('button', { name: 'Open user menu' }).click()
    const menu = page.getByRole('menu')
    await expect(menu.getByRole('menuitem', { name: 'Logout' })).toBeInViewport({ ratio: 1 })
    expect(await menu.evaluate((el) => el.scrollHeight - el.clientHeight)).toBe(0)

    await menu.getByRole('menuitem', { name: 'Connected devices' }).click()
    await expect(page).toHaveURL(/\/devices$/)
  })
}
