import { navGroups, navSection } from '@/config/navigation'
import { getPageTitle } from '@/hooks/usePageTitle'
import { tools } from '@/lib/tools'

const NAV_ENTRIES = navGroups.flatMap((group) => group.items)

/** The pages the Tools hub lists, which the rail draws under Tools. */
export const TOOL_HREFS = tools.map((tool) => tool.href)

/**
 * The top bar's title and the parent shown before it. The title comes from
 * the same map as the browser tab; a page that map does not name takes its
 * navigation label or its Tools hub title (decision 17), so the bar never
 * reads a bare "OpenAlgo" where a label exists.
 */
export function pageHeading(pathname: string): { title: string; parent?: string } {
  const section = navSection(pathname, NAV_ENTRIES, TOOL_HREFS)
  let title = getPageTitle(pathname)
  if (title === 'OpenAlgo') {
    const tool =
      tools.find((candidate) => candidate.href === pathname) ??
      tools.find((candidate) => pathname.startsWith(`${candidate.href}/`))
    title =
      NAV_ENTRIES.find((item) => item.href === pathname)?.label ??
      tool?.title ??
      section?.label ??
      title
  }
  const parent =
    section && section.href !== pathname && section.label !== title ? section.label : undefined
  return { title, parent }
}
