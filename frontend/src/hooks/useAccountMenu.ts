import { type NavGroup, type NavItem, navItems } from '@/config/navigation'
import { useNavGroups } from '@/hooks/useNavGroups'

/** The pages about the account itself, which every layout keeps in the account menu. */
const ACCOUNT_HREFS = ['/profile', '/apikey', '/devices']

/** The pages the top bar draws as tabs or lists under More. */
const TAB_HREFS = new Set(navItems.map((item) => item.href))

/**
 * What the account menu lists: the account's own pages, and under the rail's
 * headings every page the top bar has no tab for. A layout that lists those
 * pages elsewhere leaves the groups out.
 */
export function useAccountMenu(): { account: NavItem[]; groups: NavGroup[] } {
  const navGroups = useNavGroups()
  const pages = navGroups.flatMap((group) => group.items)
  return {
    account: pages
      .filter((item) => ACCOUNT_HREFS.includes(item.href))
      .sort((a, b) => ACCOUNT_HREFS.indexOf(a.href) - ACCOUNT_HREFS.indexOf(b.href)),
    groups: navGroups
      .map((group) => ({
        ...group,
        items: group.items.filter(
          (item) => !TAB_HREFS.has(item.href) && !ACCOUNT_HREFS.includes(item.href)
        ),
      }))
      .filter((group) => group.items.length > 0),
  }
}
