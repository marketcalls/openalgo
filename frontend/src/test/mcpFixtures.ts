import type {
  McpConnector,
  McpConnectorsListing,
  McpConnectorTool,
  McpModule,
} from '@/api/agentMcp'

export const NSE_DISCLAIMER =
  'NSE provides this data for informational and educational purposes, not for real-time trading, commercial deployment, or training AI models.'

export function tool(name: string, overrides: Partial<McpConnectorTool> = {}): McpConnectorTool {
  return {
    name,
    title: '',
    access: null,
    description: '',
    read_only_hint: null,
    destructive_hint: null,
    group: 'write',
    permission: 'ask',
    own_permission: null,
    locked: null,
    ...overrides,
  }
}

function readTools(names: string[]): McpConnectorTool[] {
  return names.map((name) => tool(name, { access: 'read', group: 'read', permission: 'allow' }))
}

export const WRITE_LOCK =
  "OpenAlgo's review of this connector marks it as a tool that changes something, so it always asks you first."

export function builtinConnector(overrides: Partial<McpConnector> = {}): McpConnector {
  return {
    key: 'nse_bhavcopy',
    source: 'builtin',
    title: 'NSE bhavcopy',
    description: 'End-of-day prices and volumes for NSE cash market stocks.',
    use_for: 'NSE end-of-day history.',
    url: 'https://mcp.nseindia.in/bhavcopy/cm/mcp',
    host: 'mcp.nseindia.in',
    enabled: true,
    status: 'available',
    status_message: null,
    vendor: 'National Stock Exchange of India Limited',
    module_slug: 'nse',
    has_logo: false,
    logo_notice: null,
    data_disclaimer: NSE_DISCLAIMER,
    terms_url: 'https://www.nseindia.com/static/nse-terms-of-use',
    privacy_url: null,
    auth: { type: 'none' },
    headers: [],
    tools: readTools(['get_stock_history', 'get_52_week_high_low', 'nse_lookup_symbol']),
    unavailable_tools: [],
    default_permission: null,
    last_test_ok: null,
    last_tested_at: null,
    last_test_message: null,
    test_current: false,
    oauth: null,
    auth_method: null,
    server_info: null,
    has_views: false,
    show_views: true,
    ...overrides,
  }
}

export function nseCashMarket(overrides: Partial<McpConnector> = {}): McpConnector {
  return builtinConnector({
    key: 'nse_cm_market',
    title: 'NSE cash market',
    description: 'A live snapshot of the NSE cash market, delayed by 1 to 3 minutes.',
    url: 'https://mcp.nseindia.in/cmmkt/mcp',
    tools: readTools(['cm_get_stock_quote', 'cm_get_live_gainers']),
    ...overrides,
  })
}

export function moduleConnector(overrides: Partial<McpConnector> = {}): McpConnector {
  return {
    key: 'exampledata_eod',
    source: 'module',
    title: 'Example Data end-of-day',
    description: 'Daily prices and corporate actions for NSE and BSE stocks.',
    use_for: 'Fundamentals.',
    url: 'https://mcp.example.com/eod/mcp',
    host: 'mcp.example.com',
    enabled: false,
    status: 'available',
    status_message: null,
    vendor: 'Example Data Ltd',
    module_slug: 'exampledata',
    has_logo: true,
    logo_notice: 'The Example Data logo is a trademark of Example Data Ltd, shown with permission.',
    data_disclaimer: 'Prices are delayed by up to 15 minutes and are for information only.',
    terms_url: 'https://www.example.com/terms',
    privacy_url: 'https://www.example.com/privacy',
    auth: {
      type: 'header',
      header_name: 'X-API-Key',
      label: 'Example Data API key',
      help: 'Create a key on the Example Data account page.',
    },
    headers: [{ name: 'X-API-Key', set: false, fingerprint: null }],
    tools: [
      tool('get_fundamentals', {
        title: 'Company fundamentals',
        access: 'read',
        group: 'read',
        permission: 'allow',
      }),
      tool('create_price_alert', { access: 'write', locked: WRITE_LOCK }),
    ],
    unavailable_tools: [],
    default_permission: null,
    last_test_ok: null,
    last_tested_at: null,
    last_test_message: null,
    test_current: false,
    oauth: null,
    auth_method: null,
    server_info: null,
    has_views: false,
    show_views: true,
    ...overrides,
  }
}

export function customConnector(overrides: Partial<McpConnector> = {}): McpConnector {
  return {
    key: 'acme',
    source: 'custom',
    title: 'Acme research',
    description: 'Research notes.',
    use_for: '',
    url: 'https://mcp.acme.example/mcp',
    host: 'mcp.acme.example',
    enabled: false,
    status: 'available',
    status_message: null,
    vendor: null,
    module_slug: null,
    has_logo: false,
    logo_notice: null,
    data_disclaimer: null,
    terms_url: null,
    privacy_url: null,
    auth: { type: 'none' },
    headers: [{ name: 'X-Api-Key', set: true, fingerprint: '...wxyz sha256:0123456789ab' }],
    tools: [],
    unavailable_tools: [],
    default_permission: null,
    last_test_ok: null,
    last_tested_at: null,
    last_test_message: null,
    test_current: false,
    oauth: null,
    auth_method: 'header',
    server_info: null,
    has_views: false,
    show_views: true,
    ...overrides,
  }
}

export const TESTED_TOOLS: McpConnectorTool[] = [
  tool('search_notes', {
    description: 'Search the notes.',
    read_only_hint: true,
    group: 'read',
    permission: 'allow',
  }),
  tool('save_note', { description: 'Save a note.', permission: 'allow' }),
]

export function nseModule(overrides: Partial<McpModule> = {}): McpModule {
  return {
    slug: 'nse',
    name: 'NSE India',
    vendor: 'National Stock Exchange of India Limited',
    summary: 'End-of-day and live market data from NSE.',
    description: 'Public NSE data.',
    highlights: [],
    category: 'market-data',
    homepage: 'https://www.nseindia.com/',
    version: '1.0.0',
    terms_url: 'https://www.nseindia.com/static/nse-terms-of-use',
    privacy_url: null,
    data_disclaimer: NSE_DISCLAIMER,
    has_logo: false,
    logo_notice: null,
    keys: ['nse_bhavcopy', 'nse_cm_market'],
    hosts: ['mcp.nseindia.in'],
    ...overrides,
  }
}

export function exampleModule(overrides: Partial<McpModule> = {}): McpModule {
  return {
    slug: 'exampledata',
    name: 'Example Data',
    vendor: 'Example Data Ltd',
    summary: 'End-of-day prices and fundamentals.',
    description: 'Example Data publishes end-of-day prices and fundamentals.',
    highlights: [{ title: 'Fundamentals', text: 'Quarterly results for every listed company.' }],
    category: 'fundamentals',
    homepage: 'https://www.example.com/',
    version: '1.0.0',
    terms_url: 'https://www.example.com/terms',
    privacy_url: 'https://www.example.com/privacy',
    data_disclaimer: 'Prices are delayed by up to 15 minutes and are for information only.',
    has_logo: true,
    logo_notice: 'The Example Data logo is a trademark of Example Data Ltd, shown with permission.',
    keys: ['exampledata_eod'],
    hosts: ['mcp.example.com'],
    ...overrides,
  }
}

/** The bundled modules a listing names: NSE and Example Data, whichever of their rows are given. */
export function modulesFor(servers: McpConnector[]): McpModule[] {
  const slugs = new Set(servers.map((server) => server.module_slug))
  return [nseModule(), exampleModule()].filter((module) => slugs.has(module.slug))
}

export function listingOf(
  servers: McpConnector[],
  overrides: Partial<McpConnectorsListing> = {}
): McpConnectorsListing {
  return { enabled: true, servers, modules: modulesFor(servers), max_custom: 20, ...overrides }
}
