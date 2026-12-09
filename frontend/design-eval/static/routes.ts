import { parseAst } from 'vite'

export type RouteLayout = 'public' | 'Layout' | 'FullWidthLayout'

export interface RouteEntry {
  path: string
  component: string
  module?: string
  layout: RouteLayout
  redirectTo?: string
}

interface Node {
  type: string
  [key: string]: unknown
}

function isNode(value: unknown): value is Node {
  return typeof value === 'object' && value !== null && typeof (value as Node).type === 'string'
}

function children(node: Node): Node[] {
  const found: Node[] = []
  for (const key of Object.keys(node)) {
    const value = node[key]
    if (Array.isArray(value)) found.push(...value.filter(isNode))
    else if (isNode(value)) found.push(value)
  }
  return found
}

function find(node: Node, predicate: (node: Node) => boolean, out: Node[] = []): Node[] {
  if (predicate(node)) out.push(node)
  for (const child of children(node)) find(child, predicate, out)
  return out
}

function nameOf(element: Node): string {
  const opening = element.openingElement as Node
  const name = opening.name as Node
  return name.type === 'JSXIdentifier' ? String(name.name) : ''
}

function attr(element: Node, key: string): Node | undefined {
  const opening = element.openingElement as Node
  for (const item of opening.attributes as Node[]) {
    if (item.type === 'JSXAttribute' && (item.name as Node).name === key) {
      return (item.value as Node | null) ?? undefined
    }
  }
  return undefined
}

function stringAttr(element: Node, key: string): string | undefined {
  const value = attr(element, key)
  if (value?.type === 'Literal') return String(value.value)
  return undefined
}

function elementAttr(element: Node, key: string): Node | undefined {
  const value = attr(element, key)
  if (value?.type !== 'JSXExpressionContainer') return undefined
  const expression = value.expression as Node
  return expression.type === 'JSXElement' ? expression : undefined
}

/** Lists every route in App.tsx with the page module it renders and the layout around it. */
export function parseRoutes(appSource: string): RouteEntry[] {
  const program = parseAst(appSource, { lang: 'tsx' }) as unknown as Node
  const lazyModules = new Map<string, string>()
  for (const declarator of find(program, (node) => node.type === 'VariableDeclarator')) {
    const init = declarator.init as Node | null
    if (!init || init.type !== 'CallExpression' || (init.callee as Node).name !== 'lazy') continue
    const imported = find(init, (node) => node.type === 'ImportExpression')[0]
    if (imported && isNode(imported.source)) {
      lazyModules.set(String((declarator.id as Node).name), String(imported.source.value))
    }
  }

  const guards = new Map<string, string>()
  for (const fn of find(program, (node) => node.type === 'FunctionDeclaration')) {
    const fnName = String((fn.id as Node | null)?.name ?? '')
    const rendered = find(fn, (node) => node.type === 'JSXElement')
      .map(nameOf)
      .find((name) => lazyModules.has(name))
    if (fnName && rendered) guards.set(fnName, rendered)
  }

  const entries: RouteEntry[] = []
  const visit = (node: Node, layout: RouteLayout): void => {
    if (node.type === 'JSXElement' && nameOf(node) === 'Route') {
      const path = stringAttr(node, 'path')
      const element = elementAttr(node, 'element')
      const elementName = element ? nameOf(element) : ''
      if (!path && (elementName === 'Layout' || elementName === 'FullWidthLayout')) {
        for (const child of children(node)) visit(child, elementName)
        return
      }
      if (path && element) {
        if (elementName === 'Navigate') {
          entries.push({
            path,
            component: 'Navigate',
            layout,
            redirectTo: stringAttr(element, 'to'),
          })
        } else {
          const component = guards.get(elementName) ?? elementName
          entries.push({ path, component, module: lazyModules.get(component), layout })
        }
      }
    }
    for (const child of children(node)) visit(child, layout)
  }
  visit(program, 'public')
  return entries
}
