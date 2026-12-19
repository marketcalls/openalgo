import type * as React from 'react'

import { MISSING } from '@/lib/classes'
import { cn } from '@/lib/utils'

type KeyValueTone = 'neutral' | 'auto' | 'profit' | 'loss' | 'buy' | 'sell'

type KeyValueItem = {
  label: string
  /** Empty, null, undefined and '--' all read as the missing-value dash. */
  value?: React.ReactNode
  /** auto colours a string or number by its sign: + profit, - loss, unsigned stays text. */
  tone?: KeyValueTone
  /** false sets the value in the text face, for words rather than figures. */
  mono?: boolean
  /** Needed only when two items share a label. */
  id?: string
}

type KeyValueListProps = Omit<React.ComponentProps<'dl'>, 'children'> & {
  items: KeyValueItem[]
  /** Row height in px. 28 uses 12px text, 32 and 36 use 14px. */
  density?: 28 | 32 | 36
  /** 2 splits the list into two equal columns, first half on the left. */
  columns?: 1 | 2
  /** Long values wrap at word boundaries and the row grows, instead of ending in an ellipsis. */
  wrap?: boolean
}

const TONE_CLASS: Record<Exclude<KeyValueTone, 'auto'>, string> = {
  neutral: 'text-foreground',
  profit: 'text-profit',
  loss: 'text-loss',
  buy: 'text-buy',
  sell: 'text-sell',
}

const DENSITY_CLASS = {
  28: { text: 'text-xs leading-4', fixed: 'h-7', grow: 'min-h-7 py-1.5' },
  32: { text: 'text-sm leading-5', fixed: 'h-8', grow: 'min-h-8 py-1.5' },
  36: { text: 'text-sm leading-5', fixed: 'h-9', grow: 'min-h-9 py-2' },
} as const

function isMissing(value: React.ReactNode): boolean {
  return value === undefined || value === null || value === '' || value === MISSING
}

function toneClass(item: KeyValueItem): string {
  if (isMissing(item.value)) return 'text-text-3'
  const tone = item.tone ?? 'neutral'
  if (tone !== 'auto') return TONE_CLASS[tone]
  if (typeof item.value !== 'string' && typeof item.value !== 'number') return TONE_CLASS.neutral
  const sign = String(item.value).trim().charAt(0)
  if (sign === '+') return TONE_CLASS.profit
  if (sign === '-') return TONE_CLASS.loss
  return TONE_CLASS.neutral
}

function KeyValueList({
  items,
  density = 32,
  columns = 1,
  wrap = false,
  className,
  style,
  ...props
}: KeyValueListProps) {
  const size = DENSITY_CLASS[density]
  const perColumn = columns === 2 ? Math.ceil(items.length / 2) : items.length
  // Rows run down the first column before the second, so each column's last row drops its rule.
  const endsColumn = (index: number) => index === perColumn - 1 || index === items.length - 1
  return (
    <dl
      data-slot="key-value-list"
      className={cn(
        'w-full min-w-0',
        columns === 2 ? 'grid grid-flow-col grid-cols-2 gap-x-8' : 'flex flex-col',
        size.text,
        className
      )}
      style={
        columns === 2
          ? { gridTemplateRows: `repeat(${Math.max(perColumn, 1)}, auto)`, ...style }
          : style
      }
      {...props}
    >
      {items.map((item, index) => (
        <div
          key={item.id ?? item.label}
          data-slot="key-value-row"
          className={cn(
            'flex justify-between gap-4',
            wrap ? cn('items-start', size.grow) : cn('items-center', size.fixed),
            !endsColumn(index) && 'border-grid border-b'
          )}
        >
          <dt className={cn('text-text-2 whitespace-nowrap', wrap && 'shrink-0')}>{item.label}</dt>
          <dd
            className={cn(
              'min-w-0 text-right',
              item.mono === false ? 'font-sans' : 'font-mono',
              wrap ? 'break-words whitespace-normal' : 'truncate',
              toneClass(item)
            )}
          >
            {isMissing(item.value) ? MISSING : item.value}
          </dd>
        </div>
      ))}
    </dl>
  )
}

export { KeyValueList }
export type { KeyValueItem, KeyValueListProps, KeyValueTone }
