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
  'components/agent/ChatGptSignInAgainBanner.tsx',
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

/** Engine and ChatGPT sign-in components draw no icon at all: names and states are plain text. */
const ENGINE_RULES: Array<[string, RegExp]> = [
  ...LOGO_RULES,
  ['an icon library', /\bfrom\s*['"][^'"]*(?:icon|lucide)[^'"]*['"]/i],
  ['an asset folder', /\bfrom\s*['"](?:@\/assets|[./]*(?:assets|public))\/[^'"]*['"]/i],
  ['an <svg> element', /<svg\b/i],
  ['a background image', /background-?image|bg-\[url/i],
  ['a literal colour', /#[0-9a-f]{3,8}\b|\b(?:rgba?|hsla?|oklch)\(|-\[#/i],
]

/** Roots of the strict check besides the Engine* files; what they import under components/agent is checked too. */
const STRICT_ROOTS = new Set([
  'DeviceCodeCard.tsx',
  'ChatGptSubscriptionPanel.tsx',
  'ChatGptSignInAgainBanner.tsx',
])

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

/** Engine and ChatGPT sign-in components, and every module under components/agent they import, transitively. */
function strictComponents(): string[] {
  const roots = sourceFiles(AGENT).filter((path) => {
    const name = path.slice(path.lastIndexOf(sep) + 1)
    return name.startsWith('Engine') || STRICT_ROOTS.has(name)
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
      'a literal colour': 'className="bg-[#10a37f] text-white"',
    }
    for (const [name, sample] of Object.entries(samples)) {
      expect(offences(sample, ENGINE_RULES)).toContain(name)
    }
    expect(offences("import { Button } from '@/components/ui/button'", ENGINE_RULES)).toEqual([])
  })

  it('catches a brand colour however it is written', () => {
    for (const sample of [
      "const tile = '#10A37F'",
      'style={{ color: "rgb(16, 163, 127)" }}',
      'className="text-[#000]"',
      'fill="hsl(160 82% 35%)"',
    ]) {
      expect(offences(sample, ENGINE_RULES)).toContain('a literal colour')
    }
    expect(offences('className="text-amber-900 bg-muted/40"', ENGINE_RULES)).toEqual([])
  })

  it('covers the engine and ChatGPT sign-in components', () => {
    const files = strictComponents().map(rel)
    for (const expected of [
      'components/agent/config/EnginesPanel.tsx',
      'components/agent/config/DeviceCodeCard.tsx',
      'components/agent/config/EngineDeviceSignIn.tsx',
      'components/agent/config/EnginePathOverride.tsx',
      'components/agent/config/CopyButton.tsx',
      'components/agent/config/ChatGptSubscriptionPanel.tsx',
      'components/agent/config/chatGptSignIn.ts',
      'components/agent/config/useSecondsLeft.ts',
      'components/agent/ChatGptSignInAgainBanner.tsx',
    ]) {
      expect(files).toContain(expected)
    }
  })

  it('engine and ChatGPT sign-in components import no image, icon, brand asset or colour', () => {
    const found = strictComponents().flatMap((path) =>
      offences(readFileSync(path, 'utf8'), ENGINE_RULES).map((name) => `${rel(path)}: ${name}`)
    )
    expect(found).toEqual([])
  })

  it('vendor surfaces import no logo or provider tile', () => {
    const present = VENDOR_SURFACES.filter((file) => existsSync(join(SRC, file)))
    expect(present).toContain('components/agent/config/EnginesPanel.tsx')
    expect(present).toContain('components/agent/config/DeviceCodeCard.tsx')
    expect(present).toContain('components/agent/config/ChatGptSubscriptionPanel.tsx')
    expect(present).toContain('components/agent/ChatGptSignInAgainBanner.tsx')
    expect(present).toContain('components/agent/UsageBadge.tsx')

    const found = present.flatMap((file) =>
      offences(readFileSync(join(SRC, file), 'utf8'), LOGO_RULES).map((name) => `${file}: ${name}`)
    )
    expect(found).toEqual([])
  })
})
