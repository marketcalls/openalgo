import { Plus, RefreshCw, Search, Trash2, Upload } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { useParams } from 'react-router'
import { chartinkApi } from '@/api/chartink'
import { PageBand, PageRoot, PanelHeader, RULE, TABLET, TOUCH } from '@/components/platforms/parts'
import { CONTROL, TRIGGER } from '@/components/platforms/WebhookBuilder'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from '@/components/ui/command'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import { cn } from '@/lib/utils'
import type { ChartinkStrategy, ChartinkSymbolMapping, SymbolSearchResult } from '@/types/chartink'
import { CHARTINK_EXCHANGES, CHARTINK_PRODUCTS } from '@/types/chartink'
import { showToast } from '@/utils/toast'

/** Below 768 a mapping row stacks: the symbol, then its tags, quantity and date, the delete at the right. */
const PHONE_ROW =
  'max-md:grid max-md:grid-cols-[auto_auto_auto_minmax(0,1fr)_auto] max-md:items-center max-md:gap-x-2 max-md:gap-y-1 max-md:px-3 max-md:py-2'

export default function ConfigureChartinkSymbols() {
  const { strategyId } = useParams<{ strategyId: string }>()
  const [strategy, setStrategy] = useState<ChartinkStrategy | null>(null)
  const [mappings, setMappings] = useState<ChartinkSymbolMapping[]>([])
  const [loading, setLoading] = useState(true)
  const [submitting, setSubmitting] = useState(false)

  // Single symbol form
  const [symbolSearch, setSymbolSearch] = useState('')
  const [searchResults, setSearchResults] = useState<SymbolSearchResult[]>([])
  const [searchLoading, setSearchLoading] = useState(false)
  const [searchOpen, setSearchOpen] = useState(false)
  const [selectedSymbol, setSelectedSymbol] = useState<SymbolSearchResult | null>(null)
  const [chartinkSymbol, setChartinkSymbol] = useState('')
  const [exchange, setExchange] = useState<'NSE' | 'BSE' | ''>('')
  const [quantity, setQuantity] = useState('1')
  const [productType, setProductType] = useState<'MIS' | 'CNC' | ''>('')

  // Bulk symbols form
  const [csvData, setCsvData] = useState('')

  // Delete confirmation
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false)
  const [mappingToDelete, setMappingToDelete] = useState<number | null>(null)

  const fetchStrategy = async () => {
    if (!strategyId) return
    try {
      setLoading(true)
      const data = await chartinkApi.getStrategy(Number(strategyId))
      setStrategy(data.strategy)
      setMappings(data.mappings || [])
    } catch (_error) {
      showToast.error('Failed to load strategy', 'chartink')
    } finally {
      setLoading(false)
    }
  }

  // biome-ignore lint/correctness/useExhaustiveDependencies: one-time fetch of the strategy on mount; fetchStrategy is recreated each render and adding it would re-run the fetch on every render
  useEffect(() => {
    fetchStrategy()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Debounced symbol search
  const searchSymbols = useCallback(
    async (query: string) => {
      if (query.length < 2) {
        setSearchResults([])
        return
      }
      try {
        setSearchLoading(true)
        const exchangeFilter = exchange || undefined
        const results = await chartinkApi.searchSymbols(
          query,
          exchangeFilter as 'NSE' | 'BSE' | undefined
        )
        setSearchResults(results)
      } catch (_error) {
      } finally {
        setSearchLoading(false)
      }
    },
    [exchange]
  )

  useEffect(() => {
    const timer = setTimeout(() => {
      searchSymbols(symbolSearch)
    }, 300)
    return () => clearTimeout(timer)
    // react-doctor-disable-next-line react-doctor/prefer-use-effect-event -- searchSymbols changes only with the exchange, and a new exchange (including one set by picking a result) is meant to search again
  }, [symbolSearch, searchSymbols])

  const handleSymbolSelect = (result: SymbolSearchResult) => {
    setSelectedSymbol(result)
    setSymbolSearch(result.symbol)
    setChartinkSymbol(result.symbol) // Use same symbol as Chartink symbol
    if (result.exchange === 'NSE' || result.exchange === 'BSE') {
      setExchange(result.exchange)
    }
    setSearchOpen(false)
    // Set default product type
    setProductType('MIS')
  }

  const handleSingleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()

    if (!chartinkSymbol) {
      showToast.error('Please enter the Chartink symbol', 'chartink')
      return
    }
    if (!exchange) {
      showToast.error('Please select an exchange (NSE or BSE only)', 'chartink')
      return
    }
    if (!quantity || Number(quantity) < 1) {
      showToast.error('Quantity must be at least 1', 'chartink')
      return
    }
    if (!productType) {
      showToast.error('Please select a product type (MIS or CNC)', 'chartink')
      return
    }

    try {
      setSubmitting(true)
      const response = await chartinkApi.addSymbolMapping(Number(strategyId), {
        symbol: chartinkSymbol, // Backend expects 'symbol', not 'chartink_symbol'
        exchange: exchange as 'NSE' | 'BSE',
        quantity: Number(quantity),
        product_type: productType as 'MIS' | 'CNC',
      })

      if (response.status === 'success') {
        showToast.success('Symbol added successfully', 'chartink')
        // Reset form
        setSelectedSymbol(null)
        setSymbolSearch('')
        setChartinkSymbol('')
        setExchange('')
        setQuantity('1')
        setProductType('')
        // Refresh mappings
        fetchStrategy()
      } else {
        showToast.error(response.message || 'Failed to add symbol', 'chartink')
      }
    } catch (_error) {
      showToast.error('Failed to add symbol', 'chartink')
    } finally {
      setSubmitting(false)
    }
  }

  const handleBulkSubmit = async (e: React.FormEvent) => {
    e.preventDefault()

    if (!csvData.trim()) {
      showToast.error('Please enter CSV data', 'chartink')
      return
    }

    try {
      setSubmitting(true)
      const response = await chartinkApi.addBulkSymbols(Number(strategyId), csvData)

      if (response.status === 'success') {
        const { added = 0, failed = 0 } = response.data || {}
        showToast.success(
          `Added ${added} symbols${failed > 0 ? `, ${failed} failed` : ''}`,
          'chartink'
        )
        setCsvData('')
        fetchStrategy()
      } else {
        showToast.error(response.message || 'Failed to add symbols', 'chartink')
      }
    } catch (_error) {
      showToast.error('Failed to add symbols', 'chartink')
    } finally {
      setSubmitting(false)
    }
  }

  const handleDeleteMapping = async () => {
    if (mappingToDelete === null || !strategyId) return

    try {
      const response = await chartinkApi.deleteSymbolMapping(Number(strategyId), mappingToDelete)
      if (response.status === 'success') {
        setMappings(mappings.filter((m) => m.id !== mappingToDelete))
        showToast.success('Symbol removed', 'chartink')
      } else {
        showToast.error(response.message || 'Failed to remove symbol', 'chartink')
      }
    } catch (_error) {
      showToast.error('Failed to remove symbol', 'chartink')
    } finally {
      setDeleteDialogOpen(false)
      setMappingToDelete(null)
    }
  }

  if (loading) {
    return (
      <PageRoot>
        <div className={cn('flex h-14 items-center border-b border-line px-3 xl:px-4', RULE)}>
          <Skeleton className="h-4 w-48" />
        </div>
        <div className="grid gap-4 p-3 lg:grid-cols-[384px_minmax(0,1fr)] xl:grid-cols-[432px_minmax(0,1fr)] xl:p-4">
          <Skeleton className="h-64" />
          <Skeleton className="h-48" />
        </div>
      </PageRoot>
    )
  }

  if (!strategy) {
    return null
  }

  return (
    <PageRoot fill>
      <PageBand
        title="Configure Symbols"
        description={`Add Chartink symbols to ${strategy.name} (NSE/BSE only)`}
        back={{ to: `/chartink/${strategyId}`, label: `Back to ${strategy.name}` }}
        actions={
          <Button variant="secondary" className={cn(TOUCH, TABLET)} onClick={fetchStrategy}>
            <RefreshCw />
            Refresh
          </Button>
        }
      />

      {/* Add at the left, the mappings at the right from 1024, so a new row shows without scrolling */}
      <div className="flex flex-1 flex-col lg:grid lg:grid-cols-[384px_minmax(0,1fr)] xl:grid-cols-[432px_minmax(0,1fr)]">
        {/* Add Symbols */}
        <section className={cn('border-b border-line lg:border-r lg:border-b-0', RULE)}>
          <PanelHeader title="Add Symbols" />
          <div className="space-y-3 p-3 xl:p-4">
            <p className="text-sm leading-5 text-text-2">
              Add individual symbols or bulk import from CSV (NSE/BSE exchanges, MIS/CNC products
              only)
            </p>
            <Tabs defaultValue="single">
              <TabsList className="grid w-full grid-cols-2 md:inline-flex md:w-fit">
                <TabsTrigger value="single" className="max-md:h-11">
                  <Plus />
                  Single Symbol
                </TabsTrigger>
                <TabsTrigger value="bulk" className="max-md:h-11">
                  <Upload />
                  Bulk Import
                </TabsTrigger>
              </TabsList>

              {/* Single Symbol Tab */}
              <TabsContent value="single">
                <form onSubmit={handleSingleSubmit} className="mt-2 space-y-4">
                  <div className="grid grid-cols-2 gap-4 md:max-lg:grid-cols-4">
                    {/* Symbol Search */}
                    <div className="col-span-2 space-y-2">
                      <Label>Search Symbol</Label>
                      <Popover open={searchOpen} onOpenChange={setSearchOpen}>
                        <PopoverTrigger asChild>
                          <Button
                            variant="outline"
                            role="combobox"
                            aria-expanded={searchOpen}
                            className={cn(
                              CONTROL,
                              'w-full justify-start border-edge bg-raised px-3 font-normal hover:bg-raised',
                              // A long symbol wraps and the field grows, rather than cut it off.
                              'h-auto min-h-9 py-1.5 whitespace-normal max-md:h-auto max-md:min-h-11'
                            )}
                          >
                            <Search className="text-text-3" />
                            <span
                              className={cn(
                                'min-w-0 text-left wrap-anywhere',
                                selectedSymbol ? 'font-mono text-foreground' : 'text-text-3'
                              )}
                            >
                              {selectedSymbol ? selectedSymbol.symbol : 'Search...'}
                            </span>
                          </Button>
                        </PopoverTrigger>
                        <PopoverContent
                          className="w-[300px] p-0 max-md:w-(--radix-popover-trigger-width)"
                          align="start"
                        >
                          <Command>
                            <CommandInput
                              placeholder="Search symbols..."
                              value={symbolSearch}
                              onValueChange={setSymbolSearch}
                            />
                            <CommandList>
                              <CommandEmpty>
                                {searchLoading ? 'Searching...' : 'No symbols found.'}
                              </CommandEmpty>
                              <CommandGroup>
                                {searchResults
                                  .filter((r) => r.exchange === 'NSE' || r.exchange === 'BSE')
                                  .map((result) => (
                                    <CommandItem
                                      key={`${result.symbol}-${result.exchange}`}
                                      value={result.symbol}
                                      onSelect={() => handleSymbolSelect(result)}
                                      className="min-h-11"
                                    >
                                      <div className="flex min-w-0 flex-col">
                                        <span className="font-mono font-medium wrap-anywhere">
                                          {result.symbol}
                                        </span>
                                        <span className="font-sans text-xs wrap-anywhere text-text-2">
                                          {result.name} • {result.exchange}
                                        </span>
                                      </div>
                                    </CommandItem>
                                  ))}
                              </CommandGroup>
                            </CommandList>
                          </Command>
                        </PopoverContent>
                      </Popover>
                    </div>

                    {/* Chartink Symbol */}
                    <div className="col-span-2 space-y-2">
                      <Label>Chartink Symbol</Label>
                      <Input
                        placeholder="RELIANCE"
                        value={chartinkSymbol}
                        onChange={(e) => setChartinkSymbol(e.target.value.toUpperCase())}
                        className={cn(CONTROL, 'font-mono')}
                      />
                    </div>

                    {/* Exchange */}
                    <div className="space-y-2">
                      <Label>Exchange</Label>
                      <Select
                        value={exchange}
                        onValueChange={(value) => setExchange(value as 'NSE' | 'BSE')}
                      >
                        <SelectTrigger
                          className={cn(TRIGGER, 'w-full font-mono data-placeholder:font-sans')}
                        >
                          <SelectValue placeholder="Select" />
                        </SelectTrigger>
                        <SelectContent>
                          {CHARTINK_EXCHANGES.map((ex) => (
                            <SelectItem key={ex} value={ex} className="font-mono">
                              {ex}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>

                    {/* Quantity */}
                    <div className="space-y-2">
                      <Label>Quantity</Label>
                      <Input
                        type="number"
                        min="1"
                        value={quantity}
                        onChange={(e) => setQuantity(e.target.value)}
                        placeholder="Qty"
                        className={cn(CONTROL, 'text-right font-mono')}
                      />
                    </div>

                    {/* Product Type */}
                    <div className="col-span-2 space-y-2">
                      <Label>Product</Label>
                      <Select
                        value={productType}
                        onValueChange={(value) => setProductType(value as 'MIS' | 'CNC')}
                      >
                        <SelectTrigger
                          className={cn(TRIGGER, 'w-full font-mono data-placeholder:font-sans')}
                        >
                          <SelectValue placeholder="Select" />
                        </SelectTrigger>
                        <SelectContent>
                          {CHARTINK_PRODUCTS.map((pt) => (
                            <SelectItem key={pt} value={pt} className="font-mono">
                              {pt}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>

                    <Button
                      type="submit"
                      size="lg"
                      className="col-span-2 w-full self-end max-md:h-11"
                      disabled={submitting}
                    >
                      {submitting ? 'Adding...' : 'Add Symbol'}
                    </Button>
                  </div>
                </form>
              </TabsContent>

              {/* Bulk Import Tab */}
              <TabsContent value="bulk">
                <form onSubmit={handleBulkSubmit} className="mt-2 space-y-4">
                  <div className="space-y-2">
                    <Label>CSV Data</Label>
                    <Textarea
                      placeholder="ChartinkSymbol,Exchange,Quantity,Product&#10;RELIANCE,NSE,100,CNC&#10;TATAMOTORS,BSE,50,MIS"
                      value={csvData}
                      onChange={(e) => setCsvData(e.target.value)}
                      rows={6}
                      maxLength={102400}
                      className="min-h-36 font-mono text-sm lg:min-h-60"
                    />
                    <p className="text-xs leading-4 text-text-2">
                      Format: ChartinkSymbol,Exchange,Quantity,Product (one per line, no header).
                      Max 100KB.
                      <br />
                      Exchange: NSE or BSE only | Product: MIS or CNC only
                    </p>
                  </div>

                  <div className="flex items-center gap-2">
                    <Button
                      type="submit"
                      size="lg"
                      className="max-md:h-11 max-md:flex-1"
                      disabled={submitting}
                    >
                      {submitting ? 'Importing...' : 'Import Symbols'}
                    </Button>
                    <Button
                      type="button"
                      variant="secondary"
                      size="lg"
                      className="max-md:h-11 max-md:flex-1"
                      onClick={() => setCsvData('')}
                      disabled={!csvData}
                    >
                      Clear
                    </Button>
                  </div>
                </form>
              </TabsContent>
            </Tabs>
          </div>
        </section>

        {/* Current Mappings */}
        <section className="min-w-0">
          <PanelHeader
            title="Current Symbol Mappings"
            meta={`${mappings.length} symbol${mappings.length !== 1 ? 's' : ''} configured`}
          />
          {mappings.length === 0 ? (
            <div className="py-8 text-center text-sm leading-5 text-text-2">
              <p className="font-medium text-foreground">No symbols configured yet.</p>
              <p className="text-sm">Add symbols using the Add Symbols form.</p>
            </div>
          ) : (
            <Table className="max-md:block">
              <TableHeader className="max-md:sr-only">
                <TableRow className="hover:bg-transparent">
                  <TableHead>Chartink Symbol</TableHead>
                  <TableHead className="w-22">Exchange</TableHead>
                  <TableHead className="w-24 text-right">Quantity</TableHead>
                  <TableHead className="w-22">Product</TableHead>
                  <TableHead className="w-28 text-right">Added</TableHead>
                  <TableHead className="w-16"></TableHead>
                </TableRow>
              </TableHeader>
              <TableBody className="max-md:block">
                {mappings.map((mapping) => (
                  <TableRow key={mapping.id} className={PHONE_ROW}>
                    <TableCell className="font-mono font-medium max-md:col-span-4 max-md:p-0 max-md:first:pl-0">
                      {mapping.chartink_symbol}
                    </TableCell>
                    <TableCell className="max-md:col-start-1 max-md:row-start-2 max-md:p-0">
                      <Badge variant="outline" className="font-mono">
                        {mapping.exchange}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-right font-mono max-md:col-start-3 max-md:row-start-2 max-md:p-0 max-md:text-left">
                      <span className="font-sans text-text-2 md:hidden">Quantity </span>
                      {mapping.quantity}
                    </TableCell>
                    <TableCell className="max-md:col-start-2 max-md:row-start-2 max-md:p-0">
                      <Badge variant="secondary" className="font-mono">
                        {mapping.product_type}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-right font-mono text-xs text-text-2 max-md:col-start-4 max-md:row-start-2 max-md:p-0 max-md:text-left max-md:text-sm">
                      <span className="font-sans text-text-2 md:hidden">Added </span>
                      {new Date(mapping.created_at).toLocaleDateString()}
                    </TableCell>
                    <TableCell className="text-right md:py-1 max-md:col-start-5 max-md:row-span-2 max-md:row-start-1 max-md:p-0 max-md:last:pr-0">
                      <Button
                        variant="ghost"
                        size="icon-sm"
                        className="text-loss hover:bg-loss-soft hover:text-loss max-md:size-11"
                        onClick={() => {
                          setMappingToDelete(mapping.id)
                          setDeleteDialogOpen(true)
                        }}
                        aria-label="Delete symbol mapping"
                      >
                        <Trash2 />
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </section>
      </div>

      {/* Delete Confirmation Dialog */}
      <Dialog open={deleteDialogOpen} onOpenChange={setDeleteDialogOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Remove Symbol</DialogTitle>
            <DialogDescription>
              Are you sure you want to remove this symbol from the strategy? This action cannot be
              undone.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              variant="secondary"
              className="max-md:h-11"
              onClick={() => setDeleteDialogOpen(false)}
            >
              Cancel
            </Button>
            <Button variant="destructive" className="max-md:h-11" onClick={handleDeleteMapping}>
              Remove Symbol
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </PageRoot>
  )
}
