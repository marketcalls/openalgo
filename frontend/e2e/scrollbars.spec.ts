import { expect, type Page, test } from '@playwright/test'

/**
 * A scrollbar is drawn only while it is in use, and the side rail folds from
 * its head. The colour is measured in a browser because jsdom neither lays out
 * nor resolves the stylesheet. Like navbar-fit, this runs on the Vite server
 * with the session stubbed and no backend.
 */

const HIDDEN = 'rgba(0, 0, 0, 0) rgba(0, 0, 0, 0)'

async function openDashboard(page: Page) {
  await page.route('**/auth/session-status', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        status: 'success',
        logged_in: true,
        authenticated: true,
        broker: 'angel',
        username: 'e2e',
        active_sessions: 1,
      }),
    })
  )
  // Short enough that the rail's list has to scroll.
  await page.setViewportSize({ width: 1440, height: 500 })
  await page.goto('/dashboard')
}

function pageBar(page: Page) {
  return page.evaluate(() => getComputedStyle(document.documentElement).scrollbarColor)
}

test("the page's scrollbar shows while it scrolls and hides again", async ({ page }) => {
  await openDashboard(page)
  await expect(page.getByRole('main')).toBeVisible()
  expect(await pageBar(page)).toBe(HIDDEN)

  await page.getByRole('main').hover()
  await page.mouse.wheel(0, 120)
  await expect.poll(() => pageBar(page)).not.toBe(HIDDEN)
  await expect.poll(() => pageBar(page)).toBe(HIDDEN)
})

test("the rail's scrollbar shows while its list scrolls and hides again", async ({ page }) => {
  await openDashboard(page)
  const rail = page.getByRole('navigation', { name: 'Main' })
  const bar = rail.locator('[data-slot=scroll-area-scrollbar]')
  await expect(rail.getByRole('link', { name: 'Positions' })).toBeVisible()
  await expect(bar).toHaveCSS('opacity', '0')

  await rail.getByRole('link', { name: 'Positions' }).hover()
  await page.mouse.wheel(0, 120)
  await expect(bar).toHaveCSS('opacity', '1')
  await expect(bar).toHaveCSS('opacity', '0')
})

test('a mouse at the edge finds a hidden scrollbar and keeps it', async ({ page }) => {
  await openDashboard(page)
  const rail = page.getByRole('navigation', { name: 'Main' })
  const bar = rail.locator('[data-slot=scroll-area-scrollbar]')
  await expect(bar).toHaveCSS('opacity', '0')
  const box = await bar.boundingBox()
  await page.mouse.move((box?.x ?? 0) + 4, (box?.y ?? 0) + 40)
  await page.waitForTimeout(1200)
  await expect(bar).toHaveCSS('opacity', '1')
})

test.describe('on a touch screen', () => {
  test.use({ hasTouch: true, isMobile: true })

  test('a hidden scrollbar lets a finger through to the list', async ({ page }) => {
    await openDashboard(page)
    const rail = page.getByRole('navigation', { name: 'Main' })
    const bar = rail.locator('[data-slot=scroll-area-scrollbar]')
    await expect(bar).toHaveCSS('opacity', '0')
    const covered = await bar.evaluate((element) => {
      const { left, top } = element.getBoundingClientRect()
      return element.contains(document.elementFromPoint(left + 4, top + 40))
    })
    expect(covered).toBe(false)
  })
})

test('the rail folds and opens from its head', async ({ page }) => {
  await openDashboard(page)
  const rail = page.getByRole('navigation', { name: 'Main' })
  const head = await rail.boundingBox()
  const fold = rail.getByRole('button', { name: 'Collapse navigation' })
  const box = await fold.boundingBox()
  expect((box?.y ?? 999) - (head?.y ?? 0)).toBeLessThan(48)

  await fold.click()
  await expect(rail).toHaveAttribute('data-state', 'collapsed')
  await rail.getByRole('button', { name: 'Expand navigation' }).click()
  await expect(rail).toHaveAttribute('data-state', 'expanded')
})
