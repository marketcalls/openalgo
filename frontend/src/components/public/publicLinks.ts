import {
  BookOpen,
  CircleHelp,
  ClipboardList,
  GraduationCap,
  House,
  type LucideIcon,
  MessageCircle,
} from 'lucide-react'

/** The public pages that draw the public header. */
export type PublicPage = 'home' | 'faq' | 'download'

export interface PublicLink {
  href: string
  label: string
  internal: boolean
  icon: LucideIcon
  /** The page this link opens, which the header marks as current. */
  page?: PublicPage
  /** Listed only on this page: Varsity is on Home's header and menu, not FAQ's or Download's. */
  only?: PublicPage
}

const PUBLIC_LINKS: PublicLink[] = [
  { href: '/', label: 'Home', internal: true, icon: House, page: 'home' },
  { href: '/faq', label: 'FAQ', internal: true, icon: CircleHelp, page: 'faq' },
  {
    href: 'https://www.openalgo.in/learn',
    label: 'Varsity',
    internal: false,
    icon: GraduationCap,
    only: 'home',
  },
  {
    href: 'https://openalgo.in/discord',
    label: 'Community',
    internal: false,
    icon: MessageCircle,
  },
  {
    href: 'https://openalgo.in/roadmap',
    label: 'Roadmap',
    internal: false,
    icon: ClipboardList,
  },
  { href: 'https://docs.openalgo.in', label: 'Docs', internal: false, icon: BookOpen },
]

export function linksFor(page: PublicPage): PublicLink[] {
  return PUBLIC_LINKS.filter((link) => !link.only || link.only === page)
}
