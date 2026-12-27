// In rem, as Tailwind's md, lg and xl are, so script and CSS move together with the browser's default font size.

/** Below Tailwind's md (768). */
export const PHONE_QUERY = '(width < 48rem)'
/** Tailwind's md and up (768). */
export const TABLET_UP_QUERY = '(min-width: 48rem)'
/** Below Tailwind's lg (1024). */
export const BELOW_LG_QUERY = '(width < 64rem)'
/** Tailwind's lg and up (1024). */
export const LG_UP_QUERY = '(min-width: 64rem)'
/** Below Tailwind's xl (1280). */
export const BELOW_XL_QUERY = '(width < 80rem)'
/** Tailwind's xl and up (1280). */
export const XL_UP_QUERY = '(min-width: 80rem)'
