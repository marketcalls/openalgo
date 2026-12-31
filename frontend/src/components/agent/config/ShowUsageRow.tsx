/**
 * The usage switch. On, a chat shows each answer's tokens and cost under it and
 * the conversation's total in its header. Off by default.
 */

import { SettingSwitchRow } from './SettingSwitchRow'

export const SHOW_USAGE_TITLE = 'Show token usage in chats'

export function ShowUsageRow() {
  return (
    <SettingSwitchRow setting="show_usage" title={SHOW_USAGE_TITLE} noun="token usage setting">
      Shows each answer's input and output tokens, and its cost where the model has a published
      price, under the answer, with the conversation's total in the chat header. Nothing is sent or
      charged differently either way.
    </SettingSwitchRow>
  )
}
