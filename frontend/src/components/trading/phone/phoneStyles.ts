/**
 * The phone and tablet frames of the terminal page.
 *
 * The page draws one set of parts at every width: one band, one chart grid,
 * one side panel, one dock. Below 1280 these strings are layered onto the
 * elements the page already draws, so a trader turning a tablet or narrowing
 * a window keeps every chart, panel and book mounted, with its state, its
 * subscriptions and its focus. At 1280 and wider none of them does anything.
 *
 * Tablet (768 to 1279): the side panel opens as a drawer over the chart,
 * against the right rail, so the chart keeps its width under it.
 * Phone (below 768): the band wraps into two rows, a side panel or an open
 * book covers the work area one at a time, and the tab bar under it picks
 * which (the bar itself is drawn only on a phone, by PhoneTabBar).
 */

/**
 * Layered onto the terminal band. On a phone it wraps into the two rows the
 * phone draws: 48 for Dashboard and the account controls, then 40 for the
 * chart controls, whose chips are drawn at 32.
 */
export const PHONE_BAND =
  'max-md:h-auto max-md:flex-wrap max-md:gap-0 max-md:pl-0 max-md:[--tb-size:2rem]'

/**
 * Layered onto the Dashboard link: a 44 square 4 in from the edge of the 48
 * row, whose own size is its hit area, so its invisible layer is not grown
 * into the row under it. The chips' row starts at the screen's edge instead,
 * with its first chip 12 in.
 */
export const PHONE_DASHBOARD = 'max-md:mx-1 max-md:my-0.5 max-md:size-11 max-md:before:inset-y-0'

/** The band's two dividers stand between neighbours a phone puts on different rows. */
export const PHONE_HIDDEN = 'max-md:hidden'

/**
 * Layered onto the chart controls' host: on a phone, the band's second row.
 *
 * The row is drawn at 40, but its scroller is 44 and overhangs the row by 2
 * on each side, so every chip's hit area reaches 44 without the row growing:
 * a scroller clips what overflows it, and inside a 40 scroller the chips'
 * hit areas would stop at 40. The hairline between the rows and the fade at the
 * row's end are kept to the drawn 40. The chips stand 12 apart, the width
 * each chip's hit area is grown by, so a 32 chip is 44 to a finger; a chip
 * whose label is hidden at this width would be drawn 28, so each chip is at
 * least the band's square, and every one of them is 44. Only the row's own
 * chips are widened, not a button nested inside one, such as a switch in its
 * label. The dividers between groups are dropped, as the spacing already
 * groups them.
 *
 * The host comes after the account controls on a phone (the page places
 * them first there), so the order focus takes follows the two rows.
 */
export const PHONE_TOOLBAR_HOST = [
  'max-md:z-10 max-md:-my-0.5 max-md:h-11 max-md:flex-none max-md:basis-full',
  "max-md:before:pointer-events-none max-md:before:absolute max-md:before:inset-x-0 max-md:before:top-0.5 max-md:before:border-t max-md:before:border-line max-md:before:content-[''] max-md:before:[--tw-border-style:var(--rule-style)]",
  'max-md:after:inset-y-0.5',
  'max-md:[&>[role=toolbar]]:gap-3 max-md:[&>[role=toolbar]]:pl-3',
  'max-md:[&>[role=toolbar]>[aria-hidden=true]]:hidden',
  'max-md:[&>[role=toolbar]>button]:min-w-(--tb-size)',
  'max-md:[&>[role=toolbar]_button]:before:-inset-x-1.5',
].join(' ')

/**
 * Layered onto the account controls' wrapper: on a phone they end the first
 * row, 16 apart, and each button's hit layer is 44 wide and centred, so the
 * 28 buttons are 44 square to a finger (the shell's layer makes them 44
 * high). Centred rather than grown by an inset for the shell's reason: the
 * buttons carry a 1px border, and an inset would come up 2px short.
 */
export const PHONE_ACCOUNT =
  'max-md:ml-auto max-md:h-12 max-md:gap-4 max-md:pr-2 max-md:[&>button]:before:right-auto max-md:[&>button]:before:left-1/2 max-md:[&>button]:before:w-11 max-md:[&>button]:before:-translate-x-1/2'

/**
 * The work area under the band: the charts with their panels, and the dock.
 * No box of its own above a phone, so its children lay out in the page's own
 * column; on a phone it is the frame an open book covers, band and tab bar
 * excepted.
 */
export const WORK_AREA =
  'contents max-md:relative max-md:flex max-md:min-h-0 max-md:flex-1 max-md:flex-col'

/**
 * Layered onto the page's main row, `bookOpen` while a book is open. Below
 * 1280 a side panel leaves the row: on a tablet it is a drawer over the
 * chart, against the right rail (whose width, 42, is `.oa-rail` in
 * index.css), and on a phone it covers the work area at full width. The
 * chart under it keeps its size either way, so it does not redraw at every
 * open and close.
 *
 * - The drawer stops at the top of the chart's bottom bar, whose height the
 *   page sets as `--chart-bottom-bar`, so the bar's controls at its right end
 *   stay in reach with the drawer open.
 * - A phone panel is the screen's width, so its resize edge is dropped, for
 *   the dock's reason: the width is not the trader's to set there, and a
 *   drag at the screen's edge would rewrite the desk's width unseen.
 * - A chart draws its own dialogs, confirms and pickers inside itself. While
 *   one is up the drawer or the phone panel steps aside, still mounted, so
 *   the dialog is whole and its last button can be pressed; on a phone the
 *   row also rises over an open book. A chart marks most of them with
 *   `data-trading-dialog-open`; a dialog it draws without that mark (the box
 *   chart settings) is known by its role, and only inside a chart, so a
 *   dialog of the panel's own does not hide the panel.
 * - A running replay keeps its transport over the drawer on a tablet,
 *   below the chart's menus, so Exit, the position and the speed stay in
 *   reach with the drawer open; the drawer gives up the strip the transport
 *   covers at its foot. While the trader picks a bar, the transport marks
 *   itself like a dialog and the drawer steps aside instead. The transport
 *   is found by its accessible name, which its own tests and the page's
 *   tests pin.
 * - On a tablet the drawer also steps aside while the keyboard is on a
 *   button or a slider inside a chart, so the control with focus is never
 *   hidden under it (the legend's buttons, which the engine draws as spans
 *   with the button role, sit there in portrait). Those only, because a
 *   pointer focuses them without the keyboard's mark: a select takes the
 *   mark from a click, and so does the chart's own surface when a click
 *   lands on it after the keyboard was used, and a click must not hide the
 *   drawer.
 * - On a phone what a panel or a book covers is hidden, not only covered, so
 *   focus and a screen reader do not walk the controls under it. Hidden
 *   rather than inert, because a chart dialog opened from the chip row has
 *   to work over a panel or a book, and keeping its layout, so the chart is
 *   not resized.
 *
 * A panel or a book opened while a chart's dialog is up stays under the
 * dialog until it closes, because these classes see only what is open, not
 * which opened last; putting the newer one on top would mean closing the
 * dialog or keeping new state, and both change what the page does.
 */
export function workMain(bookOpen: boolean): string {
  return [
    'max-xl:relative',
    'md:max-xl:[&>aside]:absolute md:max-xl:[&>aside]:top-0 md:max-xl:[&>aside]:bottom-(--chart-bottom-bar) md:max-xl:[&>aside]:right-[42px] md:max-xl:[&>aside]:z-40',
    'max-md:[&>aside]:absolute max-md:[&>aside]:inset-0 max-md:[&>aside]:z-40 max-md:[&>aside]:w-full! max-md:[&>aside]:border-l-0 max-md:[&>aside>[role=separator]]:hidden',
    'max-xl:[&:has([data-trading-dialog-open=true],[data-chart-pane]_[role=dialog])>aside]:invisible',
    'md:max-xl:[&:not(:has([data-trading-dialog-open=true],[data-chart-pane]_[role=dialog]))_[aria-label="Workspace_replay"]]:z-45',
    'md:max-xl:[&:has([data-chart-pane]_:is(button,[role=button],[type=range]):focus-visible)>aside]:invisible',
    'max-md:[&:has(>aside):not(:has([data-trading-dialog-open=true],[data-chart-pane]_[role=dialog]))>:not(aside)]:invisible',
    bookOpen
      ? 'max-md:[&:not(:has([data-trading-dialog-open=true],[data-chart-pane]_[role=dialog]))]:invisible max-md:[&:has([data-trading-dialog-open=true],[data-chart-pane]_[role=dialog])]:z-50'
      : '',
  ].join(' ')
}

/**
 * Layered onto the page's root: on a phone it ends at the bottom of what the
 * browser shows, not of the tallest viewport the browser could show, so the
 * tab bar, the only way into a panel or a book there, is never under the
 * browser's own toolbar.
 */
export const PHONE_PAGE = 'max-md:max-h-dvh'

/** The right rail's slot. On a phone the tab bar and its More sheet open the panels. */
export const RAIL_SLOT = 'contents max-md:hidden'

/**
 * The dock's slot, open or closed. No box of its own above a phone. On a
 * phone an open book covers the work area at full height, its drag edge
 * dropped because the height is not the trader's to set there, and the
 * closed strip is hidden, the tab bar standing in for it. The dock stays
 * mounted either way, so its books, counts and order bridge keep running.
 */
export function dockSlot(open: boolean): string {
  return open
    ? 'contents max-md:absolute max-md:inset-0 max-md:z-40 max-md:flex max-md:flex-col max-md:[&>section]:h-full! max-md:[&>section]:max-h-none! max-md:[&>section]:border-t-0 max-md:[&>section>[role=separator]]:hidden'
    : 'contents max-md:hidden'
}

/**
 * The phone tab bar: five tabs on the canvas ground, clear of the home
 * indicator. Its rule is dashed in Analyze, like every rule in the terminal.
 */
export const TAB_BAR =
  'safe-area-bottom shrink-0 border-t border-line bg-canvas [--tw-border-style:var(--rule-style)]'

/** One tab: 20 glyph over its 12 label, the whole column a finger's target. */
export const TAB =
  'flex min-h-11 min-w-0 flex-1 flex-col items-center justify-center gap-1 rounded-md transition-colors duration-120 ease-out outline-ring touch-manipulation focus-visible:outline-2 focus-visible:-outline-offset-2 motion-reduce:transition-none'

/** The tab showing now is in the accent; the rest stay in text-2. */
export const TAB_ON = 'text-brand'
export const TAB_IDLE = 'text-text-2 hover:text-foreground active:bg-pressed'

/** A row of the More sheet, as the app's phone menu draws its rows. */
export const SHEET_ROW =
  'relative flex min-h-11 w-full min-w-0 items-center gap-3 rounded-md px-3 text-left text-sm transition-colors duration-120 ease-out outline-ring touch-manipulation focus-visible:outline-2 focus-visible:-outline-offset-2 motion-reduce:transition-none'
export const SHEET_ROW_ON = 'bg-pressed font-medium text-foreground'
export const SHEET_ROW_IDLE = 'text-text-2 hover:bg-raised hover:text-foreground active:bg-pressed'

/** A group's label in the More sheet. */
export const SHEET_GROUP =
  'h-8 px-3 pt-3 text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase font-stretch-[90%]'

/** The More sheet's header: 56, so the sheet's close button sits level with its title. */
export const SHEET_HEADER =
  'h-14 shrink-0 justify-center border-b border-line px-4 py-0 [--tw-border-style:var(--rule-style)]'
