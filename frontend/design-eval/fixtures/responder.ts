/** The data a page was given: realistic rows, none, never an answer, or a failed read. */
export type PageState = 'loaded' | 'empty' | 'loading' | 'error'

/** Who the fake server says is signed in. */
export type Session = 'broker' | 'user' | 'anonymous'

export interface FixtureEntry {
  loaded: unknown
  empty?: unknown
  status?: number
  /** A read the app waits for before it renders any page, so it is never held. */
  boot?: boolean
}

/** Endpoint fixtures keyed `METHOD /path`; a `*` stands for one path segment. */
export type Fixtures = Record<string, FixtureEntry>

export interface FixtureSet {
  sessions: Record<Session, unknown>
  endpoints: Fixtures
  errorBody: unknown
}

export type Reply =
  | { kind: 'continue' }
  | { kind: 'abort' }
  | { kind: 'hold' }
  | { kind: 'json'; status: number; body: unknown; key?: string }

export interface RequestFacts {
  method: string
  url: string
  isDocument: boolean
}

export interface RenderPlan {
  appOrigin: string
  session: Session
  state: PageState
  /** The endpoints whose answer this page's state changes. */
  dataKeys: readonly string[]
  /** Holds every endpoint with a fixture, so any page stays in its loading state. */
  holdData?: boolean
}

const SESSION_PATH = '/auth/session-status'
const FALLBACK = { status: 'success', data: [] }

function keyMatches(pattern: string, key: string): boolean {
  const [patternMethod, patternPath] = pattern.split(' ')
  const [method, path] = key.split(' ')
  if (patternMethod !== method) return false
  const want = patternPath.split('/')
  const got = path.split('/')
  if (want.length !== got.length) return false
  return want.every((part, index) => part === '*' || part === got[index])
}

/** The fixture key for a request: an exact entry first, then the first pattern that fits. */
export function fixtureKey(endpoints: Fixtures, method: string, path: string): string | undefined {
  const key = `${method.toUpperCase()} ${path}`
  if (key in endpoints) return key
  return Object.keys(endpoints).find((pattern) => pattern.includes('*') && keyMatches(pattern, key))
}

/** Whether a URL is the suite's own build server answering for a file in the build. */
export function isBuildAsset(url: URL, appOrigin: string): boolean {
  return url.origin === appOrigin && /\.[a-z0-9]+$/i.test(url.pathname)
}

/**
 * What the fake backend answers. Nothing leaves the suite's own origin: any
 * other host or port, a live OpenAlgo on this machine included, is refused.
 */
export function reply(fixtures: FixtureSet, request: RequestFacts, plan: RenderPlan): Reply {
  const url = new URL(request.url)
  if (url.protocol === 'data:' || url.protocol === 'blob:') return { kind: 'continue' }
  if (url.origin !== plan.appOrigin) return { kind: 'abort' }
  if (request.isDocument || isBuildAsset(url, plan.appOrigin)) return { kind: 'continue' }
  if (url.pathname.startsWith('/socket.io')) return { kind: 'abort' }
  if (url.pathname === SESSION_PATH) {
    return {
      kind: 'json',
      status: 200,
      body: fixtures.sessions[plan.session],
      key: `GET ${SESSION_PATH}`,
    }
  }
  const key = fixtureKey(fixtures.endpoints, request.method, url.pathname)
  if (key && plan.holdData && !fixtures.endpoints[key].boot) return { kind: 'hold' }
  if (key && plan.dataKeys.includes(key)) {
    if (plan.state === 'loading') return { kind: 'hold' }
    if (plan.state === 'error') return { kind: 'json', status: 500, body: fixtures.errorBody, key }
  }
  if (!key) return { kind: 'json', status: 200, body: FALLBACK }
  const entry = fixtures.endpoints[key]
  const body =
    plan.state === 'empty' && plan.dataKeys.includes(key) && 'empty' in entry
      ? entry.empty
      : entry.loaded
  return { kind: 'json', status: entry.status ?? 200, body, key }
}
