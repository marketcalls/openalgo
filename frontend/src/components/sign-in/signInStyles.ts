/*
 * Class strings the sign-in family shares (/setup, /login, /reset-password,
 * /device, the broker pages and the three status pages), so they keep one
 * type scale and one set of control heights.
 */

/** A hairline: solid in Live, dashed in Analyzer. */
export const RULE = '[--tw-border-style:var(--rule-style)]'

/** The plate heading: Title on phones, Title large on tablets, Display from 1280. */
export const PLATE_TITLE =
  'text-2xl leading-8 font-semibold tracking-[-0.02em] font-stretch-[112.5%] md:text-[1.875rem] md:leading-9 xl:text-5xl xl:leading-[3.25rem]'

/** A title inside the panel (Login's "Welcome Back"): Title, 24 / 32. */
export const PANEL_TITLE =
  'text-2xl leading-8 font-semibold tracking-[-0.02em] font-stretch-[112.5%]'

/** The title under a status code on the error pages: Title on phones, Title large from 768. */
export const STATUS_TITLE =
  'block text-2xl leading-8 font-semibold tracking-[-0.02em] font-stretch-[112.5%] md:text-[1.875rem] md:leading-9'

/** A status code over its title: mono, in the loss or warning colour the page gives it. */
export const STATUS_CODE =
  'block font-mono text-4xl leading-10 font-semibold xl:text-5xl xl:leading-[3.25rem]'

/** The one-line lead under a plate heading: Body large in the second text colour. */
export const LEAD = 'text-base leading-6 text-text-2'

/** A caption under a field: hints, the strength label, the match line. */
export const CAPTION = 'text-xs leading-4 text-text-2'

/** Uppercase is styling only: the copy keeps its own casing. */
export const MICRO =
  'text-xs leading-4 font-medium tracking-[0.06em] uppercase font-stretch-[90%] text-text-3'

/** A field on a calm form: 36 from 1024, 44 on touch widths. */
export const FIELD = 'h-11 lg:h-9'

/** A button on a calm form: 36 from 1024, 44 on touch widths. */
export const ACTION = 'h-11 px-[15px] lg:h-9'

/** The fields of a form, 20 apart. */
export const FORM_STACK = 'flex flex-col gap-5'

/** A label over its field and the captions under it. */
export const FIELD_STACK = 'flex flex-col gap-2'
