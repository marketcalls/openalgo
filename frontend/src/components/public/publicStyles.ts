/*
 * Class strings the public pages (/, /faq, /download) share, so the three
 * keep one type scale and one set of gutters.
 */
import { RULE } from '@/lib/classes'

/** A panel hairline: solid in Live, dashed in Analyzer. */
export { RULE }

/** Page gutters: 16 on phones, 24 on tablets, 48 on desktops. */
export const GUTTER = 'px-4 md:px-6 xl:px-12'

/**
 * The home page's column. Home reads as a centred column, one section at a
 * time, by the owner's choice; /faq and /download run the full width.
 */
export const HOME_COLUMN = 'mx-auto w-full max-w-6xl'

/** A home section's padding: 48 on phones, 64 on tablets, 80 on desktops. */
export const HOME_SECTION_Y = 'py-12 md:py-16 xl:py-20'

/** Section padding: 24 on phones, 32 on tablets, 48 on desktops. */
export const SECTION_Y = 'py-6 md:py-8 xl:py-12'

/** Uppercase is styling only: the copy keeps its own casing. */
export const MICRO =
  'text-xs leading-4 font-medium tracking-[0.06em] uppercase font-stretch-[90%] text-text-3'

/** The page heading: Title large on phones, Display from tablets up. */
export const DISPLAY =
  'text-[1.875rem] leading-9 font-semibold tracking-[-0.02em] font-stretch-[112.5%] md:text-[3rem] md:leading-[3.25rem]'

/** A section heading: Title on phones, Title large from tablets up. */
export const TITLE_LARGE =
  'text-2xl leading-8 font-semibold tracking-[-0.02em] font-stretch-[112.5%] md:text-[1.875rem] md:leading-9'

/** A link inside running text: text colour and an underline, since the accent marks only the current thing. */
export const TEXT_LINK =
  'font-medium text-foreground underline decoration-current/45 underline-offset-4 hover:decoration-current focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring rounded-sm'

/** An icon in a small box, for tiles. */
export const ICON_BOX =
  'flex size-8 shrink-0 items-center justify-center rounded-md border border-line bg-raised text-text-2'

/** The rules each tile of a HairlineGrid draws. */
export const TILE = `min-w-0 border-r border-b border-line ${RULE}`
