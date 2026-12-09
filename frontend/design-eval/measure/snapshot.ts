/** A rectangle in CSS pixels, in document coordinates. */
export interface Box {
  x: number
  y: number
  w: number
  h: number
}

/** The computed style of one element, as the measurements need it. Lengths are in px. */
export interface Styles {
  display: string
  position: string
  visibility: string
  opacity: number
  color: string
  bg: string
  bgImage: boolean
  borderColor: [string, string, string, string]
  borderWidth: [number, number, number, number]
  outlineStyle: string
  outlineWidth: number
  outlineColor: string
  fontSize: number
  fontWeight: number
  fontFamily: string
  lineHeight: number | null
  fontVariantNumeric: string
  fontFeatureSettings: string
  textAlign: string
  justifyContent: string
  flexDirection: string
  alignItems: string
  padding: [number, number, number, number]
  margin: [number, number, number, number]
  rowGap: number | null
  columnGap: number | null
  radius: [number, number, number, number]
  shadow: string
  zIndex: number | null
  overflowX: string
  overflowY: string
  textOverflow: string
  whiteSpace: string
  transitionDuration: number[]
  transitionProperty: string
  animationName: string
  animationDuration: number[]
  animationIterationCount: string
}

/** One rendered element. `p` is the index of its nearest collected ancestor, or -1. */
export interface ElementSnap {
  i: number
  p: number
  tag: string
  sel: string
  /** The app components that rendered it, nearest first, the page last. */
  owners?: string[]
  slot?: string
  variant?: string
  size?: string
  role?: string
  box: Box
  /** An svg's CSS width and height, which a rotation does not change. */
  cssSize?: { w: number; h: number }
  text?: string
  textBox?: Box
  /** The lines its own text wraps onto, when more than one. */
  textLines?: number
  title?: string
  label?: string
  /** `data-state` of a Radix control, such as `active` on a selected tab. */
  dataState?: string
  busy?: boolean
  /** The computed colour of an empty field's placeholder. */
  placeholder?: string
  fixed: boolean
  interactive: boolean
  focusable: boolean
  disabled: boolean
  inlineLink: boolean
  inToaster: boolean
  inChart: boolean
  cell?: 'td' | 'th'
  scroll: { sw: number; cw: number; sh: number; ch: number }
  s: Styles
}

/** A CSS animation or transition running when the page was read. */
export interface RunningAnimation {
  kind: 'animation' | 'transition'
  name: string
  durationMs: number
  infinite: boolean
  properties: string[]
  sel: string
  owners?: string[]
  box: Box
}

/** What one render of one page at one width and theme looked like. */
export interface Snapshot {
  route: string
  url: string
  theme: string
  state: string
  width: number
  height: number
  docScrollWidth: number
  docClientWidth: number
  docScrollHeight: number
  /** Each colour token resolved in the active theme; null when it resolves to nothing. */
  tokens: Record<string, string | null>
  elements: ElementSnap[]
  animations: RunningAnimation[]
  truncatedAt?: number
  /** The page component most of the view was rendered by. */
  page?: string
}
