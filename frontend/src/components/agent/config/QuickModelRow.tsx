/**
 * The quick model switch. A short message with nothing to act on goes to a
 * faster model of the same provider, when the operator has one; anything that
 * could place an order stays on the model they chose, and a routed answer is
 * offered no order tools.
 */

import { SettingSwitchRow } from './SettingSwitchRow'

export const QUICK_MODEL_TITLE = 'Quick model for simple questions'

export function QuickModelRow() {
  return (
    <SettingSwitchRow setting="quick_model" title={QUICK_MODEL_TITLE} noun="quick model setting">
      A short question with nothing to act on goes to a smaller, faster model from the same
      provider, such as Haiku or a mini model, when you have one. Anything that could place an order
      stays on the model you chose.
    </SettingSwitchRow>
  )
}
