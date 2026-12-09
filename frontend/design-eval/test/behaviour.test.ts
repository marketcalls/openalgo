import { describe, expect, it } from 'vitest'
import { type FocusLook, focusVisible } from '../measure/focus.ts'
import { motionDuration, motionReduced } from '../measure/motion.ts'
import { columnName, mirrorMismatch, optionChainMirror } from '../measure/optionchain.ts'
import { signatureDrift, signatureSamples } from '../measure/signature.ts'
import type { RunningAnimation } from '../measure/snapshot.ts'
import { stateDesigned } from '../measure/states.ts'
import { box, input, page, standard } from './snap.ts'

describe('motion', () => {
  it('flags transitions outside 100 to 300ms, not a spinner', () => {
    const snap = page([
      { s: { transitionDuration: [150], transitionProperty: 'color' } },
      { s: { transitionDuration: [500], transitionProperty: 'transform' } },
      {
        s: {
          animationName: 'spin',
          animationDuration: [1000],
          animationIterationCount: 'infinite',
        },
      },
      { s: { animationName: 'enter', animationDuration: [700] } },
    ])
    expect(motionDuration(input(snap)).map((item) => item.sel)).toEqual(['el2', 'el4'])
  })

  const animation = (overrides: Partial<RunningAnimation>): RunningAnimation => ({
    kind: 'animation',
    name: 'fade',
    durationMs: 150,
    infinite: false,
    properties: ['opacity'],
    sel: 'el',
    box: box(0, 0, 10, 10),
    ...overrides,
  })

  it('lets only short fades run under reduced motion', () => {
    const found = motionReduced(
      [
        animation({}),
        animation({ name: 'slide', properties: ['transform', 'opacity'] }),
        animation({ name: 'pulse', infinite: true }),
        animation({ name: 'slow', durationMs: 400 }),
      ],
      standard.motionMs.reducedFadeMax
    )
    expect(found.map((item) => item.detail)).toEqual([
      'slide animates transform',
      'pulse keeps moving',
      'slow fades for 400ms',
    ])
  })
})

describe('focus.visible', () => {
  const look = (overrides: Partial<FocusLook> = {}): FocusLook => ({
    outlineStyle: 'none',
    outlineWidth: 0,
    outlineColor: 'oklch(0.145 0 0)',
    shadow: 'none',
    borderColor: 'oklch(0.922 0 0)',
    bg: 'rgba(0, 0, 0, 0)',
    ...overrides,
  })
  const step = (after: FocusLook) => ({
    sel: 'button',
    box: box(0, 0, 80, 36),
    before: look(),
    after,
    surface: 'oklch(1 0 0)',
  })

  it('passes a ring that clears 3:1', () => {
    const ring = look({ shadow: 'oklch(0.556 0 0) 0px 0px 0px 3px' })
    expect(focusVisible([step(ring)], standard)).toHaveLength(0)
  })

  it('flags no change and a faint ring', () => {
    const faint = look({ shadow: 'oklab(0.708 0 0 / 0.5) 0px 0px 0px 3px' })
    const found = focusVisible([step(look()), step(faint)], standard)
    expect(found.map((item) => item.detail)).toEqual([
      'keyboard focus changes nothing visible',
      expect.stringMatching(/^focus indicator 1\.\d\d:1, needs 3:1$/),
    ])
  })

  it('counts an outline', () => {
    const outline = look({
      outlineStyle: 'solid',
      outlineWidth: 2,
      outlineColor: 'oklch(0.205 0 0)',
    })
    expect(focusVisible([step(outline)], standard)).toHaveLength(0)
  })
})

describe('state.designed', () => {
  it('wants an indicator while loading and no zero in its place', () => {
    const blank = page([{ tag: 'main', text: 'Positions' }, { text: '₹0.00' }])
    expect(stateDesigned(input(blank), 'loading').map((item) => item.detail)).toEqual([
      'loading: no skeleton in the shape of the page',
      'loading: shows "₹0.00" for a value it does not have',
    ])
    const spinner = page([
      { tag: 'svg', s: { animationName: 'spin', animationIterationCount: 'infinite' } },
    ])
    expect(stateDesigned(input(spinner), 'loading')[0].detail).toBe(
      'loading: a spinner where a skeleton of the page belongs'
    )
    const skeleton = page([{ slot: 'skeleton', box: box(0, 0, 200, 20) }])
    expect(stateDesigned(input(skeleton), 'loading')).toHaveLength(0)
  })

  it('wants an empty state sentence', () => {
    expect(stateDesigned(input(page([{ text: 'No open positions' }])), 'empty')).toHaveLength(0)
    expect(stateDesigned(input(page([{ text: 'Positions' }])), 'empty')).toHaveLength(1)
  })

  it('wants an inline error with a Retry, not a toast (#891)', () => {
    const toastOnly = page([{ inToaster: true, text: 'Failed to load positions' }])
    expect(stateDesigned(input(toastOnly), 'error').map((item) => item.detail)).toEqual([
      'error: no inline error, a toast at most',
      'error: no Retry control',
    ])
    const designed = page([
      { role: 'alert', text: 'Zerodha did not answer in time, so this list could not be read.' },
      { tag: 'button', interactive: true, text: 'Try again' },
    ])
    expect(stateDesigned(input(designed), 'error')).toHaveLength(0)
  })

  it('leaves the loaded state alone', () => {
    expect(stateDesigned(input(page([{ text: '₹0.00' }])), 'loaded')).toHaveLength(0)
  })
})

describe('component.signature', () => {
  const button = (height: number) =>
    page([
      {
        tag: 'button',
        slot: 'button',
        variant: 'default',
        size: 'default',
        box: box(0, 0, 80, height),
        s: { radius: [6, 6, 6, 6] },
      },
    ])

  it('keys samples by component, variant, size and state', () => {
    const [sample] = signatureSamples(input(button(36)))
    expect(sample.key).toBe('button|default|default||')
    expect(sample.values.height).toBe('36')
  })

  it('reports the instances that differ from the usual look', () => {
    const render = (route: string, height: number) => ({
      route,
      theme: 'light',
      state: 'loaded',
      width: 1440,
      samples: signatureSamples(input(button(height))),
    })
    const drift = signatureDrift([
      render('/a', 36),
      render('/b', 36),
      render('/c', 32),
      { ...render('/d', 32), width: 390 },
    ])
    expect(drift).toHaveLength(1)
    expect(drift[0]).toMatchObject({ route: '/c', rule: 'component.signature' })
    expect(drift[0].detail).toBe('button default default: height 32 (usually 36)')
  })
})

describe('optionchain.mirror', () => {
  it('names the side words out of a header', () => {
    expect(columnName('Call OI')).toBe('oi')
    expect(columnName('IV (PE)')).toBe('iv')
  })

  it('wants the put columns to mirror the calls around the strike (#2532)', () => {
    expect(mirrorMismatch(['OI', 'IV', 'LTP', 'Strike', 'LTP', 'IV', 'OI'])).toBeUndefined()
    expect(mirrorMismatch(['Delta', 'OI', 'LTP', 'Strike', 'LTP', 'Delta', 'OI'])).toBe(
      'calls outward [ltp, oi, delta] but puts outward [ltp, delta, oi]'
    )
    expect(mirrorMismatch(['Symbol', 'LTP'])).toBeUndefined()
  })

  it('reads the header row of the rendered table', () => {
    const names = ['OI', 'LTP', 'Strike', 'OI', 'LTP']
    const heads = names.map((text, index) => ({
      p: 1,
      tag: 'th',
      cell: 'th' as const,
      text,
      box: box(index * 80, 0, 80, 32),
    }))
    const snap = page([{ tag: 'tr', box: box(0, 0, 400, 32) }, ...heads])
    expect(optionChainMirror(input(snap))).toHaveLength(1)
  })
})
