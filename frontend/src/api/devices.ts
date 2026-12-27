/**
 * Device sign-in: the session API behind the approval page (`/device`) and
 * Connected devices (`/devices`), served by `blueprints/devices.py`.
 *
 * Every route needs an OpenAlgo sign-in (no broker login), every POST
 * carries the CSRF token, and every answer is `{status: 'success', ...}` or
 * `{status: 'error', reason, message}` where `message` is a sentence written
 * for the trader. Requests go through `fetch` directly, so a refusal comes
 * back to the page as a `DevicesApiError` rather than a redirect: the
 * approval page decides itself what a signed-out browser sees.
 *
 * The pages render scopes and their labels from the server's catalogue and
 * keep no list of their own.
 */

/** One entry of the server's scope catalogue. */
export interface CatalogueScope {
  name: string
  label: string
  description: string
  /** May be granted on this server now (Trading is not when writes are off). */
  grantable: boolean
  /** Ticked when the approval page loads. Trading never is. */
  default_ticked: boolean
}

export interface Catalogue {
  scopes: CatalogueScope[]
  /** Device sign-in is on (Admin, Device sign-in). */
  device_auth_enabled: boolean
  /** "Allow devices to trade" is on (Admin, Device sign-in). */
  write_enabled: boolean
  /** The account has an API key the devices can use on the server. */
  has_api_key: boolean
  /** The password was checked within the last 10 minutes. */
  password_fresh: boolean
  /** The password confirmation also asks for the authenticator code. */
  password_needs_totp: boolean
  /** Five wrong confirmations locked approvals for 15 minutes. */
  approvals_locked: boolean
}

/** A scope the device asked for, as the approval page offers it. */
export interface RequestScope {
  name: string
  label: string
  description: string
  ticked: boolean
}

export type NetworkClass = 'local network' | 'internet' | 'unknown'

/** A pending sign-in request, as the approval page shows it. */
export interface PendingRequest {
  client_id: string
  /** What the request says it is, never verified. */
  client_name: string
  /** What the device calls itself, never verified. */
  device_name: string
  scopes: RequestScope[]
  request_ip: string
  request_network: NetworkClass | string
  /** The address the device used, or null when this server does not recognise it. */
  request_host: string | null
  host_recognised: boolean
  age_seconds: number
  expires_in: number
  same_network: boolean
  /** False on a different network: the trader types the code instead. */
  show_code: boolean
  viewer_ip: string
  viewer_network: NetworkClass | string
  /** Present only on the same network. */
  user_code?: string
}

export type DeviceVia = 'api' | 'ws' | 'refresh'

/** One signed-in device on Connected devices. */
export interface DeviceRow {
  device_id: string
  device_name: string
  client_id: string
  client_name: string
  scopes: string[]
  scope_labels: string[]
  /** Approved within the last 24 hours. */
  new: boolean
  approved_at: string
  approved_ip: string | null
  approved_network: string | null
  requested_ip: string | null
  requested_network: string | null
  last_used_at: string | null
  last_used_ip: string | null
  last_used_network: string | null
  last_used_via: DeviceVia | string | null
  /** When it signs out if it is not used. */
  lapses_at: string | null
  /** When Trading ends (grants with Trading only). */
  trading_ends_at: string | null
}

/** A device signed out in the last 30 days. */
export interface EndedDeviceRow extends DeviceRow {
  ended_at: string
  reason: string
}

export interface DeviceList {
  active: DeviceRow[]
  recent: EndedDeviceRow[]
}

export interface SignOutAllOutcome {
  signed_out: number
  signing_key_replaced: boolean
}

/** Why the server is not offering device sign-in, from its discovery document. */
export type SignInUnavailable = 'turned_off' | 'server_not_ready' | 'unknown'

/** Thrown with a sentence written for the trader. */
export class DevicesApiError extends Error {
  readonly status: number
  /** The server's reason code (`gone`, `not_fresh`, `locked`, ...), or '' when it sent none. */
  readonly reason: string
  constructor(message: string, status: number, reason = '') {
    super(message)
    this.status = status
    this.reason = reason
  }
}

const UNREACHABLE = 'Could not reach OpenAlgo. Check the connection and try again.'
const FAILED = 'That did not work. Try again in a moment.'
const BASE = '/devices/api'

async function csrfToken(): Promise<string> {
  const res = await fetch('/auth/csrf-token', { credentials: 'include' }).catch(() => null)
  const body = res?.ok ? await res.json().catch(() => null) : null
  const token = body?.csrf_token
  if (typeof token !== 'string' || !token) throw new DevicesApiError(UNREACHABLE, 0)
  return token
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response
  try {
    // react-doctor-disable-next-line react-doctor/no-fetch-response-used-without-status-check -- a failed status throws below: the check is `!res.ok || body?.status !== 'success'`, and the body is read first only for its message
    res = await fetch(`${BASE}${path}`, {
      credentials: 'include',
      ...init,
      headers: { Accept: 'application/json', ...(init?.headers ?? {}) },
    })
  } catch {
    throw new DevicesApiError(UNREACHABLE, 0)
  }
  const body = await res.json().catch(() => null)
  if (!res.ok || body?.status !== 'success') {
    const message = typeof body?.message === 'string' && body.message ? body.message : FAILED
    const reason = typeof body?.reason === 'string' ? body.reason : ''
    throw new DevicesApiError(message, res.status, reason)
  }
  return body as T
}

async function post<T>(path: string, payload: unknown = {}): Promise<T> {
  const csrf = await csrfToken()
  return request<T>(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
    body: JSON.stringify(payload),
  })
}

export const devicesApi = {
  /** The scope catalogue, both switches, the API key and the password check. */
  async catalogue(): Promise<Catalogue> {
    return request<Catalogue & { status: string }>('/catalogue')
  },

  /** A pending request by its code (a POST, so the code is not in a logged URL). */
  async lookup(userCode: string): Promise<PendingRequest> {
    const body = await post<{ request: PendingRequest }>('/request/lookup', {
      user_code: userCode,
    })
    return body.request
  },

  /** The approval page's password check: what the login form asks. */
  async confirmPassword(password: string, totpCode?: string): Promise<void> {
    await post('/confirm-password', totpCode ? { password, totp_code: totpCode } : { password })
  },

  /** Approve for the ticked scopes; `typedCode` on a different network. */
  async approve(userCode: string, scopes: string[], typedCode?: string): Promise<string> {
    const body = await post<{ message?: string }>('/request/approve', {
      user_code: userCode,
      scopes,
      ...(typedCode ? { typed_code: typedCode } : {}),
    })
    return body.message ?? ''
  },

  async deny(userCode: string): Promise<string> {
    const body = await post<{ message?: string }>('/request/deny', { user_code: userCode })
    return body.message ?? ''
  },

  async list(): Promise<DeviceList> {
    const body = await request<DeviceList & { status: string }>('/list')
    return { active: body.active ?? [], recent: body.recent ?? [] }
  },

  async signOut(deviceId: string): Promise<string> {
    const body = await post<{ message?: string }>(`/${encodeURIComponent(deviceId)}/sign-out`)
    return body.message ?? ''
  },

  /** Sign every device out; `replaceSigningKey` also replaces the signing key at once. */
  async signOutAll(replaceSigningKey: boolean): Promise<SignOutAllOutcome> {
    const body = await post<SignOutAllOutcome>('/sign-out-all', {
      replace_signing_key: replaceSigningKey,
    })
    return { signed_out: body.signed_out, signing_key_replaced: body.signing_key_replaced }
  },
}

/** The discovery document (registered even when the switch is off), or null. */
async function discovery(): Promise<{ device_sign_in?: unknown; reason?: unknown } | null> {
  try {
    const res = await fetch('/.well-known/openalgo-device', {
      credentials: 'omit',
      headers: { Accept: 'application/json' },
    })
    const body = res.ok ? await res.json().catch(() => null) : null
    return body && typeof body === 'object' ? body : null
  } catch {
    return null
  }
}

function offReasonOf(reason: unknown): 'turned_off' | 'server_not_ready' | null {
  return reason === 'turned_off' || reason === 'server_not_ready' ? reason : null
}

/**
 * Why device sign-in is off, when discovery says it is; null otherwise.
 *
 * The pages ask this first: while device sign-in is off there is nothing to
 * approve, and an older server has no session API, where a 404 before a
 * broker login counts against the trader's own address. An unreadable answer
 * is not "off", so the session API is still tried.
 */
export async function signInOffReason(): Promise<'turned_off' | 'server_not_ready' | null> {
  const body = await discovery()
  return body?.device_sign_in === false ? offReasonOf(body.reason) : null
}

/**
 * Why device sign-in is not available, read from the discovery document.
 * Used when the session API is not there at all.
 */
export async function signInUnavailableReason(): Promise<SignInUnavailable | null> {
  const body = await discovery()
  if (body?.device_sign_in === true) return null
  return offReasonOf(body?.reason) ?? 'unknown'
}

/** What a browser with no OpenAlgo sign-in learns before it is sent to the login page. */
export interface SignedOutStatus {
  signedIn: boolean
  /** The session cookie is HTTPS-only on this install, so a plain http page keeps no sign-in. */
  sessionNeedsHttps: boolean
}

export async function signedOutStatus(): Promise<SignedOutStatus> {
  try {
    const res = await fetch('/auth/session-status', { credentials: 'include' })
    const body = res.ok ? await res.json().catch(() => null) : null
    return {
      signedIn: body?.status === 'success' && body?.authenticated === true,
      sessionNeedsHttps: body?.session_needs_https === true,
    }
  } catch {
    return { signedIn: false, sessionNeedsHttps: false }
  }
}

/** The network an address is on, as the pages say it. */
export function networkPhrase(network: string | null | undefined): string {
  if (network === 'local network') return 'your local network'
  if (network === 'internet') return 'the internet'
  return 'a network this server cannot place'
}

/** The Trading scope: never ticked for the trader, whatever the device asked for. */
export const TRADING_SCOPE = 'write:orders'
