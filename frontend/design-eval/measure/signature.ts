import type { Box, ElementSnap } from './snapshot.ts'
import type { Rule } from './standard.ts'
import type { RenderInput } from './violation.ts'

type Property = 'font' | 'height' | 'padding' | 'radius' | 'colour' | 'fill' | 'border' | 'shadow'

const ALL: Property[] = [
  'font',
  'height',
  'padding',
  'radius',
  'colour',
  'fill',
  'border',
  'shadow',
]

/**
 * The computed properties that make up each shared component's look. A badge
 * carries no variant attribute, so its colours are left out rather than read
 * as drift; a table cell's colour follows its content.
 */
const SIGNED: Record<string, Property[]> = {
  button: ALL,
  input: ALL,
  textarea: ['font', 'padding', 'radius', 'colour', 'fill', 'border', 'shadow'],
  'select-trigger': ALL,
  checkbox: ['height', 'radius', 'border', 'shadow'],
  switch: ['height', 'radius', 'shadow'],
  badge: ['font', 'height', 'padding', 'radius'],
  'tabs-list': ['height', 'padding', 'radius', 'fill'],
  'tabs-trigger': ALL,
  card: ['padding', 'radius', 'fill', 'border', 'shadow'],
  'card-title': ['font', 'colour'],
  'card-description': ['font', 'colour'],
  'table-head': ['font', 'padding', 'colour'],
  'table-cell': ['font', 'padding'],
  'dialog-content': ['padding', 'radius', 'fill', 'shadow'],
  'sheet-content': ['fill', 'shadow'],
  'popover-content': ['padding', 'radius', 'fill', 'shadow'],
  'dropdown-menu-content': ['padding', 'radius', 'fill', 'shadow'],
  'dropdown-menu-item': ['font', 'height', 'padding', 'radius'],
  'select-item': ['font', 'height', 'padding', 'radius'],
}

export interface SignatureSample {
  key: string
  values: Record<string, string>
  sel: string
  owners?: string[]
  box: Box
}

function read(el: ElementSnap, property: Property): string {
  const s = el.s
  switch (property) {
    case 'font':
      return `${s.fontSize}/${s.fontWeight}`
    case 'height':
      return `${Math.round(el.box.h)}`
    case 'padding':
      return s.padding.map((value) => Math.round(value)).join(' ')
    case 'radius':
      return s.radius.map((value) => Math.min(Math.round(value), 9999)).join(' ')
    case 'colour':
      return s.color
    case 'fill':
      return s.bg
    case 'border':
      return s.borderWidth
        .map((width, side) => (width > 0 ? `${width} ${s.borderColor[side]}` : '0'))
        .join(', ')
    case 'shadow':
      return s.shadow
  }
}

/** The look of every shared component in one render, keyed by component, variant, size and state. */
export function signatureSamples({ snapshot, tree }: RenderInput): SignatureSample[] {
  const samples: SignatureSample[] = []
  for (const el of snapshot.elements) {
    const properties = el.slot ? SIGNED[el.slot] : undefined
    if (!properties || el.disabled) continue
    const icon = tree.children(el).some((child) => child.tag === 'svg') ? 'icon' : ''
    const key = [el.slot, el.variant ?? '', el.size ?? '', el.dataState ?? '', icon].join('|')
    const values: Record<string, string> = {}
    for (const property of properties) values[property] = read(el, property)
    samples.push({ key, values, sel: el.sel, owners: el.owners, box: el.box })
  }
  return samples
}

export interface RenderSamples {
  route: string
  theme: string
  state: string
  width: number
  samples: SignatureSample[]
}

export interface Drift {
  rule: Rule
  route: string
  theme: string
  state: string
  width: number
  sel: string
  owners?: string[]
  box: Box
  detail: string
}

/**
 * [component.signature] Within one theme and width, each component key's
 * most common look is its signature; every instance that differs is drift.
 */
export function signatureDrift(renders: RenderSamples[]): Drift[] {
  const groups = new Map<
    string,
    { render: RenderSamples; sample: SignatureSample; signature: string }[]
  >()
  for (const render of renders) {
    for (const sample of render.samples) {
      const group = `${render.theme}|${render.width}|${sample.key}`
      const signature = JSON.stringify(sample.values)
      const members = groups.get(group) ?? []
      members.push({ render, sample, signature })
      groups.set(group, members)
    }
  }
  const drift: Drift[] = []
  for (const members of groups.values()) {
    const counts = new Map<string, number>()
    for (const member of members)
      counts.set(member.signature, (counts.get(member.signature) ?? 0) + 1)
    if (counts.size <= 1) continue
    const [modal] = [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))[0]
    const reference = JSON.parse(modal) as Record<string, string>
    for (const { render, sample, signature } of members) {
      if (signature === modal) continue
      const differs = Object.keys(sample.values)
        .filter((property) => sample.values[property] !== reference[property])
        .map(
          (property) => `${property} ${sample.values[property]} (usually ${reference[property]})`
        )
      drift.push({
        rule: 'component.signature',
        route: render.route,
        theme: render.theme,
        state: render.state,
        width: render.width,
        sel: sample.sel,
        owners: sample.owners,
        box: sample.box,
        detail: `${sample.key.split('|').filter(Boolean).join(' ')}: ${differs.join('; ')}`,
      })
    }
  }
  return drift
}
