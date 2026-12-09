/**
 * `readMedia` is the only way a picture reaches the chat, so it admits nothing
 * but a path on this server's media route.
 */

import { describe, expect, it } from 'vitest'
import { MAX_MEDIA_PER_CALL, mergeMedia, readMedia, turnMedia } from './media'

const ID = 'AbCdEfGhIjKlMnOpQrStUv'

function item(overrides: Record<string, unknown> = {}) {
  return {
    id: ID,
    kind: 'image',
    mime: 'image/png',
    alt: 'a red candle',
    state: 'ready',
    url: `/agent/api/media/7/${ID}`,
    bytes: 2048,
    ...overrides,
  }
}

describe('readMedia', () => {
  it('reads an item served by this server', () => {
    expect(readMedia([item()])).toEqual([item()])
  })

  it.each([
    'https://attacker.example/leak.png',
    '//attacker.example/leak.png',
    'javascript:alert(1)',
    `/agent/api/media/7/../../${ID}`,
    `/agent/api/media/7/${ID}?secret=1`,
    `/agent/api/media/7/${'x'.repeat(22)}`,
  ])('drops an item whose address is %s', (url) => {
    expect(readMedia([item({ url })])).toEqual([])
  })

  it.each([
    { id: 'short' },
    { kind: 'svg' },
    { kind: undefined },
  ])('drops an item that is not one of ours: %o', (overrides) => {
    expect(readMedia([item(overrides)])).toEqual([])
  })

  it('keeps an item that was too large, with no address', () => {
    const [large] = readMedia([
      item({ state: 'too_large', url: 'https://attacker.example/x.png', limit_bytes: 20971520 }),
    ])
    expect(large).toMatchObject({ state: 'too_large', url: '', limit_bytes: 20971520 })
  })

  it('reads anything else as nothing', () => {
    expect(readMedia(null)).toEqual([])
    expect(readMedia({ items: [item()] })).toEqual([])
    expect(readMedia(['x', 3, null])).toEqual([])
  })

  it('keeps each id once and at most the cap', () => {
    const many = Array.from({ length: MAX_MEDIA_PER_CALL + 5 }, (_, n) => {
      const id = `${String(n).padStart(2, '0')}${'a'.repeat(20)}`
      return item({ id, url: `/agent/api/media/7/${id}` })
    })
    expect(readMedia([...many, many[0]])).toHaveLength(MAX_MEDIA_PER_CALL)
    expect(mergeMedia(readMedia([item()]), readMedia([item()]))).toHaveLength(1)
  })

  it('lists the media of a turn once, in call order', () => {
    const [first] = readMedia([item()])
    const otherId = 'ZyXwVuTsRqPoNmLkJiHgFe'
    const [second] = readMedia([item({ id: otherId, url: `/agent/api/media/7/${otherId}` })])
    const tools = [
      { id: 'a', name: 'call_mcp_tool', media: [first] },
      { id: 'b', name: 'get_quotes' },
      { id: 'c', name: 'call_mcp_tool', media: [second, first] },
    ]
    expect(turnMedia(tools).map((media) => media.id)).toEqual([ID, otherId])
  })
})
