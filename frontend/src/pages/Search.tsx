import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  ChevronLeft,
  ChevronRight,
  Copy,
  Download,
  Search as SearchIcon,
  XCircle,
} from 'lucide-react'
import { type ReactNode, useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Spinner } from '@/components/ui/page-loader'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { PHONE_QUERY } from '@/lib/breakpoints'
import { MICRO, RULE } from '@/lib/classes'
import { cn } from '@/lib/utils'
import { showToast } from '@/utils/toast'

type CopyFormat = 'exchange_symbol' | 'symbol_exchange' | 'symbol' | 'token' | 'broker_symbol'

const COPY_FORMAT_OPTIONS: { value: CopyFormat; label: string; example: string }[] = [
  { value: 'exchange_symbol', label: 'EXCHANGE:SYMBOL', example: 'NSE:RELIANCE' },
  { value: 'symbol_exchange', label: 'SYMBOL,EXCHANGE (Historify)', example: 'RELIANCE,NSE' },
  { value: 'symbol', label: 'SYMBOL only', example: 'RELIANCE' },
  { value: 'broker_symbol', label: 'Broker symbol', example: 'RELIANCE-EQ' },
  { value: 'token', label: 'Token', example: '2885' },
]

function rowKey(r: { symbol: string; exchange: string; token: string }): string {
  return `${r.exchange}:${r.symbol}:${r.token}`
}

function escapeCsvField(value: string | number | null | undefined): string {
  if (value === null || value === undefined) return ''
  const str = String(value)
  if (/[",\n\r]/.test(str)) {
    return `"${str.replace(/"/g, '""')}"`
  }
  return str
}

interface SearchResult {
  symbol: string
  brsymbol: string
  name: string
  exchange: string
  brexchange: string
  token: string
  expiry: string | null
  lotsize: number | null
  contract_value: number | null
  freeze_qty: number | null
}

type SortKey =
  | 'symbol'
  | 'brsymbol'
  | 'name'
  | 'exchange'
  | 'brexchange'
  | 'expiry'
  | 'token'
  | 'lotsize'
  | 'freeze_qty'
type SortDirection = 'asc' | 'desc'

const PAGE_SIZE_OPTIONS = [25, 50, 100, 250, 500, 'all'] as const

/** Exchange codes as sent, in a quiet mono tag. */
const TAG =
  'inline-flex h-5 items-center rounded-sm border border-line px-1.5 font-mono text-xs leading-4 text-text-2'

/** The columns a trader can sort by, in table order, with their headings. */
const SORT_COLUMNS: { key: SortKey; label: string }[] = [
  { key: 'symbol', label: 'Symbol' },
  { key: 'brsymbol', label: 'Broker Symbol' },
  { key: 'name', label: 'Name' },
  { key: 'exchange', label: 'Exchange' },
  { key: 'brexchange', label: 'Broker Exch' },
  { key: 'expiry', label: 'Expiry' },
  { key: 'token', label: 'Token' },
  { key: 'lotsize', label: 'Lot Size' },
  { key: 'freeze_qty', label: 'Freeze Qty' },
]

/** The arrow beside a heading: both ways at rest, the direction on the sorted column. */
function SortGlyph({ direction }: { direction?: SortDirection }) {
  if (direction === 'asc') return <ArrowUp className="size-3.5 text-foreground" />
  if (direction === 'desc') return <ArrowDown className="size-3.5 text-foreground" />
  return <ArrowUpDown className="size-3.5" />
}

/**
 * A column heading that sorts the table. Defined at module scope so the heading
 * keeps its identity across renders instead of being remounted on each one.
 * Figures sit at the right, so their arrow goes before the word.
 */
function SortableHeader({
  label,
  onSort,
  direction,
  numeric = false,
  className,
  children,
}: {
  label: string
  onSort: () => void
  direction?: SortDirection
  numeric?: boolean
  className?: string
  /** A second heading stacked into this column, such as Broker Symbol below 1280. */
  children?: ReactNode
}) {
  return (
    <TableHead
      className={cn(
        'cursor-pointer select-none hover:text-foreground',
        direction && 'text-foreground',
        numeric && 'text-right',
        className
      )}
      onClick={onSort}
    >
      <div
        className={cn(
          'flex items-center gap-1',
          numeric && 'flex-row-reverse',
          children && 'flex-wrap gap-y-1'
        )}
      >
        {label}
        <SortGlyph direction={direction} />
        {children}
      </div>
    </TableHead>
  )
}

export default function Search() {
  const [searchParams] = useSearchParams()
  const [results, setResults] = useState<SearchResult[]>([])
  const [total, setTotal] = useState<number | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [sortKey, setSortKey] = useState<SortKey | null>(null)
  const [sortDirection, setSortDirection] = useState<SortDirection>('asc')
  const [currentPage, setCurrentPage] = useState(1)
  const [pageSize, setPageSize] = useState<number | 'all'>(25)
  const [selected, setSelected] = useState<Set<string>>(() => new Set())
  const [copyFormat, setCopyFormat] = useState<CopyFormat>('exchange_symbol')
  // Download CSV sits on the phone's first toolbar line and at the end of the
  // row from 768; it is mounted where it is drawn so Tab follows the screen.
  // Below 768 the results are rows and the toolbar is two lines.
  const phone = useMediaQuery(PHONE_QUERY)

  // The results follow the address: the search runs for the parameters in
  // the URL, again if they change, and a reply for parameters that have since
  // changed is dropped rather than shown.
  const query = searchParams.toString()
  // react-doctor-disable-next-line react-doctor/no-fetch-in-effect -- every reply is checked against cancelled, which the cleanup sets, so a superseded search never lands
  useEffect(() => {
    let cancelled = false
    const urlParams = new URLSearchParams(query)
    const fetchResults = async () => {
      setIsLoading(true)
      setError(null)
      try {
        // Build URL with all search params - use the API endpoint
        const params = new URLSearchParams()
        const symbol = urlParams.get('symbol')
        const exchange = urlParams.get('exchange')
        const underlying = urlParams.get('underlying')
        const expiry = urlParams.get('expiry')
        const instrumenttype = urlParams.get('instrumenttype')
        const strike_min = urlParams.get('strike_min')
        const strike_max = urlParams.get('strike_max')
        const strikes_atm = urlParams.get('strikes_atm')

        // Use 'q' parameter for the API endpoint
        if (symbol) params.append('q', symbol)
        if (exchange) params.append('exchange', exchange)
        if (underlying) params.append('underlying', underlying)
        if (expiry) params.append('expiry', expiry)
        if (instrumenttype) params.append('instrumenttype', instrumenttype)
        if (strike_min) params.append('strike_min', strike_min)
        if (strike_max) params.append('strike_max', strike_max)
        if (strikes_atm) params.append('strikes_atm', strikes_atm)

        // Use the API search endpoint which returns JSON
        const response = await fetch(`/search/api/search?${params.toString()}`, {
          credentials: 'include',
        })

        if (cancelled) return
        if (response.ok) {
          const data = await response.json()
          if (cancelled) return
          const rows = data.results || []
          setResults(rows)
          setTotal(typeof data.total === 'number' ? data.total : rows.length)
        } else if (response.status === 401 || response.status === 403) {
          setError('Session expired. Please log in again.')
          showToast.error('Session expired. Please log in again.', 'system')
          setResults([])
        } else {
          setError('Search failed. Please try again.')
          showToast.error('Failed to search symbols', 'system')
          setResults([])
        }
      } catch (_err) {
        if (cancelled) return
        setError('Failed to search symbols. Please check your connection.')
        showToast.error('Failed to search symbols', 'system')
        setResults([])
      } finally {
        // react-doctor-disable-next-line react-doctor/no-loading-flag-reset-outside-finally -- it is in finally; a cancelled run skips it because the newer run that replaced it set the flag and clears it itself, so clearing it here would hide that run's spinner
        if (!cancelled) setIsLoading(false)
      }
    }
    fetchResults()
    return () => {
      cancelled = true
    }
  }, [query])

  const copyToClipboard = (text: string) => {
    navigator.clipboard
      .writeText(text)
      .then(() => {
        showToast.success('Symbol copied to clipboard', 'clipboard')
      })
      .catch(() => {
        showToast.error('Failed to copy symbol', 'clipboard')
      })
  }

  const handleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortDirection(sortDirection === 'asc' ? 'desc' : 'asc')
    } else {
      setSortKey(key)
      setSortDirection('asc')
    }
  }

  const sortedResults = useMemo(() => {
    if (!sortKey) return results

    return [...results].sort((a, b) => {
      const aVal = a[sortKey]
      const bVal = b[sortKey]

      // Handle numeric sorting
      if (['lotsize', 'token', 'freeze_qty'].includes(sortKey)) {
        const aNum = parseFloat(String(aVal ?? 0).replace(/[^0-9.-]/g, '')) || 0
        const bNum = parseFloat(String(bVal ?? 0).replace(/[^0-9.-]/g, '')) || 0
        return sortDirection === 'asc' ? aNum - bNum : bNum - aNum
      }

      // Handle string sorting
      const aStr = String(aVal ?? '')
      const bStr = String(bVal ?? '')
      return sortDirection === 'asc' ? aStr.localeCompare(bStr) : bStr.localeCompare(aStr)
    })
  }, [results, sortKey, sortDirection])

  const paginatedResults = useMemo(() => {
    if (pageSize === 'all') return sortedResults
    const start = (currentPage - 1) * pageSize
    return sortedResults.slice(start, start + pageSize)
  }, [sortedResults, currentPage, pageSize])

  const totalPages = useMemo(() => {
    if (pageSize === 'all') return 1
    return Math.ceil(sortedResults.length / pageSize)
  }, [sortedResults.length, pageSize])

  const showingStart = pageSize === 'all' ? 1 : (currentPage - 1) * pageSize + 1
  const showingEnd =
    pageSize === 'all'
      ? sortedResults.length
      : Math.min(currentPage * (pageSize as number), sortedResults.length)

  const allOnPageSelected =
    paginatedResults.length > 0 && paginatedResults.every((r) => selected.has(rowKey(r)))
  const someOnPageSelected =
    paginatedResults.some((r) => selected.has(rowKey(r))) && !allOnPageSelected

  const toggleRow = (r: SearchResult) => {
    const key = rowKey(r)
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  const togglePageSelection = () => {
    setSelected((prev) => {
      const next = new Set(prev)
      if (allOnPageSelected) {
        for (const r of paginatedResults) next.delete(rowKey(r))
      } else {
        for (const r of paginatedResults) next.add(rowKey(r))
      }
      return next
    })
  }

  const formatRow = (r: SearchResult, format: CopyFormat): string => {
    switch (format) {
      case 'exchange_symbol':
        return `${r.exchange}:${r.symbol}`
      case 'symbol_exchange':
        return `${r.symbol},${r.exchange}`
      case 'symbol':
        return r.symbol
      case 'broker_symbol':
        return r.brsymbol
      case 'token':
        return r.token
      default:
        return r.symbol
    }
  }

  const copyRows = (rows: SearchResult[], format: CopyFormat) => {
    if (rows.length === 0) {
      showToast.error('Nothing to copy', 'clipboard')
      return
    }
    const text = rows.map((r) => formatRow(r, format)).join('\n')
    navigator.clipboard
      .writeText(text)
      .then(() => {
        showToast.success(
          `Copied ${rows.length} ${rows.length === 1 ? 'row' : 'rows'}`,
          'clipboard'
        )
      })
      .catch(() => {
        showToast.error('Failed to copy', 'clipboard')
      })
  }

  const copySelected = () => {
    const rows = sortedResults.filter((r) => selected.has(rowKey(r)))
    copyRows(rows, copyFormat)
  }

  const copyAllVisible = () => {
    copyRows(sortedResults, copyFormat)
  }

  const clearSelection = () => setSelected(new Set())

  const downloadCSV = () => {
    const rows =
      selected.size > 0 ? sortedResults.filter((r) => selected.has(rowKey(r))) : sortedResults
    if (rows.length === 0) {
      showToast.error('Nothing to download', 'system')
      return
    }
    const headers = [
      'symbol',
      'brsymbol',
      'name',
      'exchange',
      'brexchange',
      'expiry',
      'token',
      'lotsize',
      'contract_value',
      'freeze_qty',
    ]
    const lines = [headers.join(',')]
    for (const r of rows) {
      lines.push(
        [
          r.symbol,
          r.brsymbol,
          r.name,
          r.exchange,
          r.brexchange,
          r.expiry,
          r.token,
          r.lotsize,
          r.contract_value,
          r.freeze_qty,
        ]
          .map(escapeCsvField)
          .join(',')
      )
    }
    const csv = lines.join('\n')
    // BOM so Excel detects UTF-8 correctly when the user opens the file
    const blob = new Blob(['﻿', csv], { type: 'text/csv;charset=utf-8;' })
    const url = URL.createObjectURL(blob)
    const ts = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19)
    const a = document.createElement('a')
    a.href = url
    a.download = `openalgo-search-${ts}.csv`
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    URL.revokeObjectURL(url)
    showToast.success(`Downloaded ${rows.length} ${rows.length === 1 ? 'row' : 'rows'}`, 'system')
  }

  const sortableHeader = (
    column: SortKey,
    label: string,
    numeric = false,
    className?: string,
    stacked?: ReactNode
  ) => (
    <SortableHeader
      label={label}
      onSort={() => handleSort(column)}
      direction={sortKey === column ? sortDirection : undefined}
      numeric={numeric}
      className={className}
    >
      {stacked}
    </SortableHeader>
  )

  const lotSize = (row: SearchResult) =>
    row.contract_value != null && row.contract_value !== 1
      ? row.contract_value
      : (row.lotsize ?? '--')

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-16 text-text-2">
        <Spinner size={24} />
      </div>
    )
  }

  const downloadCsv = (
    <div className="md:ml-auto">
      <Button
        variant="outline"
        size="sm"
        onClick={downloadCSV}
        disabled={sortedResults.length === 0}
        title={
          selected.size > 0
            ? `Download ${selected.size} selected rows as CSV`
            : 'Download all rows as CSV'
        }
        className="max-md:h-11 max-md:px-[15px] max-md:text-sm"
      >
        <Download />
        Download CSV{selected.size > 0 ? ` (${selected.size})` : ''}
      </Button>
    </div>
  )

  const emptyRow = error ? (
    <span className="inline-flex items-center gap-2 text-loss">
      <XCircle className="size-4" />
      {error}
    </span>
  ) : (
    'No results found'
  )

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      {/* Header */}
      <div
        className={cn(
          'flex min-h-12 items-center justify-between gap-3 border-b border-line px-3 py-2 md:min-h-14 xl:px-4',
          RULE
        )}
      >
        <h1 className="sr-only">Search Results</h1>
        <div className="flex min-w-0 items-baseline gap-2">
          <span className={MICRO}>Found</span>
          <span className="font-mono text-2xl leading-8 font-medium text-foreground">
            {total !== null ? total.toLocaleString() : results.length.toLocaleString()}
          </span>
          <span className="truncate text-sm leading-5 text-text-2 max-md:hidden">
            matching symbols
          </span>
        </div>
        <Button asChild className="max-md:h-11 max-md:px-[15px]">
          <Link to="/search/token">
            <SearchIcon />
            New Search
          </Link>
        </Button>
      </div>

      {/* Toolbar: copy + CSV. On a phone the selection and Download CSV share the first line. */}
      <div
        className={cn(
          'flex min-h-10 flex-wrap items-center gap-x-4 gap-y-2 border-b border-line px-3 py-1.5 max-md:grid max-md:grid-cols-[minmax(0,1fr)_auto] max-md:py-3 xl:px-4',
          RULE
        )}
      >
        <div className="flex h-7 items-center gap-2 text-sm max-md:h-11">
          <span>
            <span className="font-mono font-medium">{selected.size}</span>
            <span className="text-text-2"> selected</span>
          </span>
          {selected.size > 0 ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={clearSelection}
              className="max-md:h-11 max-md:px-3 max-md:text-sm"
            >
              Clear
            </Button>
          ) : null}
        </div>

        {phone && downloadCsv}

        <div className="flex flex-wrap items-center gap-2 max-md:col-span-2 max-md:grid max-md:grid-cols-2">
          <Select value={copyFormat} onValueChange={(v) => setCopyFormat(v as CopyFormat)}>
            <SelectTrigger
              size="sm"
              className="w-56 max-md:col-span-2 max-md:w-full max-md:data-[size=sm]:h-11 max-md:data-[size=sm]:text-sm"
            >
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {COPY_FORMAT_OPTIONS.map((opt) => (
                <SelectItem key={opt.value} value={opt.value}>
                  {opt.label} <span className="text-text-3">({opt.example})</span>
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Button
            variant="outline"
            size="sm"
            onClick={copySelected}
            disabled={selected.size === 0}
            title="Copy selected rows to clipboard"
            className="max-md:h-11 max-md:text-sm"
          >
            <Copy />
            Copy selected
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={copyAllVisible}
            disabled={sortedResults.length === 0}
            title="Copy all rows currently displayed (after filters/sort)"
            className="max-md:h-11 max-md:text-sm"
          >
            <Copy />
            Copy all
          </Button>
        </div>

        {!phone && downloadCsv}
      </div>

      {/* Results table from 768; below that only the rows are mounted, so each result
          and its checkbox exist once */}
      {!phone && (
        <Table>
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead className="w-10 xl:w-12">
                <Checkbox
                  checked={allOnPageSelected ? true : someOnPageSelected ? 'indeterminate' : false}
                  onCheckedChange={togglePageSelection}
                  aria-label="Select all rows on this page"
                />
              </TableHead>
              {/* Below 1280 Broker Symbol stacks under Symbol, heading and cell, and keeps its
                  sort; below 1024 its heading takes a second line so the table fits. */}
              {sortableHeader(
                'symbol',
                'Symbol',
                false,
                undefined,
                <span
                  className="hidden items-center gap-1 hover:text-foreground max-lg:basis-full max-xl:inline-flex lg:ml-3"
                  onClick={(event) => {
                    event.stopPropagation()
                    handleSort('brsymbol')
                  }}
                >
                  Broker Symbol
                  <SortGlyph direction={sortKey === 'brsymbol' ? sortDirection : undefined} />
                </span>
              )}
              {sortableHeader('brsymbol', 'Broker Symbol', false, 'max-xl:hidden')}
              {sortableHeader('name', 'Name')}
              {sortableHeader('exchange', 'Exchange')}
              {sortableHeader('brexchange', 'Broker Exch')}
              {sortableHeader('expiry', 'Expiry')}
              {sortableHeader('token', 'Token')}
              {sortableHeader('lotsize', 'Lot Size', true)}
              {sortableHeader('freeze_qty', 'Freeze Qty', true)}
            </TableRow>
          </TableHeader>
          <TableBody>
            {paginatedResults.length === 0 ? (
              <TableRow className="hover:bg-transparent">
                <TableCell colSpan={10} className="py-8 text-center text-text-2">
                  {emptyRow}
                </TableCell>
              </TableRow>
            ) : (
              paginatedResults.map((row) => {
                const isSelected = selected.has(rowKey(row))
                return (
                  <TableRow key={rowKey(row)} data-state={isSelected ? 'selected' : undefined}>
                    <TableCell className="w-10 py-1 xl:w-12">
                      <Checkbox
                        checked={isSelected}
                        onCheckedChange={() => toggleRow(row)}
                        aria-label={`Select ${row.symbol}`}
                      />
                    </TableCell>
                    <TableCell className="py-1">
                      <div className="flex items-center gap-1">
                        <span className="font-mono font-semibold">{row.symbol}</span>
                        <Button
                          variant="ghost"
                          size="icon-xs"
                          className="text-text-3"
                          onClick={() => copyToClipboard(row.symbol)}
                          title="Copy symbol"
                          aria-label="Copy symbol"
                        >
                          <Copy className="size-3.5" />
                        </Button>
                      </div>
                      <div className="font-mono text-xs leading-4 text-text-2 xl:hidden">
                        {row.brsymbol}
                      </div>
                    </TableCell>
                    <TableCell className="py-1 font-mono text-text-2 max-xl:hidden">
                      {row.brsymbol}
                    </TableCell>
                    <TableCell className="max-w-[200px] py-1 whitespace-normal text-text-2 [overflow-wrap:anywhere] lg:max-xl:max-w-[140px]">
                      {row.name}
                    </TableCell>
                    <TableCell className="py-1">
                      <span className={TAG}>{row.exchange}</span>
                    </TableCell>
                    <TableCell className="py-1">
                      <span className={TAG}>{row.brexchange}</span>
                    </TableCell>
                    <TableCell className="py-1 font-mono text-text-2">
                      {row.expiry || '--'}
                    </TableCell>
                    <TableCell className="py-1 font-mono">{row.token}</TableCell>
                    <TableCell className="py-1 text-right font-mono">{lotSize(row)}</TableCell>
                    <TableCell className="py-1 text-right font-mono">
                      {row.freeze_qty ?? '--'}
                    </TableCell>
                  </TableRow>
                )
              })
            )}
          </TableBody>
        </Table>
      )}

      {/* Results as rows on a phone, with the sort the table headings give from 768 */}
      {phone && (
        <div>
          <div
            className={cn(
              'flex h-11 items-center gap-3 border-b border-line bg-raised pr-1 pl-3',
              RULE
            )}
          >
            <Checkbox
              checked={allOnPageSelected ? true : someOnPageSelected ? 'indeterminate' : false}
              onCheckedChange={togglePageSelection}
              aria-label="Select all rows on this page"
            />
            <span className={cn(MICRO, 'flex-1')}>
              {SORT_COLUMNS.find((column) => column.key === sortKey)?.label ?? 'Symbol'}
            </span>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="ghost" className="h-11 px-3 text-sm text-foreground">
                  <SortGlyph direction={sortKey ? sortDirection : undefined} />
                  Sort
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-52">
                {SORT_COLUMNS.map((column) => (
                  <DropdownMenuItem
                    key={column.key}
                    onSelect={() => handleSort(column.key)}
                    className="h-11 justify-between"
                  >
                    {column.label}
                    {sortKey === column.key ? <SortGlyph direction={sortDirection} /> : null}
                  </DropdownMenuItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
          {paginatedResults.length === 0 ? (
            <p className="px-3 py-8 text-center text-sm text-text-2">{emptyRow}</p>
          ) : (
            <ul>
              {paginatedResults.map((row) => {
                const isSelected = selected.has(rowKey(row))
                return (
                  <li
                    key={rowKey(row)}
                    className={cn(
                      'flex items-center gap-3 border-b border-grid py-2 pr-1 pl-3',
                      isSelected && 'bg-pressed shadow-[inset_2px_0_0_0_var(--color-brand)]'
                    )}
                  >
                    <Checkbox
                      checked={isSelected}
                      onCheckedChange={() => toggleRow(row)}
                      aria-label={`Select ${row.symbol}`}
                    />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-start justify-between gap-2">
                        <span className="min-w-0 font-mono text-sm leading-5 font-semibold [overflow-wrap:anywhere]">
                          {row.symbol}
                        </span>
                        <span className={TAG}>{row.exchange}</span>
                      </div>
                      <p className="flex flex-wrap items-center gap-x-2 text-xs leading-5 text-text-2">
                        <span className="min-w-0 font-mono [overflow-wrap:anywhere]">
                          {row.brsymbol}
                        </span>
                        <span className={TAG}>{row.brexchange}</span>
                        <span className="min-w-0 [overflow-wrap:anywhere]">{row.name}</span>
                      </p>
                      <p className="flex flex-wrap gap-x-3 text-xs leading-5 text-text-3">
                        {row.expiry ? (
                          <span>
                            Expiry <span className="font-mono text-foreground">{row.expiry}</span>
                          </span>
                        ) : null}
                        <span>
                          Token <span className="font-mono text-foreground">{row.token}</span>
                        </span>
                        <span>
                          Lot Size <span className="font-mono text-foreground">{lotSize(row)}</span>
                        </span>
                        <span>
                          Freeze Qty{' '}
                          <span className="font-mono text-foreground">
                            {row.freeze_qty ?? '--'}
                          </span>
                        </span>
                      </p>
                    </div>
                    <Button
                      variant="ghost"
                      size="icon-touch"
                      className="shrink-0 text-text-3"
                      onClick={() => copyToClipboard(row.symbol)}
                      title="Copy symbol"
                      aria-label="Copy symbol"
                    >
                      <Copy />
                    </Button>
                  </li>
                )
              })}
            </ul>
          )}
        </div>
      )}

      {/* Pagination */}
      {results.length > 25 && (
        <div
          className={cn(
            'flex flex-col items-center justify-between gap-2 border-t border-line px-3 py-2 sm:flex-row xl:px-4',
            RULE
          )}
        >
          <div className="text-xs leading-4 text-text-2">
            Showing {showingStart} to {showingEnd} of {sortedResults.length} results
          </div>
          <div className="flex items-center gap-2">
            <Button
              variant="outline"
              size="icon-sm"
              onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
              disabled={currentPage === 1}
              className="max-md:size-11"
            >
              <ChevronLeft />
            </Button>
            <span className="px-2 text-xs leading-4 max-md:text-sm">
              Page {currentPage} of {totalPages}
            </span>
            <Button
              variant="outline"
              size="icon-sm"
              onClick={() => setCurrentPage((p) => Math.min(totalPages, p + 1))}
              disabled={currentPage >= totalPages}
              className="max-md:size-11"
            >
              <ChevronRight />
            </Button>
          </div>
          <Select
            value={String(pageSize)}
            onValueChange={(v) => {
              setPageSize(v === 'all' ? 'all' : Number(v))
              setCurrentPage(1)
            }}
          >
            <SelectTrigger size="sm" className="w-36 max-md:data-[size=sm]:h-11">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {PAGE_SIZE_OPTIONS.map((opt) => (
                <SelectItem key={opt} value={String(opt)}>
                  {opt === 'all' ? 'Show All' : `${opt} per page`}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      )}
    </div>
  )
}
