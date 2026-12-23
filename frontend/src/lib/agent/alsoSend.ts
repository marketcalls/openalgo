import type { ReportChannel, SendPlaces } from '@/api/agent'
import { channelWords, REPORT_CHANNELS } from '@/lib/agent/automations'

/** `Also sent to Telegram and WhatsApp.`; empty when the answer stays in its chat. */
export function alsoSentLine(sendTo: readonly ReportChannel[], places?: SendPlaces): string {
  const chosen = new Set(sendTo)
  const names = REPORT_CHANNELS.filter((name) => chosen.has(name)).map((name) =>
    channelWords(name, places)
  )
  if (names.length === 0) return ''
  const listed =
    names.length === 1 ? names[0] : `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`
  return `Also sent to ${listed}.`
}

/** The channels a menu offers: those set up now, and any already chosen that stopped being. */
export function offeredChannels(
  chosen: readonly ReportChannel[],
  setUp: readonly ReportChannel[]
): ReportChannel[] {
  const offered = new Set([...setUp, ...chosen])
  return REPORT_CHANNELS.filter((name) => offered.has(name))
}

/** `chosen` with `channel` ticked or not, in the channels' own order. */
export function toggledChannel(
  chosen: readonly ReportChannel[],
  channel: ReportChannel,
  on: boolean
): ReportChannel[] {
  const kept = new Set(chosen)
  return REPORT_CHANNELS.filter((name) => (name === channel ? on : kept.has(name)))
}
