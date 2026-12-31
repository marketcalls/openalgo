/**
 * The tool calls switch. Off, the default, a chat shows what the bot is doing
 * in plain words and then its answer; on, it also shows every tool step and
 * the bot's reasoning, for looking into what a bot did.
 */

import { SettingSwitchRow } from './SettingSwitchRow'

export const SHOW_TOOL_CALLS_TITLE = 'Show tool calls'

export function ShowToolCallsRow() {
  return (
    <SettingSwitchRow
      setting="show_tool_calls"
      title={SHOW_TOOL_CALLS_TITLE}
      noun="tool calls setting"
    >
      Shows each step a bot takes, the tool it called and what came back, and its reasoning, above
      its answer. Off, a chat shows what the bot is doing in plain words while it works, then the
      answer. Approvals, questions for you, charts, errors and refused orders show either way.
    </SettingSwitchRow>
  )
}
