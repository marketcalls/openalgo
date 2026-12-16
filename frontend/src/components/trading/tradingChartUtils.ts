export function roundToStep(price: number, step: number): number {
  if (!price || price <= 0) return 0
  if (!step || step <= 0) return Number(price.toFixed(2))
  const decimals = Math.max(0, (step.toString().split('.')[1] || '').length)
  const rounded = Math.round(price / step) * step
  return Number(rounded.toFixed(Math.max(decimals, 2)))
}

export function say(text: string, enabled = true): void {
  if (!enabled || typeof window === 'undefined' || !('speechSynthesis' in window)) return
  try {
    window.speechSynthesis.cancel()
    const utter = new SpeechSynthesisUtterance(text)
    utter.rate = 1.15
    utter.pitch = 1.0
    window.speechSynthesis.speak(utter)
  } catch (err) {
    console.warn('[SpeechSynthesis]', err)
  }
}

const FALLBACK_LOT_SIZES: Record<string, number> = {
  NIFTY: 75,
  BANKNIFTY: 30,
  FINNIFTY: 65,
  MIDCPNIFTY: 120,
  SENSEX: 20,
  BANKEX: 30,
}

export function resolveLotSize(symbol = '', dbLotSize?: number): number {
  if (dbLotSize && dbLotSize > 0) return dbLotSize
  const upper = symbol.toUpperCase()
  for (const [prefix, size] of Object.entries(FALLBACK_LOT_SIZES)) {
    if (upper.startsWith(prefix)) return size
  }
  return 10 // Matches Button_Trading V1.afl default
}
