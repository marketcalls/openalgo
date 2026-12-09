import type { Box, ElementSnap, RunningAnimation, Snapshot, Styles } from '../measure/snapshot.ts'

export interface CollectOptions {
  tokens: string[]
  maxElements: number
  /** Families the suite put in front of the page's own, left out of what is reported. */
  hiddenFamilies?: string[]
}

export type CollectedPage = Pick<
  Snapshot,
  | 'url'
  | 'width'
  | 'height'
  | 'docScrollWidth'
  | 'docClientWidth'
  | 'docScrollHeight'
  | 'tokens'
  | 'elements'
  | 'animations'
  | 'truncatedAt'
  | 'page'
>

/**
 * Reads the computed style and box of every visible element on the page.
 *
 * Runs inside the browser through `page.evaluate`, which sends this function
 * as source text, so it may use nothing from its module: every helper lives
 * inside it.
 *
 * Chart internals are marked and left to their library: Plotly's, and the
 * openalgo-charts widget (`.oac-widget`, 2.7.5), which builds its own DOM and
 * sets its text in the system UI font, so its layout differs by OS.
 *
 * It records the running animations, then finishes each finite one and holds
 * each infinite one at its first frame before reading boxes, so a spinner's
 * box does not depend on the moment it was read.
 */
export function collectPage(options: CollectOptions): CollectedPage {
  const CHART_SELECTOR = '.js-plotly-plot, canvas, [data-design-chart], .oac-widget'
  const hidden = new Set(options.hiddenFamilies ?? [])
  const ownFamily = (value: string): string =>
    value
      .split(',')
      .map((part) => part.trim())
      .filter((part) => !hidden.has(part.replace(/^"|"$/g, '')))
      .join(', ')
  const lookup = (
    window as unknown as {
      __designEvalOwners?: (el: Element) => string[] & { page?: string }
    }
  ).__designEvalOwners
  const pageVotes = new Map<string, number>()
  const ownersOf = (el: Element): string[] | undefined => {
    const found = lookup?.(el)
    if (found?.page) pageVotes.set(found.page, (pageVotes.get(found.page) ?? 0) + 1)
    return found?.length ? [...found] : undefined
  }
  const px = (value: string): number => {
    const parsed = Number.parseFloat(value)
    return Number.isFinite(parsed) ? parsed : 0
  }
  const maybePx = (value: string): number | null => {
    const parsed = Number.parseFloat(value)
    return Number.isFinite(parsed) ? parsed : null
  }
  const durations = (value: string): number[] =>
    value.split(',').map((part) => {
      const text = part.trim()
      return text.endsWith('ms') ? px(text) : px(text) * 1000
    })
  const round = (value: number): number => Math.round(value * 10) / 10
  const docBox = (rect: DOMRect): Box => ({
    x: round(rect.left + window.scrollX),
    y: round(rect.top + window.scrollY),
    w: round(rect.width),
    h: round(rect.height),
  })
  const describe = (el: Element): string => {
    const parts: string[] = []
    let node: Element | null = el
    for (let depth = 0; node && depth < 3 && node !== document.body; depth += 1) {
      let part = node.tagName.toLowerCase()
      const stableId = node.id && !/\d|_r_/.test(node.id) ? node.id : ''
      if (stableId) part += `#${stableId}`
      const slot = node.getAttribute('data-slot')
      if (slot) part += `[data-slot=${slot}]`
      const parent: Element | null = node.parentElement
      if (parent) {
        const same = [...parent.children].filter((child) => child.tagName === node?.tagName)
        if (same.length > 1) part += `:nth-of-type(${same.indexOf(node) + 1})`
      }
      parts.unshift(part)
      if (stableId) break
      node = parent
    }
    return parts.join(' > ')
  }
  const ownText = (el: Element): { text: string; box?: Box; lines?: number } => {
    let text = ''
    const tops = new Set<number>()
    let left = Number.POSITIVE_INFINITY
    let top = Number.POSITIVE_INFINITY
    let right = Number.NEGATIVE_INFINITY
    let bottom = Number.NEGATIVE_INFINITY
    for (const child of el.childNodes) {
      if (child.nodeType !== Node.TEXT_NODE) continue
      const data = (child.textContent ?? '').replace(/\s+/g, ' ')
      if (!data.trim()) continue
      text += data
      const range = document.createRange()
      range.selectNodeContents(child)
      for (const rect of range.getClientRects()) {
        if (rect.width === 0 || rect.height === 0) continue
        tops.add(Math.round(rect.top))
        left = Math.min(left, rect.left)
        top = Math.min(top, rect.top)
        right = Math.max(right, rect.right)
        bottom = Math.max(bottom, rect.bottom)
      }
    }
    const trimmed = text.trim()
    if (!trimmed || !Number.isFinite(left)) return { text: trimmed }
    return {
      text: trimmed.slice(0, 160),
      lines: tops.size,
      box: {
        x: round(left + window.scrollX),
        y: round(top + window.scrollY),
        w: round(right - left),
        h: round(bottom - top),
      },
    }
  }
  const INTERACTIVE_ROLES = new Set([
    'button',
    'link',
    'tab',
    'menuitem',
    'menuitemcheckbox',
    'menuitemradio',
    'checkbox',
    'switch',
    'radio',
    'option',
    'combobox',
    'slider',
  ])
  const SKIP = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'LINK', 'META', 'HEAD', 'TITLE'])
  const isInteractive = (el: Element, role: string | null): boolean => {
    const tag = el.tagName
    if (tag === 'A') return el.hasAttribute('href')
    if (tag === 'BUTTON' || tag === 'SELECT' || tag === 'TEXTAREA' || tag === 'SUMMARY') return true
    if (tag === 'INPUT') return (el as HTMLInputElement).type !== 'hidden'
    if (role && INTERACTIVE_ROLES.has(role)) return true
    return false
  }
  const isDisabled = (el: Element): boolean =>
    (el as HTMLButtonElement).disabled === true ||
    el.closest('[aria-disabled="true"], fieldset[disabled], [data-disabled]') !== null

  const styleOf = (cs: CSSStyleDeclaration): Styles => ({
    display: cs.display,
    position: cs.position,
    visibility: cs.visibility,
    opacity: px(cs.opacity),
    color: cs.color,
    bg: cs.backgroundColor,
    bgImage: cs.backgroundImage !== 'none',
    borderColor: [cs.borderTopColor, cs.borderRightColor, cs.borderBottomColor, cs.borderLeftColor],
    borderWidth: [
      cs.borderTopStyle === 'none' ? 0 : px(cs.borderTopWidth),
      cs.borderRightStyle === 'none' ? 0 : px(cs.borderRightWidth),
      cs.borderBottomStyle === 'none' ? 0 : px(cs.borderBottomWidth),
      cs.borderLeftStyle === 'none' ? 0 : px(cs.borderLeftWidth),
    ],
    outlineStyle: cs.outlineStyle,
    outlineWidth: px(cs.outlineWidth),
    outlineColor: cs.outlineColor,
    fontSize: px(cs.fontSize),
    fontWeight: px(cs.fontWeight),
    fontFamily: ownFamily(cs.fontFamily),
    lineHeight: maybePx(cs.lineHeight),
    fontVariantNumeric: cs.fontVariantNumeric,
    fontFeatureSettings: cs.fontFeatureSettings,
    textAlign: cs.textAlign,
    justifyContent: cs.justifyContent,
    flexDirection: cs.flexDirection,
    alignItems: cs.alignItems,
    padding: [px(cs.paddingTop), px(cs.paddingRight), px(cs.paddingBottom), px(cs.paddingLeft)],
    margin: [px(cs.marginTop), px(cs.marginRight), px(cs.marginBottom), px(cs.marginLeft)],
    rowGap: maybePx(cs.rowGap),
    columnGap: maybePx(cs.columnGap),
    radius: [
      px(cs.borderTopLeftRadius),
      px(cs.borderTopRightRadius),
      px(cs.borderBottomRightRadius),
      px(cs.borderBottomLeftRadius),
    ],
    shadow: cs.boxShadow,
    zIndex: cs.zIndex === 'auto' ? null : px(cs.zIndex),
    overflowX: cs.overflowX,
    overflowY: cs.overflowY,
    textOverflow: cs.textOverflow,
    whiteSpace: cs.whiteSpace,
    transitionDuration: durations(cs.transitionDuration),
    transitionProperty: cs.transitionProperty,
    animationName: cs.animationName,
    animationDuration: durations(cs.animationDuration),
    animationIterationCount: cs.animationIterationCount,
  })

  interface Context {
    parent: number
    opacity: number
    fixed: boolean
    title?: string
  }

  const animations: RunningAnimation[] = []
  const running = document.getAnimations().filter((item) => item.playState === 'running')
  for (const animation of running) {
    const effect = animation.effect as KeyframeEffect | null
    const target = effect?.target
    if (!effect || !target) continue
    const timing = effect.getTiming()
    const properties = new Set<string>()
    for (const frame of effect.getKeyframes()) {
      for (const key of Object.keys(frame)) {
        if (!['offset', 'easing', 'composite', 'computedOffset'].includes(key)) properties.add(key)
      }
    }
    const kind = 'animationName' in animation ? 'animation' : 'transition'
    animations.push({
      kind,
      name:
        kind === 'animation'
          ? String((animation as CSSAnimation).animationName)
          : String((animation as CSSTransition).transitionProperty),
      durationMs: typeof timing.duration === 'number' ? timing.duration : 0,
      infinite: timing.iterations === Number.POSITIVE_INFINITY,
      properties: [...properties],
      sel: describe(target),
      owners: ownersOf(target),
      box: docBox(target.getBoundingClientRect()),
    })
  }

  if (options.maxElements > 0) {
    for (const animation of running) {
      if (animation.effect?.getTiming().iterations === Number.POSITIVE_INFINITY) {
        animation.currentTime = 0
        animation.pause()
      } else {
        animation.finish()
      }
    }
  }

  const elements: ElementSnap[] = []
  let truncatedAt: number | undefined
  const visit = (el: Element, context: Context): void => {
    if (SKIP.has(el.tagName)) return
    if (truncatedAt !== undefined) return
    const cs = getComputedStyle(el)
    if (cs.display === 'none') return
    const tag = el.tagName.toLowerCase()
    const inSvg = el instanceof SVGElement && tag !== 'svg'
    if (inSvg) return
    const rect = el.getBoundingClientRect()
    const opacity = context.opacity * px(cs.opacity)
    const fixed = context.fixed || cs.position === 'fixed' || cs.position === 'sticky'
    const title = el.getAttribute('title') ?? context.title
    const visible =
      rect.width > 0 && rect.height > 0 && cs.visibility === 'visible' && opacity > 0.01
    let index = context.parent
    if (visible) {
      if (elements.length >= options.maxElements) {
        truncatedAt = elements.length
        return
      }
      const role = el.getAttribute('role')
      const { text, box: textBox, lines } = ownText(el)
      const parentText = el.parentElement ? ownText(el.parentElement).text : ''
      const interactive = isInteractive(el, role)
      const styles = styleOf(cs)
      styles.opacity = round(opacity * 100) / 100
      const snap: ElementSnap = {
        i: elements.length,
        p: context.parent,
        tag,
        sel: describe(el),
        owners: ownersOf(el),
        box: docBox(rect),
        ...(tag === 'svg' && { cssSize: { w: round(px(cs.width)), h: round(px(cs.height)) } }),
        fixed,
        interactive,
        focusable: (el as HTMLElement).tabIndex >= 0 && !isDisabled(el),
        disabled: interactive && isDisabled(el),
        inlineLink: tag === 'a' && cs.display === 'inline' && parentText.length > 0,
        inToaster: el.closest('[data-sonner-toaster]') !== null,
        inChart: el.closest(CHART_SELECTOR) !== null,
        scroll: {
          sw: el.scrollWidth,
          cw: el.clientWidth,
          sh: el.scrollHeight,
          ch: el.clientHeight,
        },
        s: styles,
      }
      const slot = el.getAttribute('data-slot')
      if (slot) snap.slot = slot
      const variant = el.getAttribute('data-variant')
      if (variant) snap.variant = variant
      const size = el.getAttribute('data-size')
      if (size) snap.size = size
      if (role) snap.role = role
      if (text) snap.text = text
      if (textBox) snap.textBox = textBox
      if (lines && lines > 1) snap.textLines = lines
      if (title) snap.title = title
      const label = el.getAttribute('aria-label')
      if (label) snap.label = label
      const dataState = el.getAttribute('data-state')
      if (dataState) snap.dataState = dataState
      if (el.getAttribute('aria-busy') === 'true') snap.busy = true
      if ((tag === 'input' || tag === 'textarea') && el.getAttribute('placeholder')) {
        if (!(el as HTMLInputElement).value)
          snap.placeholder = getComputedStyle(el, '::placeholder').color
      }
      if (tag === 'td' || role === 'cell' || role === 'gridcell') snap.cell = 'td'
      if (tag === 'th' || role === 'columnheader') snap.cell = 'th'
      elements.push(snap)
      index = snap.i
    }
    for (const child of el.children) visit(child, { parent: index, opacity, fixed, title })
  }
  visit(document.documentElement, { parent: -1, opacity: 1, fixed: false })

  const tokens: Record<string, string | null> = {}
  const host = document.createElement('div')
  host.style.color = 'rgb(1, 2, 3)'
  const probe = document.createElement('div')
  host.appendChild(probe)
  document.body.appendChild(host)
  for (const name of options.tokens) {
    probe.style.color = `var(--${name})`
    const value = getComputedStyle(probe).color
    tokens[name] = value === 'rgb(1, 2, 3)' ? null : value
  }
  host.remove()

  return {
    url: location.pathname + location.search,
    width: window.innerWidth,
    height: window.innerHeight,
    docScrollWidth: document.documentElement.scrollWidth,
    docClientWidth: document.documentElement.clientWidth,
    docScrollHeight: document.documentElement.scrollHeight,
    tokens,
    elements,
    animations,
    truncatedAt,
    page: [...pageVotes.entries()].sort((a, b) => b[1] - a[1])[0]?.[0],
  }
}
