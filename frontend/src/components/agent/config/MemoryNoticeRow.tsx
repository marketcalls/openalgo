/**
 * The noticing switch. After every few messages the trader sends in a chat, a
 * model reads them and keeps the lasting facts they stated about themselves in
 * that bot's memory, each only on their own words. Off by default: it is a
 * model call they did not ask for.
 */

import { SettingSwitchRow } from './SettingSwitchRow'

export const MEMORY_NOTICE_TITLE = 'Notice lasting facts in chats'

export function MemoryNoticeRow() {
  return (
    <SettingSwitchRow setting="memory_notice" title={MEMORY_NOTICE_TITLE} noun="noticing setting">
      After every six messages you send in a chat, a model reads them and keeps the lasting facts
      you stated about yourself, such as how you trade, in that bot's memory, marked noticed. It
      keeps a fact only when your own words state it. Each read is a model call billed like an
      answer, on the quick model when you have one.
    </SettingSwitchRow>
  )
}
