import { existsSync } from 'node:fs'
import { join } from 'node:path'

/**
 * The page's sans and mono stacks resolve to whatever the system has, so the
 * same page wraps and overflows differently on Windows, macOS and Linux. The
 * suite puts DejaVu in front of both stacks, from a folder that has it, so a
 * layout count means the same thing on every machine.
 */
export const PINNED_FAMILIES = ['DesignEvalSans', 'DesignEvalMono']
export const FONT_ROUTE = '/__design-eval/font/'

const FACES: { family: string; file: string; weights: string }[] = [
  { family: 'DesignEvalSans', file: 'DejaVuSans.ttf', weights: '100 550' },
  { family: 'DesignEvalSans', file: 'DejaVuSans-Bold.ttf', weights: '551 900' },
  { family: 'DesignEvalMono', file: 'DejaVuSansMono.ttf', weights: '100 550' },
  { family: 'DesignEvalMono', file: 'DejaVuSansMono-Bold.ttf', weights: '551 900' },
]

const LINUX_FOLDER = '/usr/share/fonts/truetype/dejavu'

/** The folder holding the DejaVu files: DESIGN_EVAL_FONT_DIR, else the one Debian and Ubuntu install. */
export function fontFolder(): string | undefined {
  const folders = [process.env.DESIGN_EVAL_FONT_DIR, LINUX_FOLDER].filter(
    (folder): folder is string => Boolean(folder)
  )
  return folders.find((folder) => FACES.every((face) => existsSync(join(folder, face.file))))
}

export function fontFile(folder: string, pathname: string): string | undefined {
  const name = pathname.slice(FONT_ROUTE.length)
  const face = FACES.find((item) => item.file === name)
  return face ? join(folder, face.file) : undefined
}

/** The stylesheet that loads the pinned faces and puts them first in the theme's font stacks. */
export function pinnedFontCss(): string {
  const faces = FACES.map(
    (face) =>
      `@font-face { font-family: '${face.family}'; src: url('${FONT_ROUTE}${face.file}') format('truetype'); font-weight: ${face.weights}; }`
  )
  return [
    ...faces,
    ":root { --font-sans: 'DesignEvalSans', ui-sans-serif, system-ui, sans-serif !important; --font-mono: 'DesignEvalMono', ui-monospace, monospace !important; }",
  ].join('\n')
}
