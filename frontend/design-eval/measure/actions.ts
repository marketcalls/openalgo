import type { ElementSnap } from './snapshot.ts'
import { type RenderInput, type Violation, violation } from './violation.ts'

const SECTION_SLOTS = new Set([
  'card',
  'dialog-content',
  'sheet-content',
  'alert-dialog-content',
  'popover-content',
])
const SECTION_TAGS = new Set(['form', 'header', 'dialog', 'section'])

function sectionOf(el: ElementSnap, input: RenderInput): ElementSnap | undefined {
  return input.tree.closest(
    el,
    (node) =>
      SECTION_SLOTS.has(node.slot ?? '') || SECTION_TAGS.has(node.tag) || node.role === 'dialog',
    false
  )
}

/** [action.primary] A card, dialog, sheet, form, header or the page itself has at most one filled primary button. */
export function actionPrimary(input: RenderInput): Violation[] {
  const groups = new Map<number, ElementSnap[]>()
  for (const el of input.snapshot.elements) {
    if (el.slot !== 'button' || el.variant !== 'default') continue
    const section = sectionOf(el, input)
    const key = section?.i ?? -1
    const members = groups.get(key) ?? []
    members.push(el)
    groups.set(key, members)
  }
  const found: Violation[] = []
  for (const [key, buttons] of groups) {
    if (buttons.length <= 1) continue
    const where = key >= 0 ? input.snapshot.elements[key].sel : 'the page'
    const names = buttons.map((button) => `"${button.text ?? button.label ?? ''}"`).join(', ')
    for (const button of buttons.slice(1)) {
      found.push(
        violation(
          'action.primary',
          button,
          `${buttons.length} primary buttons in ${where}: ${names}`
        )
      )
    }
  }
  return found
}
