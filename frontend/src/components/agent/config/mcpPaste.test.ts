import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import {
  connectorUrlProblem,
  gapIn,
  headerNameProblem,
  type McpPaste,
  PASTE_MESSAGES,
  type PastedConnector,
  readMcpPaste,
  sameConnectorAddress,
  shellCommands,
  slugConnectorKey,
  uniqueConnectorKey,
} from './mcpPaste'

function connectors(paste: McpPaste | null): PastedConnector[] {
  if (!paste?.ok) throw new Error(`expected connectors, got ${JSON.stringify(paste)}`)
  return paste.connectors
}

function one(text: string): PastedConnector {
  const found = connectors(readMcpPaste(text))
  expect(found).toHaveLength(1)
  return found[0] as PastedConnector
}

function refusal(text: string): string {
  const paste = readMcpPaste(text)
  if (!paste || paste.ok) throw new Error(`expected a refusal, got ${JSON.stringify(paste)}`)
  return paste.message
}

const GATEWAY = `claude mcp add --transport http my-mcp https://mcp.example.com/route \\
  --header "CF-Access-Client-Id: $CF_ID" \\
  --header "CF-Access-Client-Secret: $CF_SECRET"`

const MANIFEST = {
  schema_version: 1,
  slug: 'exampledata',
  vendor: 'Example Data Ltd',
  homepage: 'https://www.example.com',
  data_disclaimer: 'Prices are delayed by up to 15 minutes.',
  module_version: '1.0.0',
  default_enabled: false,
  logo: 'logo.png',
  logo_notice: 'The Example Data logo is a trademark of Example Data Ltd.',
  servers: [
    {
      key: 'exampledata_eod',
      title: 'Example Data end-of-day',
      description: 'Daily prices and corporate actions.',
      use_for: 'Fundamentals the broker does not provide.',
      caveats: 'Prices are end of day.',
      url: 'https://mcp.example.com/eod/mcp',
      transport: 'streamable-http',
      auth: {
        type: 'header',
        header_name: 'X-API-Key',
        label: 'Example Data API key',
        help: 'Create a key at https://www.example.com/account/keys',
      },
      tools: [
        { name: 'get_fundamentals', access: 'read' },
        { name: 'get_corporate_actions', access: 'read' },
        { name: 'create_price_alert', access: 'write' },
      ],
    },
    {
      key: 'exampledata_live',
      title: 'Example Data live',
      description: 'Live quotes.',
      use_for: 'Quotes.',
      url: 'https://mcp.example.com/live/mcp',
      transport: 'streamable-http',
      auth: { type: 'none' },
      tools: [{ name: 'get_quote', access: 'read' }],
    },
  ],
}

describe('a bare address', () => {
  it('fills the address and names it after the host', () => {
    expect(one('https://mcp.acme.example/mcp')).toEqual({
      name: 'acme',
      title: 'acme',
      url: 'https://mcp.acme.example/mcp',
      description: '',
      useFor: '',
      headers: [],
      suggestedRead: [],
      vendor: null,
    })
    expect(one('  https://api.example.org/mcp  ').name).toBe('example')
  })

  it('takes http only on this computer', () => {
    expect(one('http://127.0.0.1:8765/mcp').url).toBe('http://127.0.0.1:8765/mcp')
    expect(one('http://localhost:8765/mcp').url).toBe('http://localhost:8765/mcp')
    expect(refusal('http://mcp.example.com/mcp')).toBe(PASTE_MESSAGES.notHttps)
    expect(refusal('http://10.0.0.5/mcp')).toBe(PASTE_MESSAGES.notHttps)
  })

  it('refuses an address with credentials in it, without repeating them', () => {
    const message = refusal('https://trader:hunter2secret@mcp.example.com/mcp')
    expect(message).toBe(PASTE_MESSAGES.credentials)
    expect(message).not.toContain('hunter2secret')
  })
})

describe('a claude mcp add line', () => {
  it('reads the transport, name, address and each header, asking for values that were variables', () => {
    expect(one(GATEWAY)).toMatchObject({
      name: 'my-mcp',
      title: 'my-mcp',
      url: 'https://mcp.example.com/route',
      headers: [
        {
          name: 'CF-Access-Client-Id',
          value: '',
          gap: { kind: 'variable', names: ['CF_ID'], before: '', after: '' },
        },
        {
          name: 'CF-Access-Client-Secret',
          value: '',
          gap: { kind: 'variable', names: ['CF_SECRET'], before: '', after: '' },
        },
      ],
    })
  })

  it('keeps real values, in either quote style, with -H, --opt=value and the scope ignored', () => {
    const connector = one(
      `claude mcp add -s user -t http docs 'https://mcp.example.com/mcp' -H 'X-Team: blue team' --header="Authorization: Bearer abc:def" --scope=project`
    )
    expect(connector.headers).toEqual([
      { name: 'X-Team', value: 'blue team' },
      { name: 'Authorization', value: 'Bearer abc:def' },
    ])
  })

  it('takes several headers after one --header flag', () => {
    const connector = one(
      'claude mcp add --transport http two https://two.example/mcp --header "A: 1" "B: 2"'
    )
    expect(connector.headers).toEqual([
      { name: 'A', value: '1' },
      { name: 'B', value: '2' },
    ])
  })

  it('flags braced variables, $(command) and placeholders, keeping the text around one gap', () => {
    const connector = one(
      `claude mcp add --transport http api https://api.example.com/mcp -H "Authorization: Bearer \${API_TOKEN}" -H "X-Key: $(op read op://vault/key)" -H "X-Other: YOUR_API_KEY"`
    )
    expect(connector.headers).toEqual([
      {
        name: 'Authorization',
        value: '',
        gap: { kind: 'variable', names: ['API_TOKEN'], before: 'Bearer ', after: '' },
      },
      {
        name: 'X-Key',
        value: '',
        gap: { kind: 'variable', names: ['op read op://vault/key'], before: '', after: '' },
      },
      {
        name: 'X-Other',
        value: '',
        gap: { kind: 'placeholder', names: ['YOUR_API_KEY'], before: '', after: '' },
      },
    ])
  })

  it('leaves a placeholder in the address for the form to flag', () => {
    const connector = one(
      'claude mcp add --transport http acme https://<your-tenant>.example.com/mcp'
    )
    expect(connector.url).toBe('https://<your-tenant>.example.com/mcp')
    expect(connectorUrlProblem(connector.url)).toContain('your-tenant')
  })

  it('joins continued lines from bash, PowerShell, cmd and Windows line endings', () => {
    const expected = {
      url: 'https://mcp.example.com/route',
      headers: [
        { name: 'A', value: '1' },
        { name: 'B', value: '2' },
      ],
    }
    expect(
      one(
        'claude mcp add --transport http g https://mcp.example.com/route \\\r\n  -H "A: 1" \\\r\n  -H "B: 2"'
      )
    ).toMatchObject(expected)
    expect(
      one(
        'claude mcp add --transport http g https://mcp.example.com/route `\n  -H "A: 1" `\n  -H "B: 2"'
      )
    ).toMatchObject(expected)
    expect(
      one(
        'claude mcp add --transport http g https://mcp.example.com/route ^\n  -H "A: 1" ^\n  -H "B: 2"'
      )
    ).toMatchObject(expected)
  })

  it('survives typographic quotes and dashes from a document', () => {
    const line =
      'claude mcp add \u2014transport http docs https://docs.example/mcp \u2014header \u201cX-Key: k1\u201d'
    expect(one(line).headers).toEqual([{ name: 'X-Key', value: 'k1' }])
  })

  it('takes several commands, one per line, as a choice', () => {
    const paste = readMcpPaste(
      '# two servers\n$ claude mcp add --transport http one https://one.example/mcp\nclaude mcp add --transport http two https://two.example/mcp'
    )
    expect(connectors(paste).map((connector) => connector.name)).toEqual(['one', 'two'])
  })

  it('reads claude mcp add-json with a URL entry', () => {
    const connector = one(
      `claude mcp add-json gate '{"type":"http","url":"https://mcp.example.com/route","headers":{"X-Plain":"v"}}' --scope user`
    )
    expect(connector).toMatchObject({ name: 'gate', headers: [{ name: 'X-Plain', value: 'v' }] })
  })

  it('refuses a stdio server with a sentence', () => {
    expect(
      refusal(
        'claude mcp add github -e GITHUB_TOKEN=ghp_abc -- npx -y @modelcontextprotocol/server-github'
      )
    ).toBe(PASTE_MESSAGES.stdio)
    expect(refusal('claude mcp add --transport stdio files -- uvx mcp-server-files')).toBe(
      PASTE_MESSAGES.stdio
    )
    expect(refusal('claude mcp add files -- node server.js')).toBe(PASTE_MESSAGES.stdio)
  })

  it('refuses the older SSE transport and a plain-http address', () => {
    expect(refusal('claude mcp add --transport sse docs https://mcp.example.com/sse')).toBe(
      PASTE_MESSAGES.sse
    )
    expect(refusal('claude mcp add --transport http docs http://mcp.example.com/mcp')).toBe(
      PASTE_MESSAGES.notHttps
    )
  })

  it('never repeats a value in a refusal', () => {
    const paste = readMcpPaste(
      'claude mcp add --transport http x https://x.example/mcp -H "Authorization Bearer sk-live-123"'
    )
    expect(paste).toEqual({ ok: false, message: PASTE_MESSAGES.badPair })
    expect(JSON.stringify(paste)).not.toContain('sk-live-123')
  })

  it('says when a name or an address is missing', () => {
    expect(refusal('claude mcp add --transport http lonely')).toBe(PASTE_MESSAGES.incomplete)
  })
})

describe('an mcpServers block', () => {
  it('reads URL entries with their headers', () => {
    const block = JSON.stringify({
      mcpServers: {
        docs: {
          type: 'http',
          url: 'https://mcp.example.com/mcp',
          headers: { Authorization: 'Bearer abc' },
        },
        quotes: { type: 'streamable-http', url: 'https://quotes.example.com/mcp' },
      },
    })
    expect(connectors(readMcpPaste(block))).toEqual([
      expect.objectContaining({
        name: 'docs',
        url: 'https://mcp.example.com/mcp',
        headers: [{ name: 'Authorization', value: 'Bearer abc' }],
      }),
      expect.objectContaining({ name: 'quotes', url: 'https://quotes.example.com/mcp' }),
    ])
  })

  it('skips a stdio entry beside a URL one, and says why', () => {
    const paste = readMcpPaste(
      JSON.stringify({
        mcpServers: {
          notes: { command: 'npx', args: ['-y', 'notes-mcp'], env: { NOTES_TOKEN: 'abc' } },
          docs: { url: 'https://mcp.example.com/mcp' },
        },
      })
    )
    expect(paste).toMatchObject({
      ok: true,
      connectors: [expect.objectContaining({ name: 'docs' })],
      skipped: [{ name: 'notes', reason: PASTE_MESSAGES.stdio }],
    })
    expect(JSON.stringify(paste)).not.toContain('abc')
  })

  it('refuses a block of stdio entries only', () => {
    expect(
      refusal(JSON.stringify({ mcpServers: { notes: { command: 'npx', args: ['notes-mcp'] } } }))
    ).toBe(PASTE_MESSAGES.stdio)
  })

  it('flags a braced variable or placeholder header value', () => {
    const connector = one(
      JSON.stringify({
        servers: {
          gh: {
            type: 'http',
            url: 'https://api.code.example/mcp/',
            headers: { Authorization: `Bearer \${input:github_token}`, 'X-Key': '<api-key>' },
          },
        },
      })
    )
    expect(connector.headers).toEqual([
      {
        name: 'Authorization',
        value: '',
        gap: { kind: 'variable', names: ['github_token'], before: 'Bearer ', after: '' },
      },
      {
        name: 'X-Key',
        value: '',
        gap: { kind: 'placeholder', names: ['api-key'], before: '', after: '' },
      },
    ])
  })

  it('reads a single entry', () => {
    expect(one(JSON.stringify({ name: 'solo', url: 'https://solo.example/mcp' })).name).toBe('solo')
  })

  it('refuses an SSE entry and a broken block', () => {
    expect(
      refusal(JSON.stringify({ mcpServers: { s: { type: 'sse', url: 'https://s.example/sse' } } }))
    ).toBe(PASTE_MESSAGES.sse)
    expect(refusal('{"mcpServers": ')).toBe(PASTE_MESSAGES.badJson)
  })
})

describe("a vendor's connector.json", () => {
  it('offers every server, filling the fields and marking read tools as suggestions', () => {
    const found = connectors(readMcpPaste(JSON.stringify(MANIFEST)))
    expect(found).toHaveLength(2)
    expect(found[0]).toEqual({
      name: 'exampledata_eod',
      title: 'Example Data end-of-day',
      url: 'https://mcp.example.com/eod/mcp',
      description: 'Daily prices and corporate actions.',
      useFor: 'Fundamentals the broker does not provide. Prices are end of day.',
      headers: [
        {
          name: 'X-API-Key',
          value: '',
          label: 'Example Data API key',
          help: 'Create a key at https://www.example.com/account/keys',
        },
      ],
      suggestedRead: ['get_fundamentals', 'get_corporate_actions'],
      vendor: 'Example Data Ltd',
    })
    expect(found[1]).toMatchObject({ name: 'exampledata_live', headers: [] })
  })

  it('carries no logo, disclaimer or trust from the manifest', () => {
    const [first] = connectors(readMcpPaste(JSON.stringify(MANIFEST)))
    expect(JSON.stringify(first)).not.toMatch(/logo|disclaimer|access/)
  })

  it('refuses another schema version, another transport and a plain-http server', () => {
    expect(refusal(JSON.stringify({ ...MANIFEST, schema_version: 2 }))).toBe(PASTE_MESSAGES.schema)
    const server = MANIFEST.servers[1]
    expect(
      refusal(JSON.stringify({ ...MANIFEST, servers: [{ ...server, transport: 'stdio' }] }))
    ).toBe(PASTE_MESSAGES.transport)
    expect(
      refusal(
        JSON.stringify({ ...MANIFEST, servers: [{ ...server, url: 'http://mcp.example.com/mcp' }] })
      )
    ).toBe(PASTE_MESSAGES.notHttps)
  })
})

describe('anything else', () => {
  it('says plainly that it is not a connector', () => {
    for (const garbage of [
      'hello world',
      'please connect my server',
      'claude --help',
      'claude mcp list',
      'git clone https://example.com/x.git',
      '{}',
      '[1, 2]',
      '{"mcpServers": {"a": 5}}',
    ]) {
      expect(refusal(garbage), garbage).toBe(PASTE_MESSAGES.notRecognized)
    }
  })

  it('refuses a bare launcher as a stdio server', () => {
    for (const line of [
      'npx -y @modelcontextprotocol/server-github',
      'GITHUB_TOKEN=abc uvx mcp-server-fetch',
      'pnpm dlx @acme/mcp-server',
      'docker run -i --rm acme/github-mcp-server',
    ]) {
      expect(refusal(line), line).toBe(PASTE_MESSAGES.stdio)
    }
  })

  it('reads blank text as nothing', () => {
    expect(readMcpPaste('   \n ')).toBeNull()
  })
})

describe('the pieces', () => {
  it('reads two addresses as one only where a server cannot tell them apart', () => {
    const at = 'https://mcp.acme.example/TeamA/mcp?desk=Blue'
    expect(sameConnectorAddress(at, 'HTTPS://MCP.Acme.Example/TeamA/mcp?desk=Blue')).toBe(true)
    expect(sameConnectorAddress(at, ' https://mcp.acme.example:443/TeamA/mcp?desk=Blue ')).toBe(
      true
    )
    expect(sameConnectorAddress('http://127.0.0.1:80/mcp', 'http://127.0.0.1/mcp')).toBe(true)
    expect(sameConnectorAddress('https://mcp.acme.example', 'https://mcp.acme.example/')).toBe(true)

    expect(sameConnectorAddress(at, 'https://mcp.acme.example/teama/mcp?desk=Blue')).toBe(false)
    expect(sameConnectorAddress(at, 'https://mcp.acme.example/TeamA/mcp?desk=blue')).toBe(false)
    expect(sameConnectorAddress(at, 'https://mcp.acme.example/TeamA/mcp/?desk=Blue')).toBe(false)
    expect(sameConnectorAddress(at, 'https://mcp.acme.example:8443/TeamA/mcp?desk=Blue')).toBe(
      false
    )
    expect(sameConnectorAddress('http://127.0.0.1:443/mcp', 'http://127.0.0.1/mcp')).toBe(false)
    expect(sameConnectorAddress('not an address', 'not an address')).toBe(false)
  })

  it('splits shell words like a POSIX shell', () => {
    expect(shellCommands(`a 'b c' "d \\"e\\"" f\\ g # comment\nh;i && j`)).toEqual([
      ['a', 'b c', 'd "e"', 'f g'],
      ['h'],
      ['i'],
      ['j'],
    ])
  })

  it('finds a variable or placeholder only where nothing real could be', () => {
    expect(gapIn('abc123')).toBeUndefined()
    expect(gapIn('Bearer sk-live-123')).toBeUndefined()
    expect(gapIn('price$')).toBeUndefined()
    expect(gapIn('$CF_ID')).toEqual({ kind: 'variable', names: ['CF_ID'], before: '', after: '' })
    expect(gapIn(`\${CF_ID:-fallback}`)).toEqual({
      kind: 'variable',
      names: ['CF_ID'],
      before: '',
      after: '',
    })
    expect(gapIn('key=<api key>;v=1')).toEqual({
      kind: 'placeholder',
      names: ['api key'],
      before: 'key=',
      after: ';v=1',
    })
  })

  it('checks an address the way the server does', () => {
    expect(connectorUrlProblem('https://mcp.example.com/mcp')).toBeNull()
    expect(connectorUrlProblem('http://127.0.0.1:9000/mcp')).toBeNull()
    expect(connectorUrlProblem('http://[::1]:9000/mcp')).toBeNull()
    expect(connectorUrlProblem('')).toBe(PASTE_MESSAGES.noAddress)
    expect(connectorUrlProblem('mcp.example.com')).toBe(PASTE_MESSAGES.notAddress)
    expect(connectorUrlProblem('ftp://mcp.example.com')).toBe(PASTE_MESSAGES.notAddress)
    expect(connectorUrlProblem('http://mcp.example.com/mcp')).toBe(PASTE_MESSAGES.notHttps)
    expect(connectorUrlProblem('https://a:b@mcp.example.com')).toBe(PASTE_MESSAGES.credentials)
    expect(connectorUrlProblem('https://mcp.example.com/$TENANT')).toContain('TENANT')
  })

  it('checks a header name', () => {
    expect(headerNameProblem('X-Api-Key')).toBeNull()
    expect(headerNameProblem('')).not.toBeNull()
    expect(headerNameProblem('X Api Key')).not.toBeNull()
    expect(headerNameProblem('Mcp-Session-Id')).toContain('sets')
  })

  it('makes a key the model can use, away from built-in names and taken keys', () => {
    expect(slugConnectorKey('My MCP')).toBe('my_mcp')
    expect(slugConnectorKey('my-mcp')).toBe('my_mcp')
    expect(slugConnectorKey('9 lives')).toBe('mcp_9_lives')
    expect(slugConnectorKey('x')).toBe('mcp_x')
    expect(slugConnectorKey('---')).toBe('')
    expect(slugConnectorKey('a'.repeat(40))).toHaveLength(32)
    expect(uniqueConnectorKey('openalgo', [])).toBe('openalgo_2')
    expect(uniqueConnectorKey('NSE bhavcopy', [])).toBe('nse_bhavcopy_2')
    expect(uniqueConnectorKey('acme', ['acme', 'acme_2'])).toBe('acme_3')
    expect(uniqueConnectorKey('', [])).toBe('connector')
    expect(uniqueConnectorKey('a'.repeat(40), ['a'.repeat(32)])).toMatch(/^a{30}_2$/)
  })
})

describe('attribution', () => {
  it('keeps the licence notice in the first line, and no enterprise path', () => {
    const source = readFileSync(
      join(process.cwd(), 'src', 'components', 'agent', 'config', 'mcpPaste.ts'),
      'utf8'
    )
    const first = source.split(/\r?\n/, 1)[0] ?? ''
    expect(first).toMatch(
      /^\/\/ Partly ported from \S+ \(.+\), Copyright 2026 .+ contributors, Apache License 2\.0; changed: .+\.$/
    )
    expect(source).not.toContain('enterprise/')
  })
})
