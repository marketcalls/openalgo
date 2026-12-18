import { readFileSync } from 'node:fs'
import { join } from 'node:path'

/**
 * The selectors `@custom-variant dark` in index.css matches, so a test can ask
 * whether an element takes its `dark:` classes: jsdom applies no Tailwind CSS.
 */
export function darkVariantSelector(): string {
  const css = readFileSync(join(process.cwd(), 'src', 'index.css'), 'utf8')
  const found = /@custom-variant dark \(&:is\((.+)\)\);/.exec(css)
  if (!found) throw new Error('index.css declares no dark variant')
  return found[1]
}
