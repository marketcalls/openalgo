import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs'
import { dirname, join, relative, resolve, sep } from 'node:path'
import { describe, expect, it } from 'vitest'

const SRC = join(process.cwd(), 'src')
const AGENT = join(SRC, 'components', 'agent')

/** Every surface that names a vendor, engine or connector. Files a later release adds are checked once they exist. */
const VENDOR_SURFACES = [
  'components/agent/config/EnginesPanel.tsx',
  'components/agent/config/DeviceCodeCard.tsx',
  'components/agent/config/ChatGptSubscriptionPanel.tsx',
  'components/agent/config/McpPanel.tsx',
  'components/agent/config/McpConnectorDialog.tsx',
  'components/agent/ModelPicker.tsx',
  'components/agent/EngineRequestCard.tsx',
  'components/agent/UsageBadge.tsx',
]

const LOGO_RULES: Array<[string, RegExp]> = [
  [
    'an image file import',
    /(?:\bfrom\s*|\bimport\s*\(?\s*)['"][^'"]+\.(?:svg|png|jpe?g|gif|webp|ico|avif)(?:\?[^'"]*)?['"]/i,
  ],
  ['an <img> element', /<img\b/i],
  ['the provider monogram tiles', /\bfrom\s*['"][^'"]*providerIcon['"]/],
  ['a favicon', /favicon/i],
]

/** Engine components draw no icon at all: names and states are plain text. */
const ENGINE_RULES: Array<[string, RegExp]> = [
  ...LOGO_RULES,
  ['an icon library', /\bfrom\s*['"][^'"]*(?:icon|lucide)[^'"]*['"]/i],
  ['an asset folder', /\bfrom\s*['"](?:@\/assets|[./]*(?:assets|public))\/[^'"]*['"]/i],
  ['an <svg> element', /<svg\b/i],
  ['a background image', /background-?image|bg-\[url/i],
]

function offences(source: string, rules: Array<[string, RegExp]>): string[] {
  return rules.filter(([, pattern]) => pattern.test(source)).map(([name]) => name)
}

function sourceFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name)
    if (entry.isDirectory()) return sourceFiles(path)
    return /\.tsx?$/.test(entry.name) && !entry.name.includes('.test.') ? [path] : []
  })
}

function resolveImport(from: string, specifier: string): string | null {
  let base: string
  if (specifier.startsWith('@/')) base = join(SRC, specifier.slice(2))
  else if (specifier.startsWith('.')) base = resolve(dirname(from), specifier)
  else return null
  for (const candidate of [base, `${base}.tsx`, `${base}.ts`, join(base, 'index.tsx')]) {
    if (existsSync(candidate) && statSync(candidate).isFile()) return candidate
  }
  return null
}

/** Engine components, and every module under components/agent they import, transitively. */
function engineComponents(): string[] {
  const roots = sourceFiles(AGENT).filter((path) => {
    const name = path.slice(path.lastIndexOf(sep) + 1)
    return name.startsWith('Engine') || name === 'DeviceCodeCard.tsx'
  })
  const seen = new Set<string>()
  const queue = [...roots]
  while (queue.length > 0) {
    const file = queue.pop() as string
    if (seen.has(file)) continue
    seen.add(file)
    const source = readFileSync(file, 'utf8')
    for (const match of source.matchAll(/\bfrom\s*['"]([^'"]+)['"]/g)) {
      const target = resolveImport(file, match[1] ?? '')
      if (target?.startsWith(AGENT + sep) && !seen.has(target)) queue.push(target)
    }
  }
  return [...seen].sort()
}

function rel(path: string): string {
  return relative(SRC, path).split(sep).join('/')
}

describe('no logos on vendor surfaces', () => {
  it('catches every kind of offender it looks for', () => {
    const samples: Record<string, string> = {
      'an image file import': "import mark from '@/assets/vendor.svg?react'",
      'an <img> element': '<img src={logo} alt="" />',
      'the provider monogram tiles': "import { ProviderIcon } from './providerIcon'",
      'a favicon': "const url = 'https://example.invalid/favicon.ico'",
      'an icon library': "import { Bot } from 'lucide-react'",
      'an asset folder': "import brand from '@/assets/brand/mark'",
      'an <svg> element': '<svg viewBox="0 0 24 24" />',
      'a background image': 'className="bg-[url(\'/x.png\')]"',
    }
    for (const [name, sample] of Object.entries(samples)) {
      expect(offences(sample, ENGINE_RULES)).toContain(name)
    }
    expect(offences("import { Button } from '@/components/ui/button'", ENGINE_RULES)).toEqual([])
  })

  it('covers the engine components', () => {
    const files = engineComponents().map(rel)
    for (const expected of [
      'components/agent/config/EnginesPanel.tsx',
      'components/agent/config/DeviceCodeCard.tsx',
      'components/agent/config/EngineDeviceSignIn.tsx',
      'components/agent/config/EnginePathOverride.tsx',
      'components/agent/config/CopyButton.tsx',
    ]) {
      expect(files).toContain(expected)
    }
  })

  it('engine components import no image, icon or brand asset', () => {
    const found = engineComponents().flatMap((path) =>
      offences(readFileSync(path, 'utf8'), ENGINE_RULES).map((name) => `${rel(path)}: ${name}`)
    )
    expect(found).toEqual([])
  })

  it('vendor surfaces import no logo or provider tile', () => {
    const present = VENDOR_SURFACES.filter((file) => existsSync(join(SRC, file)))
    expect(present).toContain('components/agent/config/EnginesPanel.tsx')
    expect(present).toContain('components/agent/config/DeviceCodeCard.tsx')

    const found = present.flatMap((file) =>
      offences(readFileSync(join(SRC, file), 'utf8'), LOGO_RULES).map((name) => `${file}: ${name}`)
    )
    expect(found).toEqual([])
  })
})
