/**
 * Parse a whole-number order quantity or lot count while the user types.
 *
 * Returns the normalized positive integer (>= 1, capped at max when given)
 * alongside the draft text to keep in the input so clearing the box to type a
 * multi-digit count never snaps back to 1 mid-keystroke. Clear the draft on
 * blur or submit to display the normalized value.
 */
export function parsePositiveIntInput(
  raw: string,
  max?: number
): { value: number; draft: string | null } {
  const parsed = Number(raw)
  const valid = raw.trim() !== '' && Number.isFinite(parsed) && parsed >= 1
  const floored = valid ? Math.floor(parsed) : 1
  const value = max !== undefined ? Math.min(max, floored) : floored
  const clampedAboveMax = max !== undefined && valid && floored > max
  const draft = clampedAboveMax || raw === String(value) ? null : raw
  return { value, draft }
}
