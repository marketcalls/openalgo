/**
 * The strategy settings the page is allowed to show and save.
 *
 * A compiled program tags its default, and the page used to print that pair
 * into a text box: `["b", true]` became the string "b,false", the engine
 * refused it with a diagnostic that names no field, and the strategy could not
 * start. These cases pin the three ways a saved value can be unusable.
 */

import { describe, expect, it } from 'vitest'
import type { CompiledScriptInput } from '@/api/niftyOptions'
import { usableInputs } from './NiftyOptions'

const INPUTS: CompiledScriptInput[] = [
  { key: 'useZones', label: 'Only enter in OB/OS zones', type: 'bool', default: true },
  { key: 'n1', label: 'Channel length', type: 'number', default: 10, min: 1, max: 200 },
  { key: 'tradeWindow', label: 'Trading window', type: 'string', default: '0000-1530' },
]

describe('usableInputs', () => {
  it('drops the tagged default printed into a text box', () => {
    expect(usableInputs({ useZones: 'b,false' }, INPUTS)).toEqual({})
  })

  it('drops a value the chosen strategy does not declare', () => {
    expect(usableInputs({ fromAnotherScript: 3, n1: 20 }, INPUTS)).toEqual({ n1: 20 })
  })

  it('keeps a usable value and reads a number typed into the box', () => {
    expect(usableInputs({ useZones: false, n1: '21', tradeWindow: '0915-1510' }, INPUTS)).toEqual({
      useZones: false,
      n1: 21,
      tradeWindow: '0915-1510',
    })
  })

  it('drops a number that is not a number', () => {
    expect(usableInputs({ n1: 'abc' }, INPUTS)).toEqual({})
  })
})
