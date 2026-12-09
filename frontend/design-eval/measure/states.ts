import { parseFigure } from './numbers.ts'
import type { ElementSnap } from './snapshot.ts'
import { type RenderInput, type Violation, violation } from './violation.ts'

export type DesignedState = 'loaded' | 'empty' | 'loading' | 'error'

const LOADING_TEXT = /^loading\b|loading(\.\.\.|…)$/i
const EMPTY_TEXT = /^(no |nothing |you have no |there are no |none yet)|\bno .+ yet\b/i
const ERROR_TEXT = /could not|couldn't|failed|did not answer|unable to|went wrong|error/i
const RETRY_TEXT = /^(retry|try again|reload|refresh)\b/i

function inPageBody(el: ElementSnap, input: RenderInput): boolean {
  if (el.fixed || el.inToaster) return false
  return (
    input.tree.closest(
      el,
      (node) => node.tag === 'nav' || node.tag === 'header' || node.tag === 'footer'
    ) === undefined
  )
}

function pageElements(input: RenderInput): ElementSnap[] {
  return input.snapshot.elements.filter((el) => inPageBody(el, input))
}

function isSkeleton(el: ElementSnap): boolean {
  return el.slot === 'skeleton' || el.s.animationName === 'pulse'
}

function isSpinner(el: ElementSnap): boolean {
  return (
    el.s.animationName === 'spin' || el.role === 'progressbar' || LOADING_TEXT.test(el.text ?? '')
  )
}

function zeros(elements: ElementSnap[]): ElementSnap[] {
  return elements.filter((el) => {
    const figure = el.text ? parseFigure(el.text) : undefined
    return figure !== undefined && figure.value === 0
  })
}

function controlName(el: ElementSnap): string {
  return `${el.text ?? ''} ${el.label ?? ''}`.trim()
}

/**
 * [state.designed] A page shows each data state as designed: a skeleton while
 * loading, an empty state with its sentence when there is
 * nothing, and an inline error with a Retry when the read failed. A figure
 * that is loading or failed never shows as zero.
 */
export function stateDesigned(input: RenderInput, state: DesignedState): Violation[] {
  const body = pageElements(input)
  const page = {
    sel: 'main',
    box: { x: 0, y: 0, w: input.snapshot.width, h: input.snapshot.height },
  }
  const found: Violation[] = []
  if (state === 'loading') {
    if (!body.some(isSkeleton)) {
      const detail = body.some(isSpinner)
        ? 'loading: a spinner where a skeleton of the page belongs'
        : 'loading: no skeleton in the shape of the page'
      found.push(violation('state.designed', page, detail))
    }
  }
  if (state === 'empty') {
    if (!body.some((el) => EMPTY_TEXT.test(el.text ?? ''))) {
      found.push(violation('state.designed', page, 'empty: no empty state saying what is empty'))
    }
  }
  if (state === 'error') {
    const message = body.some(
      (el) =>
        el.role === 'alert' ||
        el.slot === 'alert' ||
        (el.text !== undefined && ERROR_TEXT.test(el.text))
    )
    if (!message)
      found.push(violation('state.designed', page, 'error: no inline error, a toast at most'))
    const retry = body.some((el) => el.interactive && RETRY_TEXT.test(controlName(el)))
    if (!retry) found.push(violation('state.designed', page, 'error: no Retry control'))
  }
  if (state === 'loading' || state === 'error') {
    for (const el of zeros(body))
      found.push(
        violation('state.designed', el, `${state}: shows "${el.text}" for a value it does not have`)
      )
  }
  return found
}
