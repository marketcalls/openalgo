// Partly ported from OpenMausBot (shared/app-frame/csp.test.ts, shared/app-frame/document.test.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: OpenAlgo's own origin is never a declared host.

import { describe, expect, it } from 'vitest'
import {
  APP_DOMAIN_LIMIT,
  appCsp,
  appNetwork,
  normalizeAppDomain,
  stripDocumentPreamble,
  viewDocument,
} from './csp'

const OWN = 'http://127.0.0.1:5000'
const FILTER = { websockets: true, loopback: false, own: OWN }

describe('a declared host', () => {
  it('keeps https and wss hosts with a dot, a leading wildcard and a port', () => {
    expect(normalizeAppDomain('https://esm.sh', FILTER)).toBe('https://esm.sh')
    expect(normalizeAppDomain('https://ESM.sh/', FILTER)).toBe('https://esm.sh')
    expect(normalizeAppDomain('https://*.example.com', FILTER)).toBe('https://*.example.com')
    expect(normalizeAppDomain('wss://live.example.com:8443', FILTER)).toBe(
      'wss://live.example.com:8443'
    )
  })

  it('refuses paths, wildcards, user info, quotes, bare names and other schemes', () => {
    for (const entry of [
      '*',
      'https://*.com',
      'https://example.com/path',
      'https://example.com?q=1',
      "https://example.com'",
      'https://a;b.com',
      'https://user@example.com',
      'https://localhost',
      'ftp://example.com',
      'javascript:alert(1)',
      'https://foo.*.example.com',
      'https://example.com:99999',
    ]) {
      expect(normalizeAppDomain(entry, FILTER), entry).toBeNull()
    }
  })

  it('keeps loopback http only for a connector on this computer', () => {
    expect(normalizeAppDomain('http://localhost:3000', FILTER)).toBeNull()
    expect(normalizeAppDomain('http://localhost:3000', { ...FILTER, loopback: true })).toBe(
      'http://localhost:3000'
    )
    expect(normalizeAppDomain('http://example.com', { ...FILTER, loopback: true })).toBeNull()
  })

  it('keeps a loopback ws connection only for a connector on this computer, and only to connect', () => {
    const local = { ...FILTER, loopback: true }
    expect(normalizeAppDomain('ws://127.0.0.1:3000', FILTER)).toBeNull()
    expect(normalizeAppDomain('ws://127.0.0.1:3000', local)).toBe('ws://127.0.0.1:3000')
    expect(normalizeAppDomain('ws://localhost:3000', local)).toBe('ws://localhost:3000')
    expect(normalizeAppDomain('ws://127.0.0.1:3000', { ...local, websockets: false })).toBeNull()
    expect(normalizeAppDomain('ws://example.com', local)).toBeNull()
    expect(normalizeAppDomain('ws://127.0.0.1:5000', local)).toBeNull()
  })

  it("never keeps OpenAlgo's own origin under any loopback name", () => {
    for (const own of ['http://127.0.0.1:5000', 'http://localhost:5000', 'http://[::1]:5000']) {
      const local = { websockets: true, loopback: true, own }
      for (const entry of [
        'http://127.0.0.1:5000',
        'http://localhost:5000',
        'ws://localhost:5000',
        'ws://127.0.0.1:5000',
      ]) {
        expect(normalizeAppDomain(entry, local), `${entry} under ${own}`).toBeNull()
      }
      expect(normalizeAppDomain('http://localhost:5001', local)).toBe('http://localhost:5001')
    }
  })

  it("keeps a local connector's own loopback port, ws included, whatever loopback name OpenAlgo runs under", () => {
    for (const own of [
      'http://127.0.0.1:5000',
      'http://localhost:5000',
      'http://[::1]:5000',
      'http://localhost',
      'http://127.0.0.1',
    ]) {
      const local = { websockets: true, loopback: true, own }
      for (const entry of ['ws://127.0.0.1:3000', 'ws://localhost:3000', 'http://localhost:3000']) {
        expect(normalizeAppDomain(entry, local), `${entry} under ${own}`).toBe(entry)
      }
      const network = appNetwork(
        { connect: ['ws://127.0.0.1:3000'], resources: [] },
        { loopback: true, own }
      )
      expect(appCsp(network), own).toContain('connect-src ws://127.0.0.1:3000;')
    }
  })

  it("refuses OpenAlgo's own origin on its default port under any loopback name", () => {
    for (const own of ['http://localhost', 'http://127.0.0.1', 'http://[::1]']) {
      const local = { websockets: true, loopback: true, own }
      for (const entry of [
        'http://localhost',
        'http://127.0.0.1:80',
        'ws://localhost:80',
        'ws://127.0.0.1',
      ]) {
        expect(normalizeAppDomain(entry, local), `${entry} under ${own}`).toBeNull()
      }
    }
  })

  it("never keeps OpenAlgo's own origin, by name, by port or by wildcard", () => {
    const local = { ...FILTER, loopback: true }
    expect(normalizeAppDomain('http://127.0.0.1:5000', local)).toBeNull()
    expect(normalizeAppDomain('http://127.0.0.1', local)).toBeNull()
    expect(normalizeAppDomain('http://127.0.0.1:5001', local)).toBe('http://127.0.0.1:5001')
    const hosted = { ...FILTER, own: 'https://trade.example.com' }
    expect(normalizeAppDomain('https://trade.example.com', hosted)).toBeNull()
    expect(normalizeAppDomain('https://*.example.com', hosted)).toBeNull()
    expect(normalizeAppDomain('wss://trade.example.com', hosted)).toBeNull()
    expect(normalizeAppDomain('https://api.example.com', hosted)).toBe('https://api.example.com')
  })
})

describe('the network and the policy', () => {
  it('splits what loads from what connects, and names what it refused', () => {
    const network = appNetwork(
      {
        connect: ['https://api.example.com', 'wss://live.example.com', OWN],
        resources: ['https://esm.sh', 'wss://x.example.com', 7],
      },
      { loopback: true, own: OWN }
    )
    expect(network).toEqual({
      connect: ['https://api.example.com', 'wss://live.example.com'],
      resources: ['https://esm.sh'],
      refused: [OWN, 'wss://x.example.com'],
    })
  })

  it('keeps at most 64 hosts in a list, each once', () => {
    const many = Array.from({ length: 70 }, (_, index) => `https://h${index}.example.com`)
    const network = appNetwork(
      { connect: [...many, 'https://h0.example.com'], resources: [] },
      { loopback: false, own: OWN }
    )
    expect(network.connect).toHaveLength(APP_DOMAIN_LIMIT)
    expect(network.refused).toHaveLength(6)
  })

  it("names neither 'self' nor any host the page did not declare, and denies by default", () => {
    const csp = appCsp({ connect: [], resources: [] })
    expect(csp).toContain("default-src 'none'")
    expect(csp).toContain("connect-src 'none'")
    expect(csp).toContain("frame-src 'none'")
    expect(csp).toContain("form-action 'none'")
    expect(csp).toContain("base-uri 'none'")
    expect(csp).not.toContain("'self'")
    expect(csp).not.toContain('https:')
    const declared = appCsp({ connect: ['https://api.example.com'], resources: ['https://esm.sh'] })
    expect(declared).toContain('connect-src https://api.example.com;')
    expect(declared).toContain(
      "script-src 'unsafe-inline' 'unsafe-eval' 'wasm-unsafe-eval' https://esm.sh"
    )
    expect(declared).toContain('img-src data: blob: https://esm.sh')
  })
})

describe('the page the frame writes', () => {
  it('leads with the policy, before any byte of the page', () => {
    const html = '﻿  <!-- hi --><?xml version="1.0"?><!DOCTYPE html><html><body>x</body></html>'
    const written = viewDocument(html, "default-src 'none'")
    expect(
      written.startsWith(
        '<!DOCTYPE html><meta http-equiv="Content-Security-Policy" content="default-src \'none\'">'
      )
    ).toBe(true)
    expect(written.endsWith('<html><body>x</body></html>')).toBe(true)
  })

  it('escapes the policy as an attribute', () => {
    expect(viewDocument('', 'a"b<c>&d')).toContain('content="a&quot;b&lt;c&gt;&amp;d"')
  })

  it('lets an unterminated comment swallow the rest, as a browser would', () => {
    expect(stripDocumentPreamble('<!-- <script>alert(1)</script>')).toBe('')
    expect(stripDocumentPreamble('<!DOCTYPE html')).toBe('')
  })
})
