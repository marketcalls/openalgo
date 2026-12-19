/**
 * Base Node Component
 * Provides shared styling and structure for all workflow nodes
 */

import { Handle, Position } from '@xyflow/react'
import { memo, type ReactNode } from 'react'
import { cn } from '@/lib/utils'

export type NodeCategory = 'trigger' | 'action' | 'condition' | 'data' | 'utility'

interface BaseNodeProps {
  /** Node category for styling */
  category: NodeCategory
  /** Whether the node is selected */
  selected?: boolean
  /** Icon component */
  icon: ReactNode
  /** Node title */
  title: string
  /** Subtitle (e.g., exchange name) */
  subtitle?: string
  /** Whether to show input handle */
  hasInput?: boolean
  /** Whether to show output handle */
  hasOutput?: boolean
  /** Whether to show true/false outputs (for conditions) */
  hasConditionalOutputs?: boolean
  /** Node body content */
  children?: ReactNode
  /** Additional class names */
  className?: string
  /** Minimum width */
  minWidth?: number
}

export const BaseNode = memo(function BaseNode({
  category,
  selected,
  icon,
  title,
  subtitle,
  hasInput = false,
  hasOutput = true,
  hasConditionalOutputs = false,
  children,
  className,
  minWidth = 120,
}: BaseNodeProps) {
  return (
    <div
      // The frame, width floor and selected outline come from flowCanvas.css; the category no
      // longer takes a colour, because every hue in v3 means a side, an outcome or a mode.
      data-category={category}
      className={cn('workflow-node', selected && 'selected', className)}
      style={{ minWidth }}
    >
      {/* Input Handle */}
      {hasInput && (
        <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      )}

      {/* Node Content */}
      <div className="p-3">
        {/* Header */}
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">{icon}</div>
          <div className="min-w-0 flex-1">
            <div className="truncate text-sm leading-5 font-medium">{title}</div>
            {subtitle && <div className="text-text-3 truncate text-xs">{subtitle}</div>}
          </div>
        </div>

        {/* Body */}
        {children && <div className="space-y-1">{children}</div>}
      </div>

      {/* Output Handle(s) */}
      {hasConditionalOutputs ? (
        <>
          {/* True output (left): a filled disc */}
          <Handle
            type="source"
            position={Position.Bottom}
            id="true"
            className="!bottom-0 !left-1/4 !translate-y-1/2"
          />
          {/* False output (right): a hollow ring */}
          <Handle
            type="source"
            position={Position.Bottom}
            id="false"
            className="!bottom-0 !left-3/4 !translate-y-1/2 !bg-surface !border-edge"
          />
        </>
      ) : hasOutput ? (
        <Handle type="source" position={Position.Bottom} className="!bottom-0 !translate-y-1/2" />
      ) : null}
    </div>
  )
})

/**
 * Node Data Row - Displays a label/value pair
 */
interface NodeDataRowProps {
  label: string
  value: string | number | undefined
  mono?: boolean
}

export function NodeDataRow({ label, value, mono = true }: NodeDataRowProps) {
  return (
    <div className="flex items-center justify-between gap-3">
      <span className="text-text-2 text-xs">{label}</span>
      <span className={cn('text-xs font-medium', mono && 'font-mono')}>{value ?? '--'}</span>
    </div>
  )
}

/**
 * Node Badge - Displays BUY/SELL or other status badges
 */
interface NodeBadgeProps {
  variant: 'buy' | 'sell' | 'default'
  children: ReactNode
}

export function NodeBadge({ variant, children }: NodeBadgeProps) {
  return (
    <span
      className={cn(
        'rounded-sm px-1.5 py-px font-mono text-xs font-medium',
        variant === 'buy' && 'bg-buy-soft text-buy',
        variant === 'sell' && 'bg-sell-soft text-sell',
        variant === 'default' && 'bg-pressed text-text-2'
      )}
    >
      {children}
    </span>
  )
}

/**
 * Node Info Row - Simple inline info display
 */
interface NodeInfoRowProps {
  items: Array<{ label?: string; value: string | number | undefined }>
}

export function NodeInfoRow({ items }: NodeInfoRowProps) {
  return (
    <div className="text-text-2 flex items-center justify-between text-xs">
      {items.map((item, i) => (
        <span key={i}>
          {item.label && `${item.label}: `}
          {item.value ?? '--'}
        </span>
      ))}
    </div>
  )
}
