import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { test } from '@playwright/test'
import { loadFixtures, loadRouteTable } from '../fixtures/load.ts'
import { loadStandard } from '../measure/standard.ts'
import { parseRoutes } from '../static/routes.ts'
import { planRenders } from './plan.ts'
import { renderAndMeasure } from './render.ts'
import { APP_ORIGIN_ENV } from './setup.ts'

const standard = loadStandard()
const fixtures = loadFixtures()
const routes = parseRoutes(
  readFileSync(join(import.meta.dirname, '..', '..', 'src', 'App.tsx'), 'utf-8')
)
const renders = planRenders(routes, loadRouteTable(), {
  scope: process.env.DESIGN_EVAL_SCOPE === 'key' ? 'key' : 'all',
  only: process.env.DESIGN_EVAL_ONLY?.split(',').filter(Boolean),
})

test.describe.configure({ mode: 'parallel' })

for (const spec of renders) {
  test(spec.id, async ({ browser }) => {
    const origin = process.env[APP_ORIGIN_ENV]
    if (!origin)
      throw new Error(
        'The build server did not start: run through design-eval/playwright.config.ts'
      )
    await renderAndMeasure(browser, origin, spec, fixtures, standard)
  })
}
