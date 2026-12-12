import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  DEVICE_RETURN_KEY,
  formatUserCode,
  normalizeUserCode,
  rememberDeviceCode,
  takeDeviceReturn,
} from './deviceReturn'

// A phone that opens the approval link while signed out keeps the code for
// the login and comes back to /device afterwards. Only a valid code is kept,
// only /device is ever returned to, and only once (M-13).

beforeEach(() => {
  sessionStorage.clear()
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  vi.useRealTimers()
  sessionStorage.clear()
})

describe('normalizeUserCode', () => {
  it('accepts the code in any case, spacing or hyphenation', () => {
    expect(normalizeUserCode('BDKF-QRTW')).toBe('BDKFQRTW')
    expect(normalizeUserCode('bdkf qrtw')).toBe('BDKFQRTW')
    expect(normalizeUserCode('bdkfqrtw')).toBe('BDKFQRTW')
  })

  it('drops characters outside the alphabet rather than mapping them', () => {
    // Vowels and digits are not in the alphabet, so they make a code too short.
    expect(normalizeUserCode('BDKF-QRT0')).toBeNull()
    expect(normalizeUserCode('ABCD-EFGH')).toBeNull()
  })

  it('refuses anything that is not eight letters of the alphabet', () => {
    for (const raw of ['', 'BDKF', 'BDKF-QRTW-X', '//evil.example', '/dashboard', null, 12]) {
      expect(normalizeUserCode(raw)).toBeNull()
    }
    expect(normalizeUserCode(`BDKFQRTW${' '.repeat(80)}`)).toBeNull()
  })

  it('formats as two groups of four', () => {
    expect(formatUserCode('BDKFQRTW')).toBe('BDKF-QRTW')
  })
})

describe('rememberDeviceCode and takeDeviceReturn', () => {
  it('remembers a valid code and returns to the approval page with it, once', () => {
    expect(rememberDeviceCode('bdkf qrtw')).toBe(true)
    expect(takeDeviceReturn()).toBe('/device?user_code=BDKF-QRTW')
    expect(takeDeviceReturn()).toBeNull()
  })

  it('stores nothing for an invalid code', () => {
    expect(rememberDeviceCode('//evil.example')).toBe(false)
    expect(rememberDeviceCode('/dashboard')).toBe(false)
    expect(sessionStorage.length).toBe(0)
    expect(takeDeviceReturn()).toBeNull()
  })

  it('stores only the normalised code, never the raw input', () => {
    rememberDeviceCode('bdkf-qrtw')
    const stored = sessionStorage.getItem(DEVICE_RETURN_KEY) ?? ''
    expect(stored).toContain('BDKFQRTW')
    expect(stored).not.toContain('bdkf')
  })

  it('returns nowhere for anything else found in storage', () => {
    for (const planted of [
      '//evil.example',
      '/dashboard',
      'https://evil.example/device',
      JSON.stringify({ code: '//evil.example', at: Date.now() }),
      JSON.stringify({ code: 'BDKFQRTW', at: 'now' }),
      '{not json',
    ]) {
      sessionStorage.setItem(DEVICE_RETURN_KEY, planted)
      expect(takeDeviceReturn()).toBeNull()
      expect(sessionStorage.getItem(DEVICE_RETURN_KEY)).toBeNull()
    }
  })

  it('forgets a code once it is older than a device code lives', () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-11-28T10:00:00Z'))
    rememberDeviceCode('BDKF-QRTW')
    vi.setSystemTime(new Date('2026-11-28T10:10:01Z'))
    expect(takeDeviceReturn()).toBeNull()
  })

  it('survives storage that throws', () => {
    const blocked = () => {
      throw new Error('blocked')
    }
    vi.stubGlobal('sessionStorage', { getItem: blocked, setItem: blocked, removeItem: blocked })
    expect(rememberDeviceCode('BDKF-QRTW')).toBe(false)
    expect(takeDeviceReturn()).toBeNull()
  })
})
