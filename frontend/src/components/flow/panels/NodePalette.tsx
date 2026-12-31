// components/flow/panels/NodePalette.tsx
// Left sidebar with draggable node items organized by category

import {
  Activity,
  BarChart3,
  Bell,
  Briefcase,
  Calculator,
  Calendar,
  CalendarClock,
  CalendarRange,
  CalendarX,
  ClipboardList,
  Clock,
  FileSearch,
  FileText,
  Globe,
  Grid3X3,
  Group,
  Hash,
  History,
  Hourglass,
  Layers,
  Layers3,
  MessageCircle,
  MessagesSquare,
  Package,
  PackageCheck,
  Pencil,
  Radio,
  RadioTower,
  Receipt,
  Send,
  Shield,
  ShoppingCart,
  Sigma,
  SlidersHorizontal,
  Split,
  Square,
  Tag,
  Target,
  Timer,
  TrendingUp,
  Variable,
  Wallet,
  Webhook,
  WifiOff,
  XCircle,
  Zap,
} from 'lucide-react'
import { ScrollArea } from '@/components/ui/scroll-area'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { cn } from '@/lib/utils'

interface NodeItemProps {
  type: string
  label: string
  description: string
  icon: React.ReactNode
  onDragStart: (event: React.DragEvent, nodeType: string) => void
  onAdd: (nodeType: string) => void
}

function NodeItem({ type, label, description, icon, onDragStart, onAdd }: NodeItemProps) {
  // Dragging was the only way to place a node: this was a plain div with no
  // role, no tab stop and no activation handler of any kind - not even a click.
  // A keyboard user could not add the first node to a graph at all, because the
  // one alternative (the + button on an edge) only inserts between two nodes
  // that are already connected.
  return (
    <button
      type="button"
      draggable
      aria-label={`Add ${label} node`}
      onDragStart={(e) => onDragStart(e, type)}
      onClick={() => onAdd(type)}
      className={cn(
        'group flex min-h-11 w-full cursor-grab items-center gap-3 rounded-md px-3 py-1.5 text-left',
        'hover:bg-raised transition-colors duration-120 ease-out motion-reduce:transition-none',
        'focus-visible:outline-ring focus-visible:outline-2 focus-visible:-outline-offset-2',
        'active:cursor-grabbing'
      )}
    >
      {/* A neutral glyph: the palette names a node's kind by its glyph and words, not a hue. */}
      <span className="text-text-2 flex size-6 shrink-0 items-center justify-center">{icon}</span>
      <span className="min-w-0 flex-1">
        <span className="text-foreground block truncate text-sm leading-5 font-medium">
          {label}
        </span>
        <span className="text-text-2 block truncate text-xs leading-4">{description}</span>
      </span>
    </button>
  )
}

interface NodePaletteProps {
  onDragStart: (event: React.DragEvent, nodeType: string) => void
  onAdd: (nodeType: string) => void
}

export function NodePalette({ onDragStart, onAdd }: NodePaletteProps) {
  const triggers = [
    {
      type: 'start',
      label: 'Schedule',
      description: 'Start on schedule',
      icon: <Clock className="size-4" />,
    },
    {
      type: 'priceAlert',
      label: 'Price Alert',
      description: 'Trigger on price',
      icon: <Bell className="size-4" />,
    },
    {
      type: 'webhookTrigger',
      label: 'Webhook',
      description: 'External trigger',
      icon: <Webhook className="size-4" />,
    },
    {
      type: 'orderUpdateTrigger',
      label: 'Order Update',
      description: 'Trigger on fill/reject',
      icon: <PackageCheck className="size-4" />,
    },
  ]

  const actions = [
    {
      type: 'placeOrder',
      label: 'Place Order',
      description: 'Basic order',
      icon: <ShoppingCart className="size-4" />,
    },
    {
      type: 'smartOrder',
      label: 'Smart Order',
      description: 'Position-aware',
      icon: <Zap className="size-4" />,
    },
    {
      type: 'optionsOrder',
      label: 'Options Order',
      description: 'ATM/ITM/OTM',
      icon: <TrendingUp className="size-4" />,
    },
    {
      type: 'optionsMultiOrder',
      label: 'Multi-Leg',
      description: 'Options strategies',
      icon: <Layers className="size-4" />,
    },
    {
      type: 'basketOrder',
      label: 'Basket Order',
      description: 'Multiple orders',
      icon: <Package className="size-4" />,
    },
    {
      type: 'splitOrder',
      label: 'Split Order',
      description: 'Large order split',
      icon: <Split className="size-4" />,
    },
    {
      type: 'modifyOrder',
      label: 'Modify Order',
      description: 'Edit order',
      icon: <Pencil className="size-4" />,
    },
    {
      type: 'cancelOrder',
      label: 'Cancel Order',
      description: 'Cancel by ID',
      icon: <XCircle className="size-4" />,
    },
    {
      type: 'cancelAllOrders',
      label: 'Cancel All',
      description: 'Cancel orders',
      icon: <XCircle className="size-4" />,
    },
    {
      type: 'closePositions',
      label: 'Close Positions',
      description: 'Square off all',
      icon: <Square className="size-4" />,
    },
  ]

  const conditions = [
    {
      type: 'timeCondition',
      label: 'Time Condition',
      description: 'Entry/Exit time',
      icon: <Clock className="size-4" />,
    },
    {
      type: 'positionCheck',
      label: 'Position Check',
      description: 'Check position',
      icon: <Briefcase className="size-4" />,
    },
    {
      type: 'fundCheck',
      label: 'Fund Check',
      description: 'Check funds',
      icon: <Wallet className="size-4" />,
    },
    {
      type: 'priceCondition',
      label: 'Price Check',
      description: 'Check price',
      icon: <TrendingUp className="size-4" />,
    },
    {
      type: 'timeWindow',
      label: 'Time Window',
      description: 'Market hours',
      icon: <Clock className="size-4" />,
    },
    {
      type: 'andGate',
      label: 'AND Gate',
      description: 'All must be true',
      icon: <span className="font-mono text-xs font-medium">AND</span>,
    },
    {
      type: 'orGate',
      label: 'OR Gate',
      description: 'Any can be true',
      icon: <span className="font-mono text-xs font-medium">OR</span>,
    },
    {
      type: 'notGate',
      label: 'NOT Gate',
      description: 'Invert condition',
      icon: <span className="font-mono text-xs font-medium">NOT</span>,
    },
    {
      type: 'varCondition',
      label: 'Var Condition',
      description: 'Compare any two values',
      icon: <SlidersHorizontal className="size-4" />,
    },
  ]

  const data = [
    {
      type: 'getQuote',
      label: 'Get Quote',
      description: 'Real-time quote',
      icon: <BarChart3 className="size-4" />,
    },
    {
      type: 'getDepth',
      label: 'Get Depth',
      description: 'Bid/ask depth',
      icon: <Layers3 className="size-4" />,
    },
    {
      type: 'getOrderStatus',
      label: 'Order Status',
      description: 'Check order',
      icon: <FileSearch className="size-4" />,
    },
    {
      type: 'history',
      label: 'History',
      description: 'OHLCV data',
      icon: <TrendingUp className="size-4" />,
    },
    {
      type: 'indicator',
      label: 'Indicator',
      description: 'Any technical indicator',
      icon: <Activity className="size-4" />,
    },
    {
      type: 'strategyPnl',
      label: 'Strategy P&L',
      description: 'Per-strategy realized/unrealized',
      icon: <Wallet className="size-4" />,
    },
    {
      type: 'priorPeriodOhlc',
      label: 'Prior Period OHLC',
      description: 'Prev hour/day/week/month',
      icon: <CalendarClock className="size-4" />,
    },
    {
      type: 'barOffset',
      label: 'Bar Offset',
      description: 'OHLCV N bars back',
      icon: <History className="size-4" />,
    },
    {
      type: 'openPosition',
      label: 'Open Position',
      description: 'Get position',
      icon: <Briefcase className="size-4" />,
    },
    {
      type: 'expiry',
      label: 'Expiry Dates',
      description: 'F&O expiry',
      icon: <Calendar className="size-4" />,
    },
    {
      type: 'intervals',
      label: 'Intervals',
      description: 'Broker timeframes',
      icon: <Clock className="size-4" />,
    },
    {
      type: 'calendar',
      label: 'Calendar',
      description: 'New day / week / month',
      icon: <CalendarRange className="size-4" />,
    },
    {
      type: 'multiQuotes',
      label: 'Multi Quotes',
      description: 'Multiple symbols',
      icon: <BarChart3 className="size-4" />,
    },
    {
      type: 'symbol',
      label: 'Symbol Info',
      description: 'Get symbol details',
      icon: <Tag className="size-4" />,
    },
    {
      type: 'optionSymbol',
      label: 'Option Symbol',
      description: 'Resolve options',
      icon: <Target className="size-4" />,
    },
    {
      type: 'orderBook',
      label: 'Order Book',
      description: 'All orders',
      icon: <ClipboardList className="size-4" />,
    },
    {
      type: 'tradeBook',
      label: 'Trade Book',
      description: 'Executed trades',
      icon: <Receipt className="size-4" />,
    },
    {
      type: 'positionBook',
      label: 'Position Book',
      description: 'All positions',
      icon: <Briefcase className="size-4" />,
    },
    {
      type: 'syntheticFuture',
      label: 'Synthetic Future',
      description: 'Calc future price',
      icon: <Calculator className="size-4" />,
    },
    {
      type: 'optionChain',
      label: 'Option Chain',
      description: 'Full chain data',
      icon: <Grid3X3 className="size-4" />,
    },
    {
      type: 'holdings',
      label: 'Holdings',
      description: 'Portfolio holdings',
      icon: <Briefcase className="size-4" />,
    },
    {
      type: 'funds',
      label: 'Funds',
      description: 'Account balance',
      icon: <Wallet className="size-4" />,
    },
    {
      type: 'margin',
      label: 'Margin Calc',
      description: 'Margin required',
      icon: <Shield className="size-4" />,
    },
  ]

  const streaming = [
    {
      type: 'subscribeLtp',
      label: 'Subscribe LTP',
      description: 'Live price stream',
      icon: <Radio className="size-4" />,
    },
    {
      type: 'subscribeQuote',
      label: 'Subscribe Quote',
      description: 'Live OHLC stream',
      icon: <RadioTower className="size-4" />,
    },
    {
      type: 'subscribeDepth',
      label: 'Subscribe Depth',
      description: 'Live order book',
      icon: <Layers3 className="size-4" />,
    },
    {
      type: 'unsubscribe',
      label: 'Unsubscribe',
      description: 'Stop streaming',
      icon: <WifiOff className="size-4" />,
    },
  ]

  const utilities = [
    {
      type: 'variable',
      label: 'Variable',
      description: 'Store values',
      icon: <Variable className="size-4" />,
    },
    {
      type: 'mathExpression',
      label: 'Math',
      description: 'Calculate expression',
      icon: <Sigma className="size-4" />,
    },
    {
      type: 'log',
      label: 'Log',
      description: 'Debug message',
      icon: <FileText className="size-4" />,
    },
    {
      type: 'telegramAlert',
      label: 'Telegram',
      description: 'Send alert',
      icon: <Send className="size-4" />,
    },
    {
      type: 'whatsappAlert',
      label: 'WhatsApp',
      description: 'Send alert',
      icon: <MessageCircle className="size-4" />,
    },
    {
      type: 'slackAlert',
      label: 'Slack',
      description: 'Send alert',
      icon: <Hash className="size-4" />,
    },
    {
      type: 'discordAlert',
      label: 'Discord',
      description: 'Send alert',
      icon: <MessagesSquare className="size-4" />,
    },
    {
      type: 'delay',
      label: 'Delay',
      description: 'Wait duration',
      icon: <Timer className="size-4" />,
    },
    {
      type: 'waitUntil',
      label: 'Wait Until',
      description: 'Wait until time',
      icon: <Hourglass className="size-4" />,
    },
    {
      type: 'group',
      label: 'Group',
      description: 'Group nodes',
      icon: <Group className="size-4" />,
    },
    {
      type: 'httpRequest',
      label: 'HTTP Request',
      description: 'API call',
      icon: <Globe className="size-4" />,
    },
    {
      type: 'holidays',
      label: 'Holidays',
      description: 'Market holidays',
      icon: <CalendarX className="size-4" />,
    },
    {
      type: 'timings',
      label: 'Timings',
      description: 'Market hours',
      icon: <Clock className="size-4" />,
    },
  ]

  return (
    <div
      className={cn(
        'border-line bg-surface flex h-full flex-col border-r',
        '[--tw-border-style:var(--rule-style)]'
      )}
    >
      <div className="shrink-0 px-3 pt-3 pb-2">
        <h2 className="text-foreground text-sm leading-5 font-semibold">Nodes</h2>
        <p className="text-text-3 text-xs leading-4">Drag nodes to the canvas</p>
      </div>
      <Tabs defaultValue="triggers" className="flex min-h-0 flex-1 flex-col gap-0">
        {/* Six labels at 12 do not fit one row of 240, so the tabs sit on two rows of three. */}
        <TabsList className="grid h-auto w-full shrink-0 grid-cols-3 px-1">
          <TabsTrigger value="triggers" className="h-7 px-1 text-xs">
            Trigger
          </TabsTrigger>
          <TabsTrigger value="actions" className="h-7 px-1 text-xs">
            Action
          </TabsTrigger>
          <TabsTrigger value="data" className="h-7 px-1 text-xs">
            Data
          </TabsTrigger>
          <TabsTrigger value="stream" className="h-7 px-1 text-xs">
            Stream
          </TabsTrigger>
          <TabsTrigger value="conditions" className="h-7 px-1 text-xs">
            Logic
          </TabsTrigger>
          <TabsTrigger value="utilities" className="h-7 px-1 text-xs">
            Util
          </TabsTrigger>
        </TabsList>
        <div className="flex-1 min-h-0 relative">
          <TabsContent value="triggers" className="m-0 absolute inset-0">
            <ScrollArea className="h-full">
              <div className="space-y-0.5 p-1">
                {triggers.map((node) => (
                  <NodeItem key={node.type} {...node} onDragStart={onDragStart} onAdd={onAdd} />
                ))}
              </div>
            </ScrollArea>
          </TabsContent>
          <TabsContent value="actions" className="m-0 absolute inset-0">
            <ScrollArea className="h-full">
              <div className="space-y-0.5 p-1">
                {actions.map((node) => (
                  <NodeItem key={node.type} {...node} onDragStart={onDragStart} onAdd={onAdd} />
                ))}
              </div>
            </ScrollArea>
          </TabsContent>
          <TabsContent value="data" className="m-0 absolute inset-0">
            <ScrollArea className="h-full">
              <div className="space-y-0.5 p-1">
                {data.map((node) => (
                  <NodeItem key={node.type} {...node} onDragStart={onDragStart} onAdd={onAdd} />
                ))}
              </div>
            </ScrollArea>
          </TabsContent>
          <TabsContent value="stream" className="m-0 absolute inset-0">
            <ScrollArea className="h-full">
              <div className="space-y-0.5 p-1">
                {streaming.map((node) => (
                  <NodeItem key={node.type} {...node} onDragStart={onDragStart} onAdd={onAdd} />
                ))}
              </div>
            </ScrollArea>
          </TabsContent>
          <TabsContent value="conditions" className="m-0 absolute inset-0">
            <ScrollArea className="h-full">
              <div className="space-y-0.5 p-1">
                {conditions.map((node) => (
                  <NodeItem key={node.type} {...node} onDragStart={onDragStart} onAdd={onAdd} />
                ))}
              </div>
            </ScrollArea>
          </TabsContent>
          <TabsContent value="utilities" className="m-0 absolute inset-0">
            <ScrollArea className="h-full">
              <div className="space-y-0.5 p-1">
                {utilities.map((node) => (
                  <NodeItem key={node.type} {...node} onDragStart={onDragStart} onAdd={onAdd} />
                ))}
              </div>
            </ScrollArea>
          </TabsContent>
        </div>
      </Tabs>
    </div>
  )
}
