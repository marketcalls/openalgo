// Decimal exchange steps may be smaller than 1e-6. Work in integer ticks to
// avoid both rounding an invalid order and producing 0.30000000000000004.
function scale(step: number) {
  const [base, exponent] = String(step).split('e')
  return 10 ** Math.max(0, (base.split('.')[1]?.length ?? 0) - Number(exponent ?? 0))
}

export function validQuantity(value: number, step: number) {
  if (!Number.isFinite(step) || step <= 0 || !Number.isFinite(value) || value < step) return false
  const factor = scale(step)
  const units = Math.round(value * factor)
  return (
    Number.isSafeInteger(units) &&
    units / factor === value &&
    units % Math.round(step * factor) === 0
  )
}

export function stepUnits(count: number, step: number) {
  const factor = scale(step)
  return (count * Math.round(step * factor)) / factor
}

export function wholeSteps(value: number, step: number) {
  const count = Math.round(value / step)
  return stepUnits(count, step) <= value ? count : count - 1
}
