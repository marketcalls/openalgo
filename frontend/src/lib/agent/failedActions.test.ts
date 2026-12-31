import { describe, expect, it } from 'vitest'
import { failedActions, failureOf } from './failedActions'

describe('failed actions', () => {
  it("says an order the server marked failed, in the reason it gave, on an API model's step and an engine's", () => {
    expect(
      failedActions([
        {
          id: 'a',
          name: 'place_order',
          writes: true,
          ok: true,
          failed: true,
          reason: 'Margin is short by 1,200.',
        },
        {
          id: 'b',
          name: 'mcp__openalgo__cancel_order',
          writes: true,
          ok: true,
          failed: true,
          reason: 'Margin is short by 1,200.',
        },
        { id: 'c', name: 'close_position', writes: true, ok: false, failed: true },
      ])
    ).toEqual([
      { id: 'a', text: 'Place order did not go through. Margin is short by 1,200.' },
      { id: 'b', text: 'Cancel order did not go through. Margin is short by 1,200.' },
      { id: 'c', text: 'Close position did not go through. It returned an error.' },
    ])
  })

  it('reads nothing from the result: a refusal the server did not mark stays hidden', () => {
    const wrapped = [
      '<tool_result tool="place_order">',
      JSON.stringify({ ok: false, status: 'error', message: 'Margin is short.' }),
      '</tool_result>',
    ].join('\n')

    expect(
      failedActions([{ id: 'a', name: 'place_order', writes: true, ok: true, result: wrapped }])
    ).toEqual([])
  })

  it.each([
    'request_mcp_action',
    'routine_manage',
    'routine_code',
    'routine_resume',
    'routine_delete',
    'save_python_strategy',
    'save_openscript',
    'save_flow',
  ])('says a %s call that changed nothing because it failed', (name) => {
    const failed = failedActions([{ id: 'a', name, writes: true, ok: true, failed: true }])

    expect(failed).toHaveLength(1)
    expect(failed[0].text).toMatch(/did not go through\. It returned an error\.$/)
  })

  it('leaves out calls that went through and reads that failed', () => {
    expect(
      failedActions([
        { id: 'a', name: 'place_order', writes: true, ok: true, failed: false },
        { id: 'b', name: 'get_funds', ok: false, failed: true, reason: 'x' },
        { id: 'c', name: 'place_order', writes: true, ok: false, loaded: true },
        { id: 'd', name: 'place_order', writes: true },
        { id: 'e', name: 'place_order', writes: true, ok: false, declined: true },
      ])
    ).toEqual([])
  })
})

describe('the failure a frame or a stored call carries', () => {
  it.each([
    [
      { failed: true, reason: 'Margin is short.' },
      { failed: true, reason: 'Margin is short.' },
    ],
    [{ failed: true, reason: null }, { failed: true }],
    [{ failed: true, reason: '' }, { failed: true }],
    [{ failed: false, reason: 'x' }, {}],
    [{}, {}],
  ])('keeps %j as %j', (source, kept) => {
    expect(failureOf(source)).toEqual(kept)
  })
})
