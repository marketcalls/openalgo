import { type NavGroup, navGroups, profileMenuItems } from '@/config/navigation'
import { useProfileMenuItems } from '@/hooks/useProfileMenuItems'

const PROFILE_HREFS = new Set(profileMenuItems.map((item) => item.href))

/**
 * The grouped navigation for the side rail and the phone menu, with the same
 * entries the profile menu hides hidden here too. The groups are filtered
 * through `useProfileMenuItems` rather than by a rule of their own, so Holdings
 * for a crypto broker and Leverage without `leverage_config` are still decided
 * in that one hook.
 */
export function useNavGroups(): NavGroup[] {
  const shown = new Set(useProfileMenuItems().map((item) => item.href))
  return navGroups
    .map((group) => ({
      ...group,
      items: group.items.filter((item) => !PROFILE_HREFS.has(item.href) || shown.has(item.href)),
    }))
    .filter((group) => group.items.length > 0)
}
