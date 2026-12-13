import { describe, expect, it } from 'vitest'
import { failedActions } from './failedActions'

describe('failed actions', () => {
  it("says an order the broker refused, from an API model's step and an engine's", () => {
    const refusal = { status: 'error', message: 'Margin is short by 1,200.' }

    expect(
      failedActions([
        { id: 'a', name: 'place_order', writes: true, ok: true, result: refusal },
        {
          id: 'b',
          name: 'mcp__openalgo__cancel_order',
          writes: true,
          ok: true,
          result: JSON.stringify(refusal),
        },
        { id: 'c', name: 'close_position', writes: true, ok: false, result: 'Traceback' },
      ])
    ).toEqual([
      { id: 'a', text: 'Place order did not go through. Margin is short by 1,200.' },
      { id: 'b', text: 'Cancel order did not go through. Margin is short by 1,200.' },
      { id: 'c', text: 'Close position did not go through. It returned an error.' },
    ])
  })

  it('reads the refusal inside the block a tool result comes wrapped in', () => {
    const wrapped = [
      '<tool_result tool="place_order" symbol="NIFTY">',
      JSON.stringify({
        ok: false,
        tool: 'place_order',
        status: 'error',
        message: 'Margin is short by 1,200.',
        retry: false,
      }),
      '</tool_result>',
    ].join('\n')

    expect(
      failedActions([{ id: 'a', name: 'place_order', writes: true, ok: true, result: wrapped }])
    ).toEqual([{ id: 'a', text: 'Place order did not go through. Margin is short by 1,200.' }])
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
    const failed = failedActions([{ id: 'a', name, writes: true, ok: false, result: 'x' }])

    expect(failed).toHaveLength(1)
    expect(failed[0].text).toMatch(/did not go through\. It returned an error\.$/)
  })

  it('leaves out calls that went through, reads, and calls that never ran', () => {
    expect(
      failedActions([
        { id: 'a', name: 'place_order', writes: true, ok: true, result: { status: 'success' } },
        { id: 'b', name: 'get_funds', ok: false, result: { status: 'error', message: 'x' } },
        { id: 'c', name: 'place_order', writes: true, ok: false, loaded: true },
        { id: 'd', name: 'save_flow', writes: true, ok: false, misnamed: true },
        { id: 'e', name: 'place_order', writes: true },
      ])
    ).toEqual([])
  })
})
