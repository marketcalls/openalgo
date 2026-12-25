// Partly ported from OpenMausBot (src/lib/mcp-paste.ts, shared/mcp-name.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: adapted to OpenAlgo's connector rules.

import { MCP_KEY_PATTERN, RESERVED_MCP_KEYS } from '@/api/agentMcp'

/** A value the paste could not give: a variable from the trader's terminal, or a placeholder from the instructions. */
export interface PasteGap {
  kind: 'variable' | 'placeholder'
  /** What to ask for: CF_ID, YOUR_API_KEY. */
  names: string[]
  /** The text around a single gap, so "Bearer $TOKEN" is saved as "Bearer " plus what is typed. */
  before: string
  after: string
}

/** A header from a paste. Security: the value is a secret and never goes into a message. */
export interface PastedHeader {
  name: string
  value: string
  gap?: PasteGap
  /** From a vendor manifest: what to call the value, and where to get one. */
  label?: string
  help?: string
}

export interface PastedConnector {
  /** The name the paste gave the server, from which a key is made. */
  name: string
  title: string
  url: string
  description: string
  useFor: string
  headers: PastedHeader[]
  /** Tools a vendor manifest marks `read`. Suggestions only: nothing is trusted until ticked. */
  suggestedRead: string[]
  vendor: string | null
}

export interface SkippedServer {
  name: string
  reason: string
}

export type McpPaste =
  | { ok: true; connectors: PastedConnector[]; skipped: SkippedServer[] }
  | { ok: false; message: string }

export const PASTE_MESSAGES = {
  notRecognized:
    "OpenAlgo could not read that. Paste the server's https address, a claude mcp add line, an mcpServers block or a vendor's connector.json.",
  badJson: 'That looks like JSON but it is not complete. Copy the whole block and paste it again.',
  incomplete: "That command is missing the connector's name or its address.",
  badPair:
    'A header in that command has no colon between its name and its value. Write it as "Name: value".',
  stdio:
    'That starts a program on this machine (a stdio server). OpenAlgo connects only to servers it reaches at an https address.',
  sse: 'That server uses the older SSE transport. OpenAlgo supports Streamable HTTP only, so ask the vendor for that address.',
  transport:
    'That server uses a transport OpenAlgo does not support. OpenAlgo supports Streamable HTTP only.',
  schema:
    'That connector.json is for a different version of OpenAlgo. Update OpenAlgo, or paste the server address instead.',
  notHttps:
    'OpenAlgo connects only to https addresses, or to http on this computer (127.0.0.1). Use the https address.',
  credentials:
    'The address has a user name or password in it. Put the key in a header instead, so it is stored encrypted.',
  notAddress: 'That is not a web address. It should start with https://.',
  noAddress: 'Enter the server address.',
} as const

class PasteError extends Error {
  readonly sentence: string
  constructor(sentence: string) {
    super(sentence)
    this.sentence = sentence
  }
}

const URL_START = /^https?:\/\//i
const ENV_PAIR = /^[A-Za-z_][A-Za-z0-9_]*=/
const HEADER_PAIR = /^[!#$%&'*+.^_`|~0-9A-Za-z-]+:/
const HEADER_NAME = /^[!#$%&'*+.^_`|~0-9A-Za-z-]+$/
const LAUNCHERS = new Set(['npx', 'uvx', 'bunx', 'node', 'python', 'python3', 'uv', 'docker'])
const DLX = new Set(['pnpm', 'yarn'])

/** Headers OpenAlgo's client sets itself on every request. */
const CLIENT_HEADERS = new Set([
  'accept',
  'connection',
  'content-length',
  'content-type',
  'host',
  'mcp-protocol-version',
  'mcp-session-id',
  'transfer-encoding',
  'user-agent',
])

/**
 * Read what a trader pasted to add a connector: a server address, a `claude mcp add`
 * or `claude mcp add-json` line, an `mcpServers` block, or a vendor's connector.json.
 * Null for blank text. A refusal is a sentence that never repeats a value it read.
 */
export function readMcpPaste(text: string): McpPaste | null {
  const trimmed = normalizeTypography(text).trim()
  if (!trimmed) return null
  try {
    const candidates = /^[{[]/.test(trimmed)
      ? fromJson(trimmed)
      : URL_START.test(trimmed) && !/\s/.test(trimmed)
        ? [remote(undefined, trimmed, [])]
        : fromCommands(trimmed)
    return settle(candidates)
  } catch (error) {
    if (error instanceof PasteError) return { ok: false, message: error.sentence }
    throw error
  }
}

type Candidate =
  | { ok: true; connector: PastedConnector }
  | { ok: false; name: string; reason: string }

function settle(candidates: Candidate[]): McpPaste {
  const connectors: PastedConnector[] = []
  const skipped: SkippedServer[] = []
  for (const candidate of candidates) {
    if (candidate.ok) connectors.push(candidate.connector)
    else skipped.push({ name: candidate.name, reason: candidate.reason })
  }
  if (connectors.length === 0) {
    return { ok: false, message: skipped[0]?.reason ?? PASTE_MESSAGES.notRecognized }
  }
  return { ok: true, connectors, skipped }
}

/** Word processors and chat apps turn quotes and `--` into typographic ones. */
function normalizeTypography(text: string): string {
  return text
    .replace(/[\u201c\u201d\u201e]/g, '"')
    .replace(/[\u2018\u2019]/g, "'")
    .replace(/(^|\s)[\u2013\u2014](?=[a-z])/g, '$1--')
}

/** POSIX-shell words, split into commands at newlines, `;` and `&&`. Backslash-, backtick- and caret-newline continue a line. */
export function shellCommands(text: string): string[][] {
  const commands: string[][] = []
  let words: string[] = []
  let word = ''
  let inWord = false
  const endWord = () => {
    if (inWord) words.push(word)
    word = ''
    inWord = false
  }
  const endCommand = () => {
    endWord()
    if (words.length) commands.push(words)
    words = []
  }
  const continuation = (at: number) =>
    text[at] === '\n' ? 1 : text[at] === '\r' && text[at + 1] === '\n' ? 2 : 0
  for (let i = 0; i < text.length; i += 1) {
    const c = text[i] as string
    if (c === '\\' || ((c === '`' || c === '^') && continuation(i + 1))) {
      const skip = continuation(i + 1)
      if (skip) {
        i += skip
        continue
      }
      if (i + 1 < text.length) {
        word += text[i + 1]
        inWord = true
        i += 1
      }
      continue
    }
    if (c === "'") {
      const end = text.indexOf("'", i + 1)
      if (end < 0) throw new PasteError(PASTE_MESSAGES.notRecognized)
      word += text.slice(i + 1, end)
      inWord = true
      i = end
      continue
    }
    if (c === '"') {
      let j = i + 1
      for (; j < text.length && text[j] !== '"'; j += 1) {
        if (text[j] === '\\' && j + 1 < text.length) {
          const skip = continuation(j + 1)
          if (skip) {
            j += skip
            continue
          }
          if ('"\\$`'.includes(text[j + 1] as string)) {
            word += text[j + 1]
            j += 1
            continue
          }
        }
        word += text[j]
      }
      if (j >= text.length) throw new PasteError(PASTE_MESSAGES.notRecognized)
      inWord = true
      i = j
      continue
    }
    if (c === '$' && text[i + 1] === '(') {
      const end = text.indexOf(')', i + 2)
      if (end < 0) throw new PasteError(PASTE_MESSAGES.notRecognized)
      word += text.slice(i, end + 1)
      inWord = true
      i = end
      continue
    }
    if (c === '#' && !inWord) {
      while (i + 1 < text.length && text[i + 1] !== '\n') i += 1
      continue
    }
    if (c === '\n' || c === ';') {
      endCommand()
      continue
    }
    if (c === '&' && text[i + 1] === '&') {
      endCommand()
      i += 1
      continue
    }
    if (/\s/.test(c)) {
      endWord()
      continue
    }
    word += c
    inWord = true
  }
  endCommand()
  return commands
}

function fromCommands(text: string): Candidate[] {
  const commands = shellCommands(text)
  if (!commands.length) throw new PasteError(PASTE_MESSAGES.notRecognized)
  return commands.map((words) => {
    const command = words[0] === '$' || words[0] === '>' ? words.slice(1) : words
    if (command[0] === 'claude' && command[1] === 'mcp' && command[2] === 'add')
      return fromClaudeAdd(command.slice(3))
    if (command[0] === 'claude' && command[1] === 'mcp' && command[2] === 'add-json')
      return fromClaudeAddJson(command.slice(3))
    let at = 0
    while (at < command.length && ENV_PAIR.test(command[at] as string)) at += 1
    const program = command[at] ?? ''
    if (LAUNCHERS.has(program) || (DLX.has(program) && command[at + 1] === 'dlx'))
      throw new PasteError(PASTE_MESSAGES.stdio)
    throw new PasteError(PASTE_MESSAGES.notRecognized)
  })
}

/** `claude mcp add [options] <name> <commandOrUrl> [args...]`, with options anywhere before `--`. */
function fromClaudeAdd(args: string[]): Candidate {
  let transport: string | undefined
  const env: string[] = []
  const headers: string[] = []
  const positionals: string[] = []
  let afterDashes: string[] = []
  for (let i = 0; i < args.length; i += 1) {
    const arg = args[i] as string
    if (arg === '--') {
      afterDashes = args.slice(i + 1)
      break
    }
    const option = /^(--[a-z][a-z-]*|-[a-zA-Z])(?:=([\s\S]*))?$/.exec(arg)
    if (!option) {
      positionals.push(arg)
      continue
    }
    const value = () => {
      if (option[2] !== undefined) return option[2]
      i += 1
      return args[i] ?? ''
    }
    const more = (pattern: RegExp, into: string[]) => {
      while (
        i + 1 < args.length &&
        pattern.test(args[i + 1] as string) &&
        !URL_START.test(args[i + 1] as string)
      ) {
        i += 1
        into.push(args[i] as string)
      }
    }
    switch (option[1]) {
      case '--transport':
      case '-t':
        transport = value().toLowerCase()
        break
      case '--header':
      case '-H':
        headers.push(value())
        if (option[2] === undefined) more(HEADER_PAIR, headers)
        break
      case '--env':
      case '-e':
        env.push(value())
        if (option[2] === undefined) more(ENV_PAIR, env)
        break
      case '--scope':
      case '-s':
      case '--client-id':
      case '--client-secret':
      case '--callback-port':
        value()
        break
      default:
        break
    }
  }
  const [name, target] = [...positionals, ...afterDashes]
  if (!name || !target) throw new PasteError(PASTE_MESSAGES.incomplete)
  if (transport === 'sse') return { ok: false, name, reason: PASTE_MESSAGES.sse }
  const isRemote =
    transport !== 'stdio' && env.length === 0 && (transport === 'http' || URL_START.test(target))
  if (!isRemote) return { ok: false, name, reason: PASTE_MESSAGES.stdio }
  return remote(name, target, headers.map(headerPair))
}

/** `claude mcp add-json [options] <name> <json>`: one server's entry. */
function fromClaudeAddJson(args: string[]): Candidate {
  const positionals: string[] = []
  for (let i = 0; i < args.length; i += 1) {
    const arg = args[i] as string
    if (arg === '--scope' || arg === '-s') {
      i += 1
      continue
    }
    if (arg.startsWith('-') && !arg.startsWith('{')) continue
    positionals.push(arg)
  }
  const [name, json] = positionals
  if (!name || !json) throw new PasteError(PASTE_MESSAGES.incomplete)
  const candidate = fromEntry(name, parseJson(json))
  if (!candidate) throw new PasteError(PASTE_MESSAGES.notRecognized)
  return candidate
}

function parseJson(text: string): unknown {
  try {
    return JSON.parse(text)
  } catch {
    throw new PasteError(PASTE_MESSAGES.badJson)
  }
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  Boolean(value) && typeof value === 'object' && !Array.isArray(value)

const str = (value: unknown): string => (typeof value === 'string' ? value : '')

/**
 * A vendor's connector.json, an `mcpServers` block (Claude Code, Cursor, Claude
 * Desktop), a `servers` block (VS Code), a bare `{name: entry}` map, or one entry.
 */
function fromJson(text: string): Candidate[] {
  const root = parseJson(text)
  if (!isRecord(root)) throw new PasteError(PASTE_MESSAGES.notRecognized)
  if ('schema_version' in root && Array.isArray(root.servers)) return fromManifest(root)
  const single = fromEntry(typeof root.name === 'string' ? root.name : undefined, root)
  if (single) return [single]
  const block = isRecord(root.mcpServers)
    ? root.mcpServers
    : isRecord(root.servers)
      ? root.servers
      : root
  const candidates = Object.entries(block).map(([name, entry]) => fromEntry(name, entry))
  if (!candidates.length || candidates.some((candidate) => !candidate))
    throw new PasteError(PASTE_MESSAGES.notRecognized)
  return candidates as Candidate[]
}

function fromEntry(name: string | undefined, entry: unknown): Candidate | null {
  if (!isRecord(entry)) return null
  const url = str(entry.url) || str(entry.serverUrl)
  const type = str(entry.type).toLowerCase()
  const label = name ?? 'server'
  if (url) {
    if (type === 'sse') return { ok: false, name: label, reason: PASTE_MESSAGES.sse }
    if (type && !['http', 'streamable-http', 'streamablehttp', 'streamable_http'].includes(type))
      return { ok: false, name: label, reason: PASTE_MESSAGES.transport }
    const headers = isRecord(entry.headers)
      ? Object.entries(entry.headers)
          .filter((pair): pair is [string, string] => typeof pair[1] === 'string')
          .map(([key, value]) => secret(key, value))
      : []
    return remote(name, url, headers)
  }
  if (typeof entry.command === 'string' && entry.command.trim())
    return { ok: false, name: label, reason: PASTE_MESSAGES.stdio }
  return null
}

/** A vendor's connector.json, schema_version 1: every server becomes a custom connector draft. */
function fromManifest(root: Record<string, unknown>): Candidate[] {
  if (root.schema_version !== 1) throw new PasteError(PASTE_MESSAGES.schema)
  const vendor = str(root.vendor).trim() || null
  const servers = (root.servers as unknown[]).filter(isRecord)
  if (!servers.length) throw new PasteError(PASTE_MESSAGES.notRecognized)
  return servers.map((server): Candidate => {
    const name = str(server.key) || str(server.title) || 'server'
    const transport = str(server.transport).toLowerCase()
    if (transport && transport !== 'streamable-http')
      return { ok: false, name, reason: PASTE_MESSAGES.transport }
    const url = str(server.url)
    if (!url) return { ok: false, name, reason: PASTE_MESSAGES.noAddress }
    const auth = isRecord(server.auth) ? server.auth : {}
    const headerName = str(auth.header_name).trim()
    const headers: PastedHeader[] =
      auth.type === 'header' && headerName
        ? [
            {
              name: headerName,
              value: '',
              label: str(auth.label).trim() || headerName,
              help: str(auth.help).trim(),
            },
          ]
        : []
    const suggestedRead = (Array.isArray(server.tools) ? server.tools : [])
      .filter(isRecord)
      .filter((tool) => tool.access === 'read' && typeof tool.name === 'string')
      .map((tool) => tool.name as string)
    const candidate = remote(name, url, headers)
    if (!candidate.ok) return candidate
    return {
      ok: true,
      connector: {
        ...candidate.connector,
        title: str(server.title).trim() || candidate.connector.title,
        description: str(server.description).trim(),
        useFor: [str(server.use_for).trim(), str(server.caveats).trim()].filter(Boolean).join(' '),
        suggestedRead,
        vendor,
      },
    }
  })
}

function remote(name: string | undefined, url: string, headers: PastedHeader[]): Candidate {
  const label = name ?? hostName(url)
  const problem = addressRefusal(url)
  if (problem) return { ok: false, name: label, reason: problem }
  return {
    ok: true,
    connector: {
      name: label,
      title: label,
      url,
      description: '',
      useFor: '',
      headers,
      suggestedRead: [],
      vendor: null,
    },
  }
}

/** Refusals a paste cannot be filled in with. A placeholder in the address is left for the form to flag. */
function addressRefusal(url: string): string | null {
  if (gapIn(url)) return null
  const problem = connectorUrlProblem(url)
  return problem === PASTE_MESSAGES.notAddress ? PASTE_MESSAGES.notRecognized : problem
}

function headerPair(pair: string): PastedHeader {
  const colon = pair.indexOf(':')
  if (colon <= 0) throw new PasteError(PASTE_MESSAGES.badPair)
  return secret(pair.slice(0, colon).trim(), pair.slice(colon + 1).trim())
}

function secret(name: string, value: string): PastedHeader {
  const gap = gapIn(value)
  return gap ? { name, value: '', gap } : { name, value }
}

const VARIABLE = /\$\{([^}]*)\}|\$\(([^)]*)\)|\$([A-Za-z_][A-Za-z0-9_]*)/g
const PLACEHOLDER = /<([^<>\s][^<>]{0,63})>|\b(YOUR[_-][A-Za-z0-9_-]+|your[_-][a-z0-9_-]+)\b/g

/**
 * A shell variable (`$CF_ID`, `${CF_ID}`, `$(...)`), a config variable
 * (`${env:X}`, `${input:x}`), or a placeholder (`<api-key>`, `YOUR_API_KEY`):
 * nothing that could be a real value.
 */
export function gapIn(value: string): PasteGap | undefined {
  const found: Array<{ start: number; end: number; name: string; kind: PasteGap['kind'] }> = []
  for (const match of value.matchAll(VARIABLE)) {
    const raw = (match[1] ?? match[2] ?? match[3] ?? '')
      .replace(/^(?:env|input):/, '')
      .replace(/:-[\s\S]*$/, '')
      .trim()
    found.push({
      start: match.index,
      end: match.index + match[0].length,
      name: raw || match[0],
      kind: 'variable',
    })
  }
  for (const match of value.matchAll(PLACEHOLDER)) {
    if (found.some((gap) => match.index < gap.end && match.index + match[0].length > gap.start))
      continue
    found.push({
      start: match.index,
      end: match.index + match[0].length,
      name: (match[1] ?? match[2] ?? '').trim(),
      kind: 'placeholder',
    })
  }
  if (!found.length) return undefined
  const names = [...new Set(found.map((gap) => gap.name))]
  const kind = found.some((gap) => gap.kind === 'variable') ? 'variable' : 'placeholder'
  const only = found.length === 1 ? (found[0] as (typeof found)[number]) : null
  return {
    kind,
    names,
    before: only ? value.slice(0, only.start) : '',
    after: only ? value.slice(only.end) : '',
  }
}

/** The sentence asking for what a gap left out. */
export function gapSentence(gap: PasteGap): string {
  const names = gap.names.join(', ')
  return gap.kind === 'variable'
    ? `The paste had ${names}, a variable from your terminal. Type its real value.`
    : `The paste had ${names}, a placeholder from the instructions. Type the real value.`
}

function isLoopback(hostname: string): boolean {
  return hostname === 'localhost' || hostname === '[::1]' || /^127(?:\.\d{1,3}){3}$/.test(hostname)
}

/** Why an address cannot be saved, or null. https, or http to this computer only, with no credentials and no placeholder. */
export function connectorUrlProblem(raw: string): string | null {
  const url = raw.trim()
  if (!url) return PASTE_MESSAGES.noAddress
  const gap = gapIn(url)
  if (gap) {
    const what = gap.kind === 'variable' ? 'a variable' : 'a placeholder'
    return `The address still has ${what} in it (${gap.names.join(', ')}). Put in the real value.`
  }
  let parsed: URL
  try {
    parsed = new URL(url)
  } catch {
    return PASTE_MESSAGES.notAddress
  }
  if (parsed.username || parsed.password) return PASTE_MESSAGES.credentials
  if (parsed.protocol === 'https:') return null
  if (parsed.protocol === 'http:' && isLoopback(parsed.hostname)) return null
  if (parsed.protocol === 'http:') return PASTE_MESSAGES.notHttps
  return PASTE_MESSAGES.notAddress
}

const SCHEME_AND_AUTHORITY = /^[a-z][a-z\d+.-]*:\/\/[^/?#]*/i

/**
 * An address as its server tells it apart: the scheme and host in lower case
 * and a default port dropped, since those name the same server; the path and
 * query kept exactly as written, since a server may read /TeamA and /teama as
 * two endpoints. Null when it is not an address.
 */
function comparableAddress(raw: string): string | null {
  const value = raw.trim()
  let parsed: URL
  try {
    parsed = new URL(value)
  } catch {
    return null
  }
  const rest = value.replace(SCHEME_AND_AUTHORITY, '')
  const path = rest.startsWith('/') ? rest : `/${rest}`
  return `${parsed.protocol}//${parsed.host}${path}`
}

/** Whether two connector addresses reach the same endpoint. */
export function sameConnectorAddress(a: string, b: string): boolean {
  const left = comparableAddress(a)
  return left !== null && left === comparableAddress(b)
}

/** Why a header name cannot be saved, or null. */
export function headerNameProblem(raw: string): string | null {
  const name = raw.trim()
  if (!name) return 'Enter the header name.'
  if (!HEADER_NAME.test(name))
    return `${name} is not a header name. Use letters, digits and hyphens, such as X-Api-Key.`
  if (CLIENT_HEADERS.has(name.toLowerCase()))
    return `OpenAlgo sets the ${name} header itself. Leave it out.`
  return null
}

const GENERIC_LABELS = new Set([
  'www',
  'mcp',
  'api',
  'server',
  'servers',
  'app',
  'remote',
  'sse',
  'gateway',
  'co',
  'com',
  'org',
  'net',
  'in',
  'ac',
  'gov',
])

/** A name from an address: mcp.acme.example is "acme". */
function hostName(url: string): string {
  let host: string
  try {
    host = new URL(url).hostname
  } catch {
    return 'server'
  }
  if (/^[\d.]+$/.test(host) || host.includes(':') || host === 'localhost') return 'local server'
  const labels = host.split('.').filter(Boolean)
  if (labels.length > 1) labels.pop()
  return labels.filter((label) => !GENERIC_LABELS.has(label)).at(-1) ?? labels.at(-1) ?? 'server'
}

/** A connector key from any text: lower-case letters, digits and `_`, starting with a letter, 2 to 32 long. */
export function slugConnectorKey(raw: string): string {
  const slug = raw
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '')
    .slice(0, 32)
    .replace(/_+$/, '')
  if (!slug) return ''
  const lettered = /^[a-z]/.test(slug) && slug.length >= 2 ? slug : `mcp_${slug}`
  return lettered.slice(0, 32).replace(/_+$/, '')
}

/** A key for a new connector that no row, built-in name or module already has: a taken one gets _2, _3 and so on. */
export function uniqueConnectorKey(raw: string, taken: Iterable<string>): string {
  const used = new Set([...taken, ...RESERVED_MCP_KEYS])
  const base = slugConnectorKey(raw) || 'connector'
  if (!used.has(base)) return base
  for (let n = 2; ; n += 1) {
    const suffix = `_${n}`
    const candidate = `${base.slice(0, 32 - suffix.length).replace(/_+$/, '')}${suffix}`
    if (!used.has(candidate) && MCP_KEY_PATTERN.test(candidate)) return candidate
  }
}
