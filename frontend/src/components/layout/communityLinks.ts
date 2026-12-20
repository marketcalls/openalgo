/**
 * The community links in the footer and the status strip, kept in one list so
 * both carry the same addresses, accessible names and tooltips.
 */
export interface CommunityLink {
  href: string
  /** The word drawn on the link. */
  label: string
  /** The accessible name, which can say more than the word drawn. */
  name: string
  /** The tooltip, where the link has one. */
  title?: string
}

export const COMMUNITY_LINKS: readonly CommunityLink[] = [
  { href: 'https://github.com/marketcalls/openalgo', label: 'GitHub', name: 'GitHub' },
  {
    href: 'https://openalgo.in/discord',
    label: 'Discord',
    name: 'Discord',
    title: 'Join our Discord community',
  },
  {
    href: 'https://x.com/openalgoHQ',
    label: 'X',
    name: 'X (Twitter)',
    title: 'Follow us on X',
  },
  {
    href: 'https://www.youtube.com/@openalgo',
    label: 'YouTube',
    name: 'YouTube',
    title: 'Subscribe to our YouTube channel',
  },
]
