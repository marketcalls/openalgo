import { parseAst } from 'vite'
import { classifyUtility, type Utility } from './tailwind.ts'

export interface IconUse {
  name: string
  sizePx?: number
  strokeWidth?: number
}

export interface FileFacts {
  path: string
  utilities: Utility[]
  hexColours: string[]
  rawButtons: number
  nonSemanticClickables: number
  sharedButtons: number
  tables: number
  icons: IconUse[]
  iconLibraries: string[]
  colourBySign: number
  explicitSign: boolean
  inlineStyleProps: string[]
  imports: string[]
  stateMarkers: {
    loading: boolean
    empty: boolean
    error: boolean
    retry: boolean
    toastError: boolean
    readsData: boolean
  }
  tabularNums: boolean
  variantUses: { component: string; variant: string; size: string }[]
  text: string[]
}

interface Node {
  type: string
  [key: string]: unknown
}

const HEX = /#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b/g
const CLASS_TOKEN = /^[!-]?[a-z0-9@[\]_:/.%#()\-',=*&>~+]+$/i
const SIGN_COLOUR = /\b(green|red|emerald|rose|profit|loss)\b|-(green|red|emerald|rose)-/
const LOADING =
  /<Skeleton\b|<Loader2\b|<LoaderCircle\b|<PageLoader\b|animate-spin|animate-pulse|>\s*Loading/
const EMPTY =
  /<EmptyState\b|\.length === 0|!\w+(\?)?\.length\b|>\s*No [a-zA-Z]|>\s*Nothing\b|['"`]No [a-z]+ [a-z]/
const ERROR =
  /\bisError\b|\berror \?|\berror &&|\{error\}|variant="destructive"|role="alert"|<Alert\b|ErrorState|loadError/
const RETRY = /\brefetch\(|>\s*Retry\b|>\s*Try again\b|['"]Try again|['"]Retry/
const PNL_WORDS = /pnl|p&l|m2m|profit|realized|realised|netchange|\bchange\b|\bchg\b/i
const READS_DATA =
  /\buseQuery\b|\bfetch\(|\baxios\b|\bapiClient\b|\bwebClient\b|Api\.\w+\(|\bapi\.(get|post)\(|from '@\/api\//
const TOAST_ERROR = /toast\.error\(/
const TABULAR = /\btabular-nums\b|\bmono-data\b|fontVariantNumeric/

const VARIANT_COMPONENTS = new Set([
  'Button',
  'Badge',
  'Alert',
  'Tabs',
  'TabsList',
  'Sheet',
  'SheetContent',
  'Dialog',
  'AlertDialog',
  'Card',
  'Table',
  'Select',
  'Input',
  'Switch',
  'Checkbox',
  'Tooltip',
  'Popover',
  'DropdownMenu',
  'Skeleton',
  'EmptyState',
  'Textarea',
  'Progress',
])
const CLICKABLE_TAGS = new Set([
  'div',
  'span',
  'li',
  'td',
  'tr',
  'img',
  'p',
  'section',
  'label',
  'svg',
])

function isNode(value: unknown): value is Node {
  return typeof value === 'object' && value !== null && typeof (value as Node).type === 'string'
}

function walk(
  node: Node,
  visit: (node: Node, parent: Node | undefined) => void,
  parent?: Node
): void {
  visit(node, parent)
  for (const key of Object.keys(node)) {
    const value = node[key]
    if (Array.isArray(value)) {
      for (const item of value) if (isNode(item)) walk(item, visit, node)
    } else if (isNode(value)) {
      walk(value, visit, node)
    }
  }
}

function jsxName(node: Node): string {
  const name = node.name as Node
  if (name.type === 'JSXIdentifier') return String(name.name)
  if (name.type === 'JSXMemberExpression')
    return `${jsxName({ type: 'x', name: name.object })}.${String((name.property as Node).name)}`
  return ''
}

function attribute(opening: Node, attr: string): Node | undefined {
  for (const item of opening.attributes as Node[]) {
    if (item.type === 'JSXAttribute' && (item.name as Node).name === attr) return item
  }
  return undefined
}

function literalStrings(node: Node | undefined): string[] {
  if (!node) return []
  const found: string[] = []
  walk(node, (inner) => {
    if (inner.type === 'Literal' && typeof inner.value === 'string') found.push(inner.value)
    if (inner.type === 'TemplateElement')
      found.push(String((inner.value as { cooked?: string }).cooked ?? ''))
  })
  return found
}

function numericAttribute(opening: Node, attr: string): number | undefined {
  const item = attribute(opening, attr)
  if (!item) return undefined
  const value = item.value as Node | null
  if (!value) return undefined
  if (value.type === 'Literal' && typeof value.value === 'string') return Number(value.value)
  if (value.type === 'JSXExpressionContainer') {
    const expression = value.expression as Node
    if (expression.type === 'Literal' && typeof expression.value === 'number')
      return expression.value
  }
  return undefined
}

function iconSizeFromClasses(classes: string[]): number | undefined {
  for (const chunk of classes) {
    for (const token of chunk.split(/\s+/)) {
      const match = /^(?:size|h)-(\d+(?:\.\d+)?)$/.exec(token)
      if (match) return Number(match[1]) * 4
      const bracket = /^(?:size|h)-\[(\d+)px\]$/.exec(token)
      if (bracket) return Number(bracket[1])
    }
  }
  return undefined
}

const SIGN_PREDICATE = /^(isProfit|isPositive|isNegative|isLoss|isGain|isUp|isDown)$/

function comparesWithZero(test: Node): boolean {
  if (test.type === 'CallExpression' && isNode(test.callee) && test.callee.type === 'Identifier') {
    return SIGN_PREDICATE.test(String(test.callee.name))
  }
  if (test.type !== 'BinaryExpression') return false
  if (!['>', '>=', '<', '<='].includes(String(test.operator))) return false
  const isZero = (side: unknown) => isNode(side) && side.type === 'Literal' && side.value === 0
  return isZero(test.left) || isZero(test.right)
}

function tokensOf(text: string, semantic: ReadonlySet<string>): Utility[] {
  const utilities: Utility[] = []
  for (const token of text.split(/\s+/)) {
    if (!token || token.length > 120 || !CLASS_TOKEN.test(token)) continue
    const utility = classifyUtility(token, semantic)
    if (utility.kind !== 'other' || (utility.arbitrary && /-\[/.test(utility.base)))
      utilities.push(utility)
  }
  return utilities
}

/** Reads one TypeScript or TSX source and returns the design facts the audit counts. */
export function scanSource(path: string, code: string, semantic: ReadonlySet<string>): FileFacts {
  const facts: FileFacts = {
    path,
    utilities: [],
    hexColours: [],
    rawButtons: 0,
    nonSemanticClickables: 0,
    sharedButtons: 0,
    tables: 0,
    icons: [],
    iconLibraries: [],
    colourBySign: 0,
    explicitSign: false,
    inlineStyleProps: [],
    imports: [],
    stateMarkers: {
      loading: false,
      empty: false,
      error: false,
      retry: false,
      toastError: false,
      readsData: false,
    },
    tabularNums: false,
    variantUses: [],
    text: [],
  }
  const lang = path.endsWith('.tsx') ? 'tsx' : 'ts'
  const program = parseAst(code, { lang }) as unknown as Node
  const lucideNames = new Set<string>()

  walk(program, (node) => {
    if (node.type === 'ImportDeclaration') {
      const source = String((node.source as Node).value)
      facts.imports.push(source)
      if (
        /^(lucide-react|react-icons|@heroicons|@radix-ui\/react-icons|@tabler\/icons)/.test(source)
      ) {
        facts.iconLibraries.push(source)
        if (source === 'lucide-react') {
          for (const spec of node.specifiers as Node[])
            lucideNames.add(String((spec.local as Node).name))
        }
      }
    }
    if (node.type === 'ImportExpression' && isNode(node.source) && node.source.type === 'Literal') {
      facts.imports.push(String(node.source.value))
    }
  })

  walk(program, (node) => {
    if (node.type === 'Literal' && typeof node.value === 'string') {
      facts.utilities.push(...tokensOf(node.value, semantic))
      facts.hexColours.push(...(node.value.match(HEX) ?? []))
      if (node.value === '+' || /^\+\s?$/.test(node.value)) facts.explicitSign = true
    }
    if (node.type === 'TemplateElement') {
      const cooked = String((node.value as { cooked?: string }).cooked ?? '')
      facts.utilities.push(...tokensOf(cooked, semantic))
      facts.hexColours.push(...(cooked.match(HEX) ?? []))
      if (/(^|\s)\+$/.test(cooked)) facts.explicitSign = true
    }
    if (node.type === 'JSXText') {
      const text = String(node.value).trim()
      if (text) facts.text.push(text)
    }
    if (node.type === 'Identifier' && node.name === 'signDisplay') facts.explicitSign = true
    if (node.type === 'IfStatement' && comparesWithZero(node.test as Node)) {
      if (literalStrings(node.consequent as Node).some((text) => SIGN_COLOUR.test(text)))
        facts.colourBySign += 1
    }
    if (
      node.type === 'LogicalExpression' &&
      node.operator === '&&' &&
      comparesWithZero(node.left as Node)
    ) {
      if (literalStrings(node.right as Node).some((text) => SIGN_COLOUR.test(text)))
        facts.colourBySign += 1
    }
    if (node.type === 'ConditionalExpression' && comparesWithZero(node.test as Node)) {
      const branches = [
        ...literalStrings(node.consequent as Node),
        ...literalStrings(node.alternate as Node),
      ]
      if (branches.some((text) => SIGN_COLOUR.test(text))) facts.colourBySign += 1
      if (branches.some((text) => text === '+' || text === '+ ')) facts.explicitSign = true
    }
    if (node.type === 'JSXOpeningElement') {
      const name = jsxName(node)
      if (VARIANT_COMPONENTS.has(name)) {
        const variant = literalStrings(attribute(node, 'variant'))[0] ?? 'default'
        const size = literalStrings(attribute(node, 'size'))[0] ?? 'default'
        facts.variantUses.push({ component: name, variant, size })
      }
      if (name === 'button') facts.rawButtons += 1
      if (name === 'Button') facts.sharedButtons += 1
      if (name === 'table' || name === 'Table') facts.tables += 1
      if (CLICKABLE_TAGS.has(name) && attribute(node, 'onClick')) facts.nonSemanticClickables += 1
      if (name === 'a' && attribute(node, 'onClick') && !attribute(node, 'href'))
        facts.nonSemanticClickables += 1
      if (lucideNames.has(name)) {
        const classes = literalStrings(attribute(node, 'className'))
        facts.icons.push({
          name,
          sizePx: numericAttribute(node, 'size') ?? iconSizeFromClasses(classes),
          strokeWidth: numericAttribute(node, 'strokeWidth'),
        })
      }
      const style = attribute(node, 'style')
      if (style && isNode(style.value) && style.value.type === 'JSXExpressionContainer') {
        const expression = style.value.expression as Node
        if (expression.type === 'ObjectExpression') {
          for (const prop of expression.properties as Node[]) {
            if (prop.type === 'Property' && isNode(prop.key) && prop.key.type === 'Identifier') {
              facts.inlineStyleProps.push(String(prop.key.name))
            }
          }
        }
      }
    }
  })

  facts.stateMarkers = {
    loading: LOADING.test(code),
    empty: EMPTY.test(code),
    error: ERROR.test(code),
    retry: RETRY.test(code),
    toastError: TOAST_ERROR.test(code),
    readsData: READS_DATA.test(code),
  }
  facts.tabularNums = TABULAR.test(code)
  if (!PNL_WORDS.test(code)) facts.colourBySign = 0
  return facts
}
