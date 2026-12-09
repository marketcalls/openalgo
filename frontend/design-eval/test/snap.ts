import type { Box, ElementSnap, Snapshot, Styles } from '../measure/snapshot.ts'
import { loadStandard } from '../measure/standard.ts'
import { Tree } from '../measure/tree.ts'
import type { RenderInput } from '../measure/violation.ts'

export const standard = loadStandard()

export const WHITE = 'oklch(1 0 0)'
export const INK = 'oklch(0.145 0 0)'

export function styles(overrides: Partial<Styles> = {}): Styles {
  return {
    display: 'block',
    position: 'static',
    visibility: 'visible',
    opacity: 1,
    color: INK,
    bg: 'rgba(0, 0, 0, 0)',
    bgImage: false,
    borderColor: [INK, INK, INK, INK],
    borderWidth: [0, 0, 0, 0],
    outlineStyle: 'none',
    outlineWidth: 0,
    outlineColor: INK,
    fontSize: 14,
    fontWeight: 400,
    fontFamily: 'ui-sans-serif, system-ui, sans-serif',
    lineHeight: 20,
    fontVariantNumeric: 'normal',
    fontFeatureSettings: 'normal',
    textAlign: 'start',
    justifyContent: 'normal',
    flexDirection: 'row',
    alignItems: 'normal',
    padding: [0, 0, 0, 0],
    margin: [0, 0, 0, 0],
    rowGap: null,
    columnGap: null,
    radius: [0, 0, 0, 0],
    shadow: 'none',
    zIndex: null,
    overflowX: 'visible',
    overflowY: 'visible',
    textOverflow: 'clip',
    whiteSpace: 'normal',
    transitionDuration: [0],
    transitionProperty: 'all',
    animationName: 'none',
    animationDuration: [0],
    animationIterationCount: '1',
    ...overrides,
  }
}

export type Spec = Omit<Partial<ElementSnap>, 's'> & { s?: Partial<Styles> }

/**
 * A page from a list of element specs. Element 0 is the white page itself;
 * every other element's parent defaults to it.
 */
export function page(specs: Spec[], extra: Partial<Snapshot> = {}): Snapshot {
  const root: ElementSnap = element(
    { tag: 'body', box: box(0, 0, 1440, 900), s: { bg: WHITE } },
    0,
    -1
  )
  const elements = [root, ...specs.map((spec, index) => element(spec, index + 1, 0))]
  return {
    route: '/test',
    url: '/test',
    theme: 'light',
    state: 'loaded',
    width: 1440,
    height: 900,
    docScrollWidth: 1440,
    docClientWidth: 1440,
    docScrollHeight: 900,
    tokens: { background: WHITE, foreground: INK },
    elements,
    animations: [],
    ...extra,
  }
}

function element(spec: Spec, index: number, parent: number): ElementSnap {
  const { s, ...rest } = spec
  return {
    i: index,
    p: parent,
    tag: 'div',
    sel: `el${index}`,
    box: box(0, 0, 100, 20),
    fixed: false,
    interactive: false,
    focusable: false,
    disabled: false,
    inlineLink: false,
    inToaster: false,
    inChart: false,
    scroll: { sw: 0, cw: 0, sh: 0, ch: 0 },
    ...rest,
    s: styles(s),
  }
}

export function box(x: number, y: number, w: number, h: number): Box {
  return { x, y, w, h }
}

export function input(snapshot: Snapshot): RenderInput {
  return { snapshot, tree: new Tree(snapshot.elements), standard }
}
