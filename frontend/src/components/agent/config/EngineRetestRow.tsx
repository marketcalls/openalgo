/**
 * The engine re-test switch. On, an engine that passed its safety test and then
 * updated is tested again by OpenAlgo itself, so it answers chats again
 * without the trader pressing Test. On by default.
 */

import { SettingSwitchRow } from './SettingSwitchRow'

const TITLE = 'Re-test engines automatically after they update'

export function EngineRetestRow() {
  return (
    <SettingSwitchRow setting="engine_retest" title={TITLE} noun="engine re-test setting">
      An engine that passed its safety test answers no chat after its program updates until it
      passes the test again. With this on, OpenAlgo runs that test by itself as soon as it sees the
      update, on the engine's own sign-in, and leaves an Inbox line if the engine does not pass.
      Off, the engine waits until you press Test.
    </SettingSwitchRow>
  )
}
