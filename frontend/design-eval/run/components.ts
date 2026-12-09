import { readdirSync, readFileSync } from 'node:fs'
import { join, posix, relative, sep } from 'node:path'

/** Where each React component of the app is declared, so a violation can name the file to change. */
export interface ComponentIndex {
  /** Component name to the source files that declare it, relative to the frontend folder. */
  files: Record<string, string[]>
  /** The components declared under src/pages, the page a violation sits on. */
  pages: string[]
  /** Per source file, each imported name to the module it comes from, as a path under the frontend folder without extension. */
  imports: Record<string, Record<string, string>>
}

const DECLARATION = [
  /(?:^|\n)\s*(?:export\s+)?(?:default\s+)?function\s+([A-Z][A-Za-z0-9]*)\s*[(<]/g,
  /(?:^|\n)\s*(?:export\s+)?const\s+([A-Z][A-Za-z0-9]*)\s*(?::[^=\n]+)?=\s*(?:React\.)?(?:memo|forwardRef)?\s*\(?\s*(?:async\s+)?(?:function\b|\([^)]*\)\s*(?::[^=\n]+)?=>|[a-z_$][\w$]*\s*=>)/g,
]

/** The component names one source file declares. */
export function componentsIn(text: string): string[] {
  const names = new Set<string>()
  for (const pattern of DECLARATION) {
    for (const match of text.matchAll(pattern)) names.add(match[1])
  }
  return [...names]
}

const IMPORT = /import\s+(?:type\s+)?\{([^}]*)\}\s+from\s+['"]([^'"]+)['"]/g

/** The names a file imports from the app's own modules, each to its module path under the frontend folder. */
export function importsIn(file: string, text: string): Record<string, string> {
  const folder = file.slice(0, file.lastIndexOf('/'))
  const found: Record<string, string> = {}
  for (const [, names, from] of text.matchAll(IMPORT)) {
    const module = from.startsWith('@/')
      ? `src/${from.slice(2)}`
      : from.startsWith('.')
        ? posix.normalize(`${folder}/${from}`)
        : undefined
    if (!module) continue
    for (const part of names.split(',')) {
      const name = part
        .replace(/^\s*type\s+/, '')
        .split(/\s+as\s+/)
        .pop()
        ?.trim()
      if (name) found[name] = module
    }
  }
  return found
}

function sourceFiles(folder: string): string[] {
  return readdirSync(folder, { withFileTypes: true }).flatMap((entry) => {
    const path = join(folder, entry.name)
    if (entry.isDirectory())
      return entry.name === 'test' || entry.name === '__tests__' ? [] : sourceFiles(path)
    return /\.tsx$/.test(entry.name) && !/\.(test|spec|stories)\.tsx$/.test(entry.name)
      ? [path]
      : []
  })
}

export function indexComponents(frontend: string): ComponentIndex {
  const files: Record<string, string[]> = {}
  const pages = new Set<string>()
  const imports: Record<string, Record<string, string>> = {}
  for (const path of sourceFiles(join(frontend, 'src'))) {
    const name = relative(frontend, path).split(sep).join('/')
    const text = readFileSync(path, 'utf-8')
    imports[name] = importsIn(name, text)
    for (const component of componentsIn(text)) {
      files[component] = [...(files[component] ?? []), name]
      if (name.startsWith('src/pages/')) pages.add(component)
    }
  }
  return { files, pages: [...pages].sort(), imports }
}

/**
 * The file that declares a component, as rendered from `parent`'s file: the
 * parent's own file when it declares it, else the module the parent imports
 * it from, else one beside the parent, else the first.
 */
export function fileOf(index: ComponentIndex, name: string, parent?: string): string | undefined {
  const files = index.files[name]
  if (!files?.length) return undefined
  if (!parent || files.length === 1) return files[0]
  if (files.includes(parent)) return parent
  const module = index.imports[parent]?.[name]
  const imported =
    module && files.find((file) => file.replace(/\.tsx$/, '').replace(/\/index$/, '') === module)
  if (imported) return imported
  const folder = parent.slice(0, parent.lastIndexOf('/'))
  return files.find((file) => file.startsWith(`${folder}/`)) ?? files[0]
}

/** The file of each owner, nearest first, each resolved from the owner that rendered it. */
export function ownerFiles(index: ComponentIndex, owners: string[]): string[] {
  const files: string[] = new Array(owners.length).fill('')
  let parent: string | undefined
  for (let at = owners.length - 1; at >= 0; at -= 1) {
    const file = fileOf(index, owners[at], parent)
    files[at] = file ?? ''
    parent = file ?? parent
  }
  return files
}
