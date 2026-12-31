import { describe, expect, it } from 'vitest'
import { isDarkTheme } from '@/hooks/useIsDarkTheme'
import { CANDLE_PAIRS } from './chartTheme'
import { fade, RETURN_COLORS, returnColors, returnStyle, returnTone } from './returnTone'

describe('the return rule', () => {
  it('is up at or above the reference and down below it', () => {
    expect(returnTone(101, 100)).toBe('up')
    expect(returnTone(99, 100)).toBe('down')
    expect(returnTone(100, 100)).toBe('up')
  })

  it('draws a line and an area in the tone, the area fading to nothing at the floor', () => {
    const { up, down } = RETURN_COLORS.light
    expect(returnStyle('line', 'up', 100, false)).toEqual({ color: up })
    expect(returnStyle('step', 'down', 100, false)).toEqual({ color: down })
    expect(returnStyle('area', 'down', 100, false)).toEqual({
      color: down,
      areaTopColor: fade(down, 0.22),
      areaBottomColor: fade(down, 0),
    })
  })

  it('splits a baseline at the reference, up above and down below', () => {
    const { up, down } = RETURN_COLORS.dark
    expect(returnStyle('baseline', 'down', 1300.5, true)).toEqual({
      baseValue: 1300.5,
      topColor: up,
      bottomColor: down,
      areaTopColor: fade(up, 0.18),
      areaBottomColor: fade(down, 0.18),
    })
  })

  it('leaves candles to colour themselves bar by bar', () => {
    expect(returnStyle('candlestick', 'up', 100, false)).toBeNull()
    expect(returnStyle('bar', 'down', 100, true)).toBeNull()
  })

  it('takes its colours from the chart theme pair, dark in dark mode and in the analyzer', () => {
    expect(CANDLE_PAIRS).toBe(RETURN_COLORS)
    expect(returnColors(isDarkTheme({ mode: 'light', appMode: 'live' }))).toBe(CANDLE_PAIRS.light)
    expect(returnColors(isDarkTheme({ mode: 'dark', appMode: 'live' }))).toBe(CANDLE_PAIRS.dark)
    expect(returnColors(isDarkTheme({ mode: 'light', appMode: 'analyzer' }))).toBe(
      CANDLE_PAIRS.dark
    )
  })

  it('fades a colour without changing it', () => {
    expect(fade('#00855d', 0.5)).toBe('rgba(0,133,93,0.5)')
  })
})
