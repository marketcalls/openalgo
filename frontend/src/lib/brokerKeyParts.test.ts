import { describe, expect, it } from 'vitest'
import type { BrokerKeyField } from '@/api/broker-config'
import { draftName, partsProblem, typedKey } from './brokerKeyParts'

const DHAN_KEY: BrokerKeyField = {
  key: 'api_key',
  label: 'Client ID and API Key',
  hint: 'Your Dhan Client ID and the API key of your Dhan app.',
  parts: [
    { label: 'Client ID', hint: 'Your Dhan Client ID.' },
    { label: 'API Key', hint: 'The API key of your Dhan app.' },
  ],
  secret: false,
  required: true,
  saved: null,
}
const PLAIN_KEY: BrokerKeyField = { ...DHAN_KEY, label: 'API Key', parts: undefined }

describe('A broker key typed in boxes', () => {
  it('joins the parts in order, as the broker reads them', () => {
    const drafts = { [draftName(DHAN_KEY, 1)]: ' key ', [draftName(DHAN_KEY, 0)]: 'client' }
    expect(typedKey(DHAN_KEY, drafts)).toBe('client:::key')
    expect(partsProblem(DHAN_KEY, drafts, 'Dhan')).toBeNull()
  })

  it('sends nothing when no part is typed, which keeps the saved key', () => {
    expect(typedKey(DHAN_KEY, { [draftName(DHAN_KEY, 0)]: '  ' })).toBe('')
    expect(partsProblem(DHAN_KEY, {}, 'Dhan')).toBeNull()
  })

  it('names the part still empty', () => {
    expect(partsProblem(DHAN_KEY, { [draftName(DHAN_KEY, 0)]: 'client' }, 'Dhan')).toBe(
      'Enter the API Key too. Dhan needs the Client ID and API Key together.'
    )
  })

  it('reads a key in one box as typed', () => {
    expect(draftName(PLAIN_KEY)).toBe('api_key')
    expect(typedKey(PLAIN_KEY, { api_key: ' abc ' })).toBe('abc')
    expect(partsProblem(PLAIN_KEY, { api_key: 'a:::b' }, 'Zerodha')).toBeNull()
  })
})
