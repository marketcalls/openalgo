// components/flow/edges/InsertableEdge.tsx
// Custom edge with a "+" button to insert nodes between connected nodes

import { EdgeLabelRenderer, type EdgeProps, getSmoothStepPath, useReactFlow } from '@xyflow/react'
import { Plus } from 'lucide-react'
import { useCallback, useState } from 'react'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { DEFAULT_NODE_DATA } from '@/lib/flow/constants'
import { cn } from '@/lib/utils'

// Node categories for the dropdown menu
const NODE_MENU = {
  Actions: [
    { type: 'placeOrder', label: 'Place Order' },
    { type: 'smartOrder', label: 'Smart Order' },
    { type: 'optionsOrder', label: 'Options Order' },
    { type: 'optionsMultiOrder', label: 'Multi-Leg Options' },
    { type: 'closePositions', label: 'Close Positions' },
    { type: 'cancelAllOrders', label: 'Cancel All' },
  ],
  Logic: [
    { type: 'timeCondition', label: 'Time Condition' },
    { type: 'positionCheck', label: 'Position Check' },
    { type: 'fundCheck', label: 'Fund Check' },
    { type: 'priceCondition', label: 'Price Check' },
    { type: 'timeWindow', label: 'Time Window' },
  ],
  Data: [
    { type: 'getQuote', label: 'Get Quote' },
    { type: 'getDepth', label: 'Get Depth' },
    { type: 'openPosition', label: 'Open Position' },
  ],
  Utility: [
    { type: 'waitUntil', label: 'Wait Until' },
    { type: 'delay', label: 'Delay' },
    { type: 'telegramAlert', label: 'Telegram Alert' },
    { type: 'log', label: 'Log' },
    { type: 'variable', label: 'Variable' },
  ],
}

let nodeIdCounter = 1000

export function InsertableEdge({
  id,
  source,
  target,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  sourceHandleId,
  targetHandleId,
  markerEnd,
  selected,
  animated,
}: EdgeProps) {
  const [isHovered, setIsHovered] = useState(false)
  const [menuOpen, setMenuOpen] = useState(false)
  const { setNodes, setEdges, getNodes, getEdges } = useReactFlow()

  const [edgePath, labelX, labelY] = getSmoothStepPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
  })

  const insertNode = useCallback(
    (nodeType: string) => {
      const nodes = getNodes()
      const edges = getEdges()

      // Generate unique node ID
      const newNodeId = `node_${Date.now()}_${nodeIdCounter++}`

      // Calculate position (midpoint between source and target)
      const sourceNode = nodes.find((n) => n.id === source)
      const targetNode = nodes.find((n) => n.id === target)

      if (!sourceNode || !targetNode) return

      const newX = (sourceNode.position.x + targetNode.position.x) / 2
      const newY = (sourceNode.position.y + targetNode.position.y) / 2 + 50

      // Get default data for the node type
      const defaultData = DEFAULT_NODE_DATA[nodeType as keyof typeof DEFAULT_NODE_DATA] || {}

      // Create new node
      const newNode = {
        id: newNodeId,
        type: nodeType,
        position: { x: newX, y: newY },
        data: { ...defaultData },
      }

      // Remove the original edge
      const filteredEdges = edges.filter((e) => e.id !== id)

      // Create two new edges: source -> newNode and newNode -> target
      const newEdge1 = {
        id: `edge-${Date.now()}-1`,
        source,
        target: newNodeId,
        sourceHandle: sourceHandleId || undefined,
        type: 'insertable',
        animated: true,
      }

      const newEdge2 = {
        id: `edge-${Date.now()}-2`,
        source: newNodeId,
        target,
        targetHandle: targetHandleId || undefined,
        type: 'insertable',
        animated: true,
      }

      // Update nodes and edges
      setNodes([...nodes, newNode])
      setEdges([...filteredEdges, newEdge1, newEdge2])
      setMenuOpen(false)
    },
    [source, target, sourceHandleId, targetHandleId, id, getNodes, getEdges, setNodes, setEdges]
  )

  return (
    <>
      {/* Render path directly instead of BaseEdge for better control */}
      {/* Colours sit in the inline style: index.css paints .react-flow__edge-path, which outranks
          presentation attributes. A quiet line at rest, the accent when hovered or selected. */}
      <path
        d={edgePath}
        fill="none"
        strokeDasharray={animated ? '5 5' : undefined}
        style={{
          stroke: isHovered || selected ? 'var(--brand)' : 'var(--text-3)',
          strokeWidth: isHovered || selected ? 3 : 2,
          animation: animated ? 'dashdraw 0.5s linear infinite' : undefined,
        }}
        className="react-flow__edge-path"
        markerEnd={markerEnd}
      />
      <EdgeLabelRenderer>
        <div
          className="nodrag nopan pointer-events-auto absolute"
          style={{
            transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)`,
          }}
          onMouseEnter={() => setIsHovered(true)}
          onMouseLeave={() => !menuOpen && setIsHovered(false)}
        >
          <DropdownMenu open={menuOpen} onOpenChange={setMenuOpen}>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                className={cn(
                  // A 24 disc; a coarse pointer gets a 44 hit area around it.
                  'relative flex size-6 items-center justify-center rounded-full border border-brand bg-surface text-brand',
                  'transition-[opacity,scale,background-color,color] duration-120 ease-out motion-reduce:transition-none',
                  'hover:bg-brand hover:text-on-brand data-[state=open]:bg-brand data-[state=open]:text-on-brand',
                  'focus-visible:outline-ring focus-visible:outline-2 focus-visible:outline-offset-2',
                  'pointer-coarse:after:absolute pointer-coarse:after:-inset-2.5 pointer-coarse:after:content-[""]',
                  isHovered || menuOpen ? 'opacity-100 scale-100' : 'opacity-0 scale-75',
                  // Tab reaches the button even while it is hidden, so focus shows it.
                  'focus-visible:scale-100 focus-visible:opacity-100',
                  selected && 'opacity-100 scale-100'
                )}
              >
                <Plus className="size-3.5" />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="center" className="w-48">
              {Object.entries(NODE_MENU).map(([category, nodes]) => (
                <DropdownMenuSub key={category}>
                  <DropdownMenuSubTrigger>
                    <span>{category}</span>
                  </DropdownMenuSubTrigger>
                  <DropdownMenuSubContent>
                    {nodes.map((node) => (
                      <DropdownMenuItem key={node.type} onClick={() => insertNode(node.type)}>
                        {node.label}
                      </DropdownMenuItem>
                    ))}
                  </DropdownMenuSubContent>
                </DropdownMenuSub>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </EdgeLabelRenderer>
    </>
  )
}
