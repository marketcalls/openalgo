import { describe, expect, it } from 'vitest'
import {
  bottomNavItems,
  externalLinks,
  isActiveRoute,
  mobileSheetItems,
  navGroups,
  navItems,
  navSection,
  profileMenuItems,
} from './navigation'

describe('Navigation Config', () => {
  describe('navItems', () => {
    it('contains the expected main navigation items', () => {
      expect(navItems).toHaveLength(10)

      const labels = navItems.map((item) => item.label)
      expect(labels).toContain('Dashboard')
      expect(labels).toContain('Tools')
      expect(labels).toContain('Orderbook')
      expect(labels).toContain('Positions')
      expect(labels).toContain('Platforms')
      expect(labels).toContain('Trading')
      expect(labels).toContain('Strategies')

      // Strategies sits directly after Platforms. Asserting the position, not
      // just its presence, is the point: it is where the user expects to find
      // it, and a later insertion that pushed it elsewhere should fail here.
      expect(labels.indexOf('Strategies')).toBe(labels.indexOf('Platforms') + 1)
      expect(labels.indexOf('Agent')).toBe(labels.indexOf('Trading') + 1)
    })

    it('all items have required properties', () => {
      navItems.forEach((item) => {
        expect(item).toHaveProperty('href')
        expect(item).toHaveProperty('label')
        expect(item).toHaveProperty('icon')
        expect(item.href).toMatch(/^\//)
        expect(item.label.length).toBeGreaterThan(0)
      })
    })
  })

  describe('bottomNavItems', () => {
    it('contains exactly 4 items for mobile bottom nav', () => {
      expect(bottomNavItems).toHaveLength(4)
    })

    it('has the correct order: Dashboard, Orderbook, Positions, Trading', () => {
      const labels = bottomNavItems.map((item) => item.label)
      // Owner decision 57: Trading joins the bar and Tradebook moves behind
      // its Menu button, which is not a link and so not in this list.
      expect(labels).toEqual(['Dashboard', 'Orderbook', 'Positions', 'Trading'])
    })
  })

  describe('mobileSheetItems', () => {
    it('excludes items already in bottomNavItems', () => {
      const bottomPaths = bottomNavItems.map((item) => item.href)
      const sheetPaths = mobileSheetItems.map((item) => item.href)

      sheetPaths.forEach((path) => {
        expect(bottomPaths).not.toContain(path)
      })
    })

    it('contains remaining nav items', () => {
      const sheetLabels = mobileSheetItems.map((item) => item.label)
      // Owner decision 57: Trading is in the bottom bar now, Tradebook is not.
      expect(sheetLabels).toContain('Tradebook')
      expect(sheetLabels).toContain('Platforms')
      expect(sheetLabels).toContain('Logs')
      expect(sheetLabels).toContain('Agent')
    })
  })

  describe('profileMenuItems', () => {
    it('contains profile-related menu items', () => {
      const labels = profileMenuItems.map((item) => item.label)
      expect(labels).toContain('Profile')
      expect(labels).toContain('API Key')
      expect(labels).toContain('Holdings')
      // Action Center moved from the main navbar into the profile dropdown,
      // positioned right after API Key.
      expect(labels).toContain('Action Center')
      expect(labels.indexOf('Action Center')).toBe(labels.indexOf('API Key') + 1)
      expect(labels).not.toContain('Agent')
    })
  })

  describe('isActiveRoute', () => {
    it('returns true for exact matches', () => {
      expect(isActiveRoute('/dashboard', '/dashboard')).toBe(true)
      expect(isActiveRoute('/orderbook', '/orderbook')).toBe(true)
      expect(isActiveRoute('/positions', '/positions')).toBe(true)
    })

    it('returns false for non-matching routes', () => {
      expect(isActiveRoute('/dashboard', '/orderbook')).toBe(false)
      expect(isActiveRoute('/positions', '/holdings')).toBe(false)
    })

    it('does not prefix match', () => {
      // No nav item owns nested pages, so neither a child path nor a longer
      // name that merely starts with the href may light the tab up.
      expect(isActiveRoute('/dashboard/sub', '/dashboard')).toBe(false)
      expect(isActiveRoute('/orderbookextra', '/orderbook')).toBe(false)
    })
  })

  describe('navGroups', () => {
    const grouped = navGroups.flatMap((group) => group.items)

    it('holds the seven groups in the order the rail shows them', () => {
      expect(navGroups.map((group) => group.label)).toEqual([
        'Home',
        'Books',
        'Terminals',
        'Tools',
        'Automate',
        'Data',
        'System',
      ])
    })

    it('lists every navbar and profile menu entry, and Docs, exactly once', () => {
      const expected = [
        ...navItems.map((item) => item.href),
        ...profileMenuItems.map((item) => item.href),
        externalLinks.docs.href,
      ]
      const hrefs = grouped.map((item) => item.href)

      expect(new Set(hrefs).size).toBe(hrefs.length)
      expect([...hrefs].sort()).toEqual([...expected].sort())
    })

    it("keeps each entry's label and icon from the menu it came from", () => {
      for (const item of [...navItems, ...profileMenuItems]) {
        const regrouped = grouped.find((candidate) => candidate.href === item.href)
        expect(regrouped?.label).toBe(item.label)
        expect(regrouped?.icon).toBe(item.icon)
      }
    })
  })

  describe('navSection', () => {
    const entries = navGroups.flatMap((group) => group.items)

    it('is the page itself when it has an entry', () => {
      expect(navSection('/logs', entries)?.href).toBe('/logs')
    })

    it('is the entry whose path is the longest prefix of a sub-page', () => {
      expect(navSection('/logs/live', entries)?.href).toBe('/logs')
      expect(navSection('/python/42/edit', entries)?.href).toBe('/python')
    })

    it('does not match a longer name that merely starts with an entry', () => {
      expect(navSection('/orderbookextra', entries)).toBeUndefined()
    })

    it('puts a page the Tools hub lists under Tools', () => {
      expect(navSection('/optionchain', entries, ['/optionchain'])?.href).toBe('/tools')
      expect(navSection('/optionchain', entries)).toBeUndefined()
    })
  })
})
