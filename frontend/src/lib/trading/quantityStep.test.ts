import { expect, it } from 'vitest'
import { halfQuantity } from '@/components/trading/dock/chartOrderRows'
import { stepUnits, validQuantity, wholeSteps } from './quantityStep'
import { orderUnits } from './terminal'

it('keeps fractional units and rounds half closes down to a step', () => {
  expect(orderUnits(5, true, 0.001)).toBe(0.005)
  expect(halfQuantity(-0.58, 0.01)).toBe(0.29)
  expect(halfQuantity(0.005, 0.001)).toBe(0.002)
  expect(stepUnits(3, 0.1)).toBe(0.3)
  expect(wholeSteps(0.3, 0.1)).toBe(3)
})
it('enforces decimal precision and whole lots', () => {
  for (const value of [0, NaN, Infinity, -1, 0.0011, 0.00001])
    expect(validQuantity(value, 0.001)).toBe(false)
  expect(validQuantity(0.25, 0.05)).toBe(true)
  expect(validQuantity(1.5, 1)).toBe(false)
  expect(validQuantity(1.5, 0.25)).toBe(true)
  expect(validQuantity(76, 75)).toBe(false)
  expect(validQuantity(1e-8, 1e-8)).toBe(true)
})
