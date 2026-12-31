/**
 * The approval link a phone opened while signed out, kept for the login.
 *
 * A device shows a link such as `/device?user_code=BDKF-QRTW`. When the
 * browser that opens it is not signed in to OpenAlgo, the approval page keeps
 * the code here and sends the trader to `/login`; after the password (and the
 * login authenticator step, if set) the login page returns to the approval
 * page with the code. The code is normalised and validated before it is kept,
 * nothing else is stored, and the only place this ever returns to is
 * `/device`, built here rather than read from storage, so it cannot become an
 * open redirect (M-13).
 *
 * The rules mirror the server's `utils/device_auth/codes.py`.
 */

/** RFC 8628 section 6.1: 20 consonants, no vowels and no 0/O or 1/I. */
const USER_CODE_ALPHABET = 'BCDFGHJKLMNPQRSTVWXZ'
export const USER_CODE_LENGTH = 8
/** Longest input the server reads as a code at all. */
const MAX_RAW_LENGTH = 64
/** A device code lives 10 minutes; a remembered code no longer. */
const KEEP_MS = 10 * 60 * 1000

export const DEVICE_RETURN_KEY = 'openalgo.deviceReturn'

/**
 * Uppercase, drop every character outside the alphabet, require 8 left.
 *
 * @returns The 8 alphabet characters, or null.
 */
export function normalizeUserCode(raw: unknown): string | null {
  if (typeof raw !== 'string' || raw.length > MAX_RAW_LENGTH) return null
  const kept = [...raw.toUpperCase()].filter((c) => USER_CODE_ALPHABET.includes(c)).join('')
  return kept.length === USER_CODE_LENGTH ? kept : null
}

/** The alphabet characters of `raw`, uppercased, at most 8: what the code boxes hold. */
export function userCodeCharacters(raw: string): string {
  return [...raw.toUpperCase()]
    .filter((c) => USER_CODE_ALPHABET.includes(c))
    .slice(0, USER_CODE_LENGTH)
    .join('')
}

/** `BDKFQRTW` shown as `BDKF-QRTW`. */
export function formatUserCode(normalized: string): string {
  return `${normalized.slice(0, 4)}-${normalized.slice(4)}`
}

/**
 * Keep a code for the return after login.
 *
 * @returns True when the code was valid and could be kept.
 */
export function rememberDeviceCode(raw: string): boolean {
  const code = normalizeUserCode(raw)
  if (!code) return false
  try {
    sessionStorage.setItem(DEVICE_RETURN_KEY, JSON.stringify({ code, at: Date.now() }))
    return true
  } catch {
    return false
  }
}

/**
 * Where the login should go next for a remembered code, used once.
 *
 * @returns `/device?user_code=XXXX-XXXX`, or null when nothing valid and
 *   recent was kept.
 */
export function takeDeviceReturn(): string | null {
  let stored: string | null
  try {
    stored = sessionStorage.getItem(DEVICE_RETURN_KEY)
    sessionStorage.removeItem(DEVICE_RETURN_KEY)
  } catch {
    return null
  }
  if (!stored) return null
  let parsed: unknown
  try {
    parsed = JSON.parse(stored)
  } catch {
    return null
  }
  if (!parsed || typeof parsed !== 'object') return null
  const { code, at } = parsed as { code?: unknown; at?: unknown }
  const normalized = normalizeUserCode(code)
  if (!normalized || typeof at !== 'number') return null
  const age = Date.now() - at
  if (age < 0 || age > KEEP_MS) return null
  return `/device?user_code=${formatUserCode(normalized)}`
}
