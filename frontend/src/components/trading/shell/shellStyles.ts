/**
 * The terminal page's own frame: the one toolbar band, the message strips
 * under it and the states the chart area shows before a chart can draw.
 *
 * Kept apart from the page so the tablet and phone frames can wear the same
 * band and strips without reaching into the page's markup. The band and the
 * strips sit on the canvas ground with a hairline under them, dashed in
 * Analyze like every other rule in the terminal.
 */

/**
 * The toolbar band: 40px of canvas with its hairline, Dashboard at its left
 * edge. On a tablet it sets the size its controls are drawn at (`--tb-size`,
 * read by TB_BTN and the interval controls): 32 held sideways, and 36 held
 * upright, where the band grows to 44. A toolbar outside this band (a chart
 * in full screen, the charts on other pages) keeps the 28px controls its own
 * 40px band is drawn for.
 */
export const TERMINAL_BAND =
  'flex h-10 shrink-0 items-center gap-0.5 border-b border-line bg-canvas pl-1 [--tw-border-style:var(--rule-style)] md:max-xl:[--tb-size:2rem] md:max-xl:portrait:h-11 md:max-xl:portrait:[--tb-size:2.25rem]'

/**
 * Layered onto the wrapper of the shared account controls at the band's right
 * end (the mode switch, the theme toggle, the profile menu), whose buttons are
 * the wrapper's own children: each gets an invisible layer, so its hit area
 * reaches 36 on a tablet and 44 on a phone while it keeps its drawn size. The
 * layer is given those heights and centred, not grown by an inset as TB_HIT
 * does, because these buttons carry a 1px border and a positioned layer is
 * measured from inside it, so an inset would come up 2px short. The controls
 * sit outside the scrolling part of the band, so nothing clips the layer.
 */
export const ACCOUNT_HIT =
  "[&>button]:relative [&>button]:isolate [&>button]:before:absolute [&>button]:before:inset-0 [&>button]:before:-z-10 [&>button]:before:content-[''] max-xl:[&>button]:before:top-1/2 max-xl:[&>button]:before:bottom-auto max-xl:[&>button]:before:h-9 max-xl:[&>button]:before:-translate-y-1/2 max-md:[&>button]:before:h-11"

/**
 * A one-line message under the band: a save that failed, a workspace that
 * would not open, one still loading. The tone (loss for a failure, the text
 * colour while loading) is added by the caller.
 */
export const STRIP =
  'flex min-h-7 items-center border-b border-line bg-canvas px-3 py-1 text-sm leading-5 [--tw-border-style:var(--rule-style)]'

/** The chart area before a chart can draw: no API key yet, or the terminal still loading. */
export const BOOT_STATE =
  'flex h-full flex-col items-center justify-center gap-2 bg-canvas px-6 text-center text-sm text-text-2'

/** The way out of a boot state, such as the link to create an API key. */
export const BOOT_LINK =
  'font-medium text-brand underline decoration-current/45 underline-offset-4 hover:decoration-current focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring'
