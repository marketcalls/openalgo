import type { ElementSnap } from './snapshot.ts'
import { type RenderInput, type Violation, violation } from './violation.ts'

const SIDE_WORDS = /\b(call|put|calls|puts|ce|pe)\b/gi

/** A column header with its side named out, so the call and put headers of one figure compare equal. */
export function columnName(text: string): string {
  return text
    .replace(SIDE_WORDS, '')
    .replace(/[()]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .toLowerCase()
}

/** The call side read outwards from the strike should match the put side read outwards. */
export function mirrorMismatch(headers: string[]): string | undefined {
  const strike = headers.findIndex((text) => /strike/i.test(text))
  if (strike < 0) return undefined
  const calls = headers.slice(0, strike).reverse().map(columnName)
  const puts = headers.slice(strike + 1).map(columnName)
  if (calls.length === puts.length && calls.every((name, index) => name === puts[index]))
    return undefined
  return `calls outward [${calls.join(', ')}] but puts outward [${puts.join(', ')}]`
}

function headerText(head: ElementSnap, input: RenderInput): string {
  return [head, ...input.tree.descendants(head)]
    .sort((a, b) => a.i - b.i)
    .map((node) => node.text ?? '')
    .join(' ')
    .trim()
}

/** [optionchain.mirror] On the option chain, the put columns mirror the call columns around the strike. */
export function optionChainMirror(input: RenderInput): Violation[] {
  const headerRows = input.snapshot.elements
    .filter((el) => el.tag === 'tr')
    .map((row) => ({
      row,
      texts: input.tree
        .children(row)
        .filter((cell) => cell.cell === 'th')
        .sort((a, b) => a.box.x - b.box.x)
        .map((head) => headerText(head, input)),
    }))
    .filter(({ texts }) => texts.some((text) => /strike/i.test(text)))
    .sort((a, b) => b.texts.length - a.texts.length)
  const widest = headerRows[0]
  if (!widest) return []
  const mismatch = mirrorMismatch(widest.texts)
  return mismatch ? [violation('optionchain.mirror', widest.row, mismatch)] : []
}
