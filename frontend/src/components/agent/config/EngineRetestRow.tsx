/**
 * The switch for the safety tests OpenAlgo starts by itself: one after the
 * trader signs an engine in, and one after an engine that passed updates. On by
 * default.
 */

import { SettingSwitchRow } from './SettingSwitchRow'

const TITLE = 'Test engines automatically'

export function EngineRetestRow() {
  return (
    <SettingSwitchRow setting="engine_retest" title={TITLE} noun="automatic test setting">
      An engine answers no chat until its program passes the safety test, and again after that
      program updates. With this on, OpenAlgo runs the test by itself once after you sign an engine
      in or press Set up on one already signed in, and once after each update, with one short
      request on the engine's own sign-in, and leaves an Inbox line if the engine does not pass.
      Off, the engine waits until you press Test.
    </SettingSwitchRow>
  )
}
