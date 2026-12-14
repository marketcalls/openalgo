/** The select value for the engine's own default; a model id never starts with a colon. */
export const ITS_DEFAULT = ':default'

/** The model a select value names: null for the engine's own default. */
export function chosenModel(value: string): string | null {
  return value === ITS_DEFAULT ? null : value
}

/** The select value for `model`: null is the engine's own default. */
export function modelValue(model: string | null): string {
  return model ?? ITS_DEFAULT
}
