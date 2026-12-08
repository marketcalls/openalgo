import type { McpConnector, McpConnectorsListing, McpConnectorTool } from '@/api/agentMcp'

export const NSE_DISCLAIMER =
  'NSE provides this data for informational and educational purposes, not for real-time trading, commercial deployment, or training AI models.'

function readTools(names: string[]): McpConnectorTool[] {
  return names.map((name) => ({ name, access: 'read', description: '', read_only_hint: null }))
}

export function builtinConnector(overrides: Partial<McpConnector> = {}): McpConnector {
  return {
    key: 'nse_bhavcopy',
    source: 'builtin',
    title: 'NSE bhavcopy',
    description: 'End-of-day prices and volumes for NSE cash market stocks.',
    use_for: 'NSE end-of-day history.',
    url: 'https://mcp.nseindia.in/bhavcopy/cm/mcp',
    enabled: true,
    status: 'available',
    status_message: null,
    vendor: 'National Stock Exchange of India Limited',
    module_slug: null,
    has_logo: false,
    logo_notice: null,
    data_disclaimer: NSE_DISCLAIMER,
    terms_url: 'https://www.nseindia.com/static/nse-terms-of-use',
    privacy_url: null,
    auth: { type: 'none' },
    headers: [],
    tools: readTools(['get_stock_history', 'get_52_week_high_low', 'nse_lookup_symbol']),
    trusted_tools: [],
    last_test_ok: null,
    last_tested_at: null,
    last_test_message: null,
    test_current: false,
    oauth: null,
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
      { name: 'get_fundamentals', access: 'read', description: '', read_only_hint: null },
      { name: 'create_price_alert', access: 'write', description: '', read_only_hint: null },
    ],
    trusted_tools: [],
    last_test_ok: null,
    last_tested_at: null,
    last_test_message: null,
    test_current: false,
    oauth: null,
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
    trusted_tools: [],
    last_test_ok: null,
    last_tested_at: null,
    last_test_message: null,
    test_current: false,
    oauth: null,
    ...overrides,
  }
}

export const TESTED_TOOLS: McpConnectorTool[] = [
  { name: 'search_notes', access: null, description: 'Search the notes.', read_only_hint: true },
  { name: 'save_note', access: null, description: 'Save a note.', read_only_hint: null },
]

export function listingOf(
  servers: McpConnector[],
  overrides: Partial<McpConnectorsListing> = {}
): McpConnectorsListing {
  return { enabled: true, servers, max_custom: 20, ...overrides }
}
