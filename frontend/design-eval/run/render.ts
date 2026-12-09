import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import AxeBuilder from '@axe-core/playwright'
import type { Browser, Page, Request } from '@playwright/test'
import { collectPage } from '../collect/collect.ts'
import type { FixtureSet, RenderPlan } from '../fixtures/responder.ts'
import { reply } from '../fixtures/responder.ts'
import { colourOf, composite, type Rgba, toHex } from '../measure/colour.ts'
import { type FocusStep, focusVisible } from '../measure/focus.ts'
import { measureRender } from '../measure/index.ts'
import { motionReduced } from '../measure/motion.ts'
import type { RenderSamples, SignatureSample } from '../measure/signature.ts'
import type { RunningAnimation, Snapshot } from '../measure/snapshot.ts'
import type { Standard } from '../measure/standard.ts'
import type { Violation } from '../measure/violation.ts'
import type { RenderSpec } from './plan.ts'
import { FONT_ROUTE, fontFile, fontFolder, PINNED_FAMILIES, pinnedFontCss } from './fonts.ts'
import { indexComponents } from './components.ts'
import {
  addStylesheet,
  installOwnerLookup,
  diffImages,
  shrinkImage,
  drawOutlines,
  focusLookBefore,
  freezeMotion,
  mutationCount,
  pageFacts,
  prepareDocument,
  readFocus,
  recordFocusLooks,
  removeOutlines,
} from './probes.ts'
import type { AxeFinding, RenderResult, RenderViolation, VisualCheck } from './result.ts'

const here = dirname(fileURLToPath(import.meta.url))
const FONTS = fontFolder()
export const FRONTEND = join(here, '..', '..')
const COMPONENTS = indexComponents(FRONTEND)
const OWNER_INDEX = { names: Object.keys(COMPONENTS.files), pages: COMPONENTS.pages }

function pinnedFont(folder: string, appOrigin: string, address: string): string | undefined {
  const url = new URL(address)
  if (url.origin !== appOrigin || !url.pathname.startsWith(FONT_ROUTE)) return undefined
  return fontFile(folder, url.pathname)
}

export const OUT_DIR = resolve(process.env.DESIGN_EVAL_OUT ?? join(here, '..', 'reports', 'run'))
export const SHOTS_DIR = resolve(process.env.DESIGN_EVAL_SHOTS_DIR ?? join(OUT_DIR, 'shots'))
export const BASELINE_DIR = join(here, '..', 'baselines')

/** Market hours on a weekday, so pages that change outside trading hours show their usual face. */
const CLOCK_START = new Date('2026-12-07T10:15:32+05:30')
const MAX_ELEMENTS = 8000
const MAX_TABS = 40
const SIGNATURE_WIDTHS = new Set([1440, 390])
const SHOT_WIDTHS = new Set([1440, 390])
const AXE_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']
const VISUAL_CHANNEL_TOLERANCE = 24
const VISUAL_BLOCK_PX = 4
const VISUAL_WIDTHS = new Set([1440, 768, 390])

type ShotMode = 'none' | 'key' | 'all'

function shotMode(): ShotMode {
  const mode = process.env.DESIGN_EVAL_SHOTS
  return mode === 'none' || mode === 'all' ? mode : 'key'
}

interface Traffic {
  pending: Set<Request>
  held: Set<Request>
}

/** Waits until no request is in flight (held ones aside) and the DOM has not changed for `quietMs`. */
async function settle(
  page: Page,
  traffic: Traffic,
  quietMs: number,
  maxMs: number
): Promise<boolean> {
  const start = Date.now()
  let lastCount = -1
  let lastChange = Date.now()
  while (Date.now() - start < maxMs) {
    const count = await page.evaluate(mutationCount).catch(() => -1)
    const busy = [...traffic.pending].some((request) => !traffic.held.has(request))
    if (count !== lastCount || busy) {
      lastCount = count
      lastChange = Date.now()
    } else if (Date.now() - lastChange >= quietMs) {
      return true
    }
    await page.waitForTimeout(80)
  }
  return false
}

function surfaceOf(backgrounds: string[]): string {
  let surface: Rgba = { r: 1, g: 1, b: 1, a: 1 }
  for (const value of [...backgrounds].reverse()) {
    const colour = colourOf(value)
    if (colour && colour.a > 0) surface = composite(colour, surface)
  }
  return toHex(surface)
}

async function focusPass(page: Page, standard: Standard): Promise<Violation[]> {
  await page.evaluate(freezeMotion)
  await page.evaluate(recordFocusLooks)
  await page.evaluate(() => {
    ;(document.activeElement as HTMLElement | null)?.blur()
    window.scrollTo(0, 0)
  })
  const steps: FocusStep[] = []
  const seen = new Set<string>()
  for (let tab = 0; tab < MAX_TABS; tab++) {
    await page.keyboard.press('Tab')
    const read = await page.evaluate(readFocus)
    if (!read) break
    const key = read.id ?? `${read.sel}@${read.box.x},${read.box.y}`
    if (seen.has(key)) break
    seen.add(key)
    if (read.id === null) continue
    const before = await page.evaluate(focusLookBefore, read.id)
    if (!before) continue
    steps.push({
      sel: read.sel,
      owners: read.owners,
      box: read.box,
      before,
      after: read.after,
      surface: surfaceOf(read.backgrounds),
    })
  }
  return focusVisible(steps, standard)
}

async function animationsAfterReload(
  page: Page,
  traffic: Traffic,
  plan: RenderPlan,
  holdData: boolean
): Promise<Map<string, RunningAnimation>> {
  plan.holdData = holdData
  await page.reload({ waitUntil: 'domcontentloaded' })
  await settle(page, traffic, 400, 8000)
  const running = new Map<string, RunningAnimation>()
  for (let poll = 0; poll < 3; poll++) {
    const { animations } = await page.evaluate(collectPage, { tokens: [], maxElements: 0 })
    for (const animation of animations) running.set(`${animation.name}|${animation.sel}`, animation)
    await page.waitForTimeout(100)
  }
  plan.holdData = false
  return running
}

/** Reads what still moves under reduced motion with the page's data held, then loaded. */
async function reducedMotionPass(
  page: Page,
  traffic: Traffic,
  plan: RenderPlan,
  standard: Standard
): Promise<Violation[]> {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  const loading = await animationsAfterReload(page, traffic, plan, true)
  const loaded = await animationsAfterReload(page, traffic, plan, false)
  const fadeMax = standard.motionMs.reducedFadeMax
  const onlyLoading = [...loading].filter(([key]) => !loaded.has(key)).map(([, item]) => item)
  return [
    ...motionReduced([...loaded.values()], fadeMax),
    ...motionReduced(onlyLoading, fadeMax).map((item) => ({
      ...item,
      detail: `${item.detail} while the page loads`,
    })),
  ]
}

async function axePass(page: Page): Promise<AxeFinding[]> {
  const result = await new AxeBuilder({ page }).withTags(AXE_TAGS).analyze()
  return result.violations.map((item) => ({
    id: item.id,
    impact: item.impact ?? null,
    help: item.help,
    nodes: item.nodes.length,
    targets: item.nodes.slice(0, 3).map((node) => node.target.join(' ')),
  }))
}

async function visualCheck(
  page: Page,
  browser: Browser,
  spec: RenderSpec,
  width: number
): Promise<VisualCheck> {
  const name = `${spec.id}--${width}.png`
  const file = join(BASELINE_DIR, name)
  const shot = await page.screenshot({ animations: 'disabled', caret: 'hide' })
  const blank = await browser.newPage()
  try {
    const small = await blank.evaluate(shrinkImage, {
      src: `data:image/png;base64,${shot.toString('base64')}`,
      block: VISUAL_BLOCK_PX,
    })
    if (process.env.DESIGN_EVAL_UPDATE_BASELINES === '1') {
      mkdirSync(BASELINE_DIR, { recursive: true })
      writeFileSync(file, Buffer.from(small.slice(small.indexOf(',') + 1), 'base64'))
      return { baseline: name, status: 'written' }
    }
    if (!existsSync(file)) return { baseline: name, status: 'missing' }
    const diff = await blank.evaluate(diffImages, {
      a: small,
      b: `data:image/png;base64,${readFileSync(file).toString('base64')}`,
      channelTolerance: VISUAL_CHANNEL_TOLERANCE,
    })
    return { baseline: name, status: 'compared', ratio: Number(diff.ratio.toFixed(5)) }
  } finally {
    await blank.close()
  }
}

function addViolations(
  into: Map<string, RenderViolation>,
  violations: Violation[],
  width: number
): void {
  for (const item of violations) {
    const key = `${item.rule}|${item.sel}|${item.detail}`
    const known = into.get(key)
    if (known) {
      if (!known.widths.includes(width)) known.widths.push(width)
    } else {
      into.set(key, {
        rule: item.rule,
        sel: item.sel,
        owners: item.owners,
        detail: item.detail,
        box: item.box,
        widths: [width],
      })
    }
  }
}

function uniqueSamples(samples: SignatureSample[]): SignatureSample[] {
  const unique = new Map<string, SignatureSample>()
  for (const sample of samples) {
    const key = `${sample.key}|${JSON.stringify(sample.values)}`
    if (!unique.has(key)) unique.set(key, sample)
  }
  return [...unique.values()]
}

async function outlinedShot(
  page: Page,
  spec: RenderSpec,
  width: number,
  violations: Violation[]
): Promise<string> {
  const marks = violations.slice(0, 300).map((item) => ({ box: item.box, label: item.rule }))
  await page.evaluate(drawOutlines, marks)
  const name = `${spec.id}--${width}.jpg`
  mkdirSync(SHOTS_DIR, { recursive: true })
  await page.screenshot({ path: join(SHOTS_DIR, name), fullPage: true, type: 'jpeg', quality: 60 })
  await page.evaluate(removeOutlines)
  return name
}

/** A clean full-page picture of a key page, for the person who reviews the gallery before a release. */
async function galleryShot(page: Page, spec: RenderSpec): Promise<string> {
  const name = `gallery/${spec.id}.jpg`
  mkdirSync(join(SHOTS_DIR, 'gallery'), { recursive: true })
  await page.screenshot({
    path: join(SHOTS_DIR, name),
    fullPage: true,
    type: 'jpeg',
    quality: 70,
    animations: 'disabled',
    caret: 'hide',
  })
  return name
}

/** Renders one route in one theme and state, measures it at every width, and writes what it found. */
export async function renderAndMeasure(
  browser: Browser,
  appOrigin: string,
  spec: RenderSpec,
  fixtures: FixtureSet,
  standard: Standard
): Promise<RenderResult> {
  const started = Date.now()
  const height = standard.viewportHeight
  const context = await browser.newContext({
    viewport: { width: 1440, height },
    colorScheme: spec.theme,
    reducedMotion: 'no-preference',
    serviceWorkers: 'block',
    locale: 'en-IN',
    timezoneId: 'Asia/Kolkata',
  })
  const traffic: Traffic = { pending: new Set(), held: new Set() }
  const unmocked = new Set<string>()
  const blocked = new Set<string>()
  const errors: string[] = []
  const plan: RenderPlan = {
    appOrigin,
    session: spec.session,
    state: spec.state,
    dataKeys: spec.dataKeys,
  }
  await context.addInitScript(prepareDocument, spec.theme)
  await context.addInitScript(installOwnerLookup, OWNER_INDEX)
  if (FONTS) await context.addInitScript(addStylesheet, pinnedFontCss())
  await context.route('**/*', async (route) => {
    const request = route.request()
    const font = FONTS ? pinnedFont(FONTS, appOrigin, request.url()) : undefined
    if (font)
      return route.fulfill({ status: 200, contentType: 'font/ttf', body: readFileSync(font) })
    const answer = reply(
      fixtures,
      {
        method: request.method(),
        url: request.url(),
        isDocument: request.resourceType() === 'document',
      },
      plan
    )
    if (answer.kind === 'continue') return route.continue()
    if (answer.kind === 'abort') {
      const url = new URL(request.url())
      if (url.origin !== appOrigin) blocked.add(url.origin)
      return route.abort('blockedbyclient')
    }
    if (answer.kind === 'hold') {
      traffic.held.add(request)
      return
    }
    if (!answer.key) unmocked.add(`${request.method()} ${new URL(request.url()).pathname}`)
    return route.fulfill({ status: answer.status, json: answer.body })
  })
  await context.routeWebSocket(/.*/, (socket) => {
    blocked.add(new URL(socket.url()).origin)
    return socket.close()
  })
  const page = await context.newPage()
  page.on('request', (request) => traffic.pending.add(request))
  page.on('requestfinished', (request) => traffic.pending.delete(request))
  page.on('requestfailed', (request) => traffic.pending.delete(request))
  page.on('pageerror', (error) => {
    if (errors.length < 10) errors.push(error.message.slice(0, 240))
  })

  const result: RenderResult = {
    spec,
    finalPath: spec.url,
    redirected: false,
    boundary: false,
    measured: false,
    errors,
    unmocked: [],
    blocked: [],
    widths: [],
    violations: [],
    signatures: [],
    axe: [],
    shots: [],
    visual: [],
    pinnedFonts: FONTS !== undefined,
    ms: 0,
  }
  try {
    await page.clock.install({ time: CLOCK_START })
    await page.goto(appOrigin + spec.url, { waitUntil: 'load' })
    await page.evaluate(() => document.fonts.ready.then(() => undefined))
    await settle(page, traffic, 400, 8000)
    const facts = await page.evaluate(pageFacts)
    result.finalPath = facts.pathname
    result.boundary = facts.crash !== undefined
    if (facts.crash) errors.unshift(`error boundary: ${facts.crash.slice(0, 240)}`)
    result.redirected = facts.pathname !== spec.url.split('?')[0]
    if (result.redirected || facts.crash?.startsWith('page:')) return result

    const found = new Map<string, RenderViolation>()
    const widths = [1440, ...standard.widths.filter((width) => width !== 1440)]
    const tokens = standard.semanticColours
    const shots = shotMode() === 'all' || (shotMode() === 'key' && spec.key)
    for (const width of widths) {
      if (width !== 1440) {
        await page.setViewportSize({ width, height })
        await settle(page, traffic, 250, 3000)
      }
      const collected = await page.evaluate(collectPage, {
        tokens,
        maxElements: MAX_ELEMENTS,
        hiddenFamilies: PINNED_FAMILIES,
      })
      const snapshot: Snapshot = {
        ...collected,
        route: spec.route,
        theme: spec.theme,
        state: spec.state,
      }
      const measured = measureRender(snapshot, standard, {
        state: spec.state,
        checkStates: spec.checkStates,
        minRows: spec.minRows,
        optionChain: spec.optionChain,
      })
      result.widths.push({
        width,
        elements: collected.elements.length,
        truncatedAt: collected.truncatedAt,
      })
      addViolations(found, measured.violations, width)
      if (SIGNATURE_WIDTHS.has(width)) {
        const samples: RenderSamples = {
          route: spec.route,
          theme: spec.theme,
          state: spec.state,
          width,
          samples: uniqueSamples(measured.signatures),
        }
        result.signatures.push(samples)
      }
      if (VISUAL_WIDTHS.has(width) && spec.baseline && spec.state === 'loaded') {
        result.visual.push(await visualCheck(page, browser, spec, width))
      }
      if (width === 1440 && spec.key && spec.state === 'loaded') {
        result.gallery = await galleryShot(page, spec)
        result.axe = await axePass(page)
      }
      if (shots && SHOT_WIDTHS.has(width) && measured.violations.length > 0) {
        result.shots.push(await outlinedShot(page, spec, width, measured.violations))
      }
    }

    if (spec.state === 'loaded') {
      await page.setViewportSize({ width: 1440, height })
      await settle(page, traffic, 250, 3000)
      addViolations(found, await focusPass(page, standard), 1440)
      if (spec.theme === 'light')
        addViolations(found, await reducedMotionPass(page, traffic, plan, standard), 1440)
    }
    result.violations = [...found.values()]
    result.measured = true
    return result
  } finally {
    result.unmocked = [...unmocked].sort()
    result.blocked = [...blocked].sort()
    result.ms = Date.now() - started
    writeRender(result)
    await context.close().catch(() => undefined)
  }
}

function writeRender(result: RenderResult): void {
  const folder = join(OUT_DIR, 'renders')
  mkdirSync(folder, { recursive: true })
  writeFileSync(join(folder, `${result.spec.id}.json`), JSON.stringify(result))
}
