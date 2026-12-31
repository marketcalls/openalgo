/**
 * The bubble colour switch. On, the default, the trader's own messages wear
 * the answering bot's colour; off, the theme's.
 */

import { SettingSwitchRow } from './SettingSwitchRow'

export const COLOR_USER_BUBBLES_TITLE = "Your messages in the bot's colour"

export function ColorUserBubblesRow() {
  return (
    <SettingSwitchRow
      setting="color_user_bubbles"
      title={COLOR_USER_BUBBLES_TITLE}
      noun="message colour setting"
      fallback
    >
      Shows your messages in a shade of the colour of the bot you are talking to, with text dark or
      white so it stays easy to read. Off, they use the theme's colour.
    </SettingSwitchRow>
  )
}
