/**
 * The sections of /agent/config, in the order its section list shows them.
 * Each has its own address, /agent/config/<slug>, which the server also serves.
 */
export const CONFIG_SECTIONS = [
  {
    slug: 'models',
    title: 'Models',
    hint: 'Add models, set the default and reasoning',
    wide: true,
  },
  { slug: 'engines', title: 'Engines', hint: 'Coding agents and a backup', wide: false },
  {
    slug: 'behaviour',
    title: 'Behaviour and limits',
    hint: 'Quick model, memory, usage, spend',
    wide: false,
  },
  { slug: 'usage', title: 'Usage', hint: 'Tokens and spend by week', wide: true },
  { slug: 'trading', title: 'Trading', hint: 'Orders from the agent', wide: false },
  { slug: 'chat-apps', title: 'Chat apps', hint: 'Telegram and WhatsApp', wide: false },
  { slug: 'connectors', title: 'Connectors', hint: 'Tools from MCP servers', wide: false },
  { slug: 'web-search', title: 'Web search', hint: 'Search and page reading', wide: false },
  { slug: 'voice', title: 'Voice', hint: 'Talk to the agent', wide: false },
  {
    slug: 'move',
    title: 'Move your agent',
    hint: 'Export and import everything',
    wide: false,
  },
] as const

export type ConfigSection = (typeof CONFIG_SECTIONS)[number]
export type ConfigSectionSlug = ConfigSection['slug']

export function sectionPath(slug: ConfigSectionSlug): string {
  return `/agent/config/${slug}`
}

/** The section an address names; with no slug, the first. Null for a slug that is not a section. */
export function sectionAt(slug: string | undefined): ConfigSection | null {
  if (slug === undefined) return CONFIG_SECTIONS[0]
  return CONFIG_SECTIONS.find((section) => section.slug === slug) ?? null
}
