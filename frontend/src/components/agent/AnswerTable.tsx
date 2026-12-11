import { Download } from 'lucide-react'
import {
  type ComponentProps,
  createContext,
  type ReactNode,
  type RefObject,
  useCallback,
  useContext,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import type { ExtraProps } from 'react-markdown'
import { Button } from '@/components/ui/button'
import {
  type AnswerLink,
  type AnswerTableModel,
  answerLinks,
  cellTone,
  nodeText,
  readTable,
  type TableNode,
  tableLinks,
  tableCsv,
  tableTsv,
} from '@/lib/agent/answerTable'
import { cardFileName, downloadBlob } from '@/lib/agent/cardImage'
import { cn } from '@/lib/utils'
import { CopyButton } from './CopyButton'
import { TONE } from './viz/cards'

/** The narrowest a column may be before the rows are stacked instead of squeezed or scrolled. */
export const MIN_COLUMN_PX = 96

const AnswerTextContext = createContext('')

interface TableLayout {
  model: AnswerTableModel
  stacked: boolean
}

const TableContext = createContext<TableLayout | null>(null)

/** The answer's markdown, for each table in it to find the pages it came from. */
export function AnswerLinks({ text, children }: { text: string; children: ReactNode }) {
  return <AnswerTextContext.Provider value={text}>{children}</AnswerTextContext.Provider>
}

function useWidth(): [RefObject<HTMLDivElement | null>, number] {
  const ref = useRef<HTMLDivElement | null>(null)
  const [width, setWidth] = useState(0)
  useLayoutEffect(() => {
    const node = ref.current
    if (!node) return
    setWidth(node.clientWidth)
    const observer = new ResizeObserver(() => setWidth(node.clientWidth))
    observer.observe(node)
    return () => observer.disconnect()
  }, [])
  return [ref, width]
}

function TableTools({ model, links }: { model: AnswerTableModel; links: readonly AnswerLink[] }) {
  const saveCsv = useCallback(() => {
    const csv = new Blob([`\ufeff${tableCsv(model)}`], { type: 'text/csv;charset=utf-8' })
    downloadBlob(csv, `${cardFileName(model.headers[0] || 'table', new Date())}.csv`)
  }, [model])
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 border-t border-border px-2 py-1">
      {links.length > 0 ? (
        <p className="min-w-0 text-[11px] text-muted-foreground">
          Sources:{' '}
          {links.map((link, at) => (
            <span key={link.url}>
              {at > 0 && ', '}
              <a
                href={link.url}
                target="_blank"
                rel="noreferrer noopener"
                className="underline underline-offset-2 hover:text-foreground"
              >
                {link.label}
              </a>
            </span>
          ))}
        </p>
      ) : (
        <span />
      )}
      <div className="flex items-center">
        <CopyButton text={tableTsv(model)} label="Copy the table" />
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={saveCsv}
          aria-label="Download the table as CSV"
          className="h-6 gap-1.5 px-2 text-[11px] text-muted-foreground hover:text-foreground"
        >
          <Download className="h-3 w-3" aria-hidden />
          CSV
        </Button>
      </div>
    </div>
  )
}

/**
 * A markdown table in an answer: figures right-aligned in tabular digits,
 * changes in the chart theme's green and red, and rows stacked into labelled
 * blocks when the columns would not fit side by side.
 */
export function AnswerTable({ children, node }: ComponentProps<'table'> & ExtraProps) {
  const [ref, width] = useWidth()
  const model = useMemo(() => (node ? readTable(node) : null), [node])
  const columns = model?.headers.length ?? 0
  const stacked = width > 0 && columns > 2 && columns * MIN_COLUMN_PX > width
  const layout = useMemo(() => (model ? { model, stacked } : null), [model, stacked])
  const text = useContext(AnswerTextContext)
  const start = node?.position?.start.offset
  const end = node?.position?.end.offset
  const links = useMemo(
    () =>
      start === undefined || end === undefined ? answerLinks(text) : tableLinks(text, start, end),
    [text, start, end]
  )
  return (
    <div ref={ref} className="my-3 overflow-hidden rounded-md border border-border">
      <TableContext.Provider value={layout}>
        <div className={stacked ? undefined : 'overflow-x-auto'}>
          <table
            data-stacked={stacked || undefined}
            className={cn('w-full text-xs', stacked && 'block')}
          >
            {children}
          </table>
        </div>
      </TableContext.Provider>
      {model && model.rows.length > 0 && <TableTools model={model} links={links} />}
    </div>
  )
}

export function AnswerTableHead({ children }: ComponentProps<'thead'> & ExtraProps) {
  const layout = useContext(TableContext)
  return <thead className={layout?.stacked ? 'sr-only' : undefined}>{children}</thead>
}

export function AnswerTableBody({ children }: ComponentProps<'tbody'> & ExtraProps) {
  const layout = useContext(TableContext)
  return <tbody className={layout?.stacked ? 'block' : undefined}>{children}</tbody>
}

export function AnswerTableRow({ children }: ComponentProps<'tr'> & ExtraProps) {
  const layout = useContext(TableContext)
  return (
    <tr
      className={cn(
        layout?.stacked
          ? 'block border-b border-border px-2 py-1.5 last:border-b-0'
          : '[&:last-child>td]:border-b-0'
      )}
    >
      {children}
    </tr>
  )
}

function columnOf(layout: TableLayout | null, node: TableNode | undefined): number {
  return node ? (layout?.model.columnOf.get(node) ?? -1) : -1
}

export function AnswerHeaderCell({ children, node }: ComponentProps<'th'> & ExtraProps) {
  const layout = useContext(TableContext)
  const kind = layout?.model.kinds[columnOf(layout, node)] ?? 'text'
  return (
    <th
      scope="col"
      className={cn(
        'border-b border-border bg-muted/40 px-2 py-1.5 text-[10px] leading-4 font-medium tracking-wide text-muted-foreground uppercase',
        kind === 'text' ? 'text-left' : 'text-right'
      )}
    >
      {children}
    </th>
  )
}

export function AnswerCell({ children, node }: ComponentProps<'td'> & ExtraProps) {
  const layout = useContext(TableContext)
  const column = columnOf(layout, node)
  const kind = layout?.model.kinds[column] ?? 'text'
  const tone = cellTone(kind, node ? nodeText(node) : '')
  const figure = kind !== 'text'
  if (layout?.stacked) {
    const label = layout.model.headers[column] ?? ''
    if (column === 0) {
      return <td className="block pb-0.5 font-medium text-foreground">{children}</td>
    }
    return (
      <td
        data-label={label}
        className={cn(
          'flex items-baseline justify-between gap-3 py-px',
          'before:shrink-0 before:font-sans before:text-[10px] before:tracking-wide before:text-muted-foreground before:uppercase before:content-[attr(data-label)]',
          figure && 'font-mono tabular-nums',
          tone && TONE[tone]
        )}
      >
        <span className="min-w-0 text-right [overflow-wrap:anywhere]">{children}</span>
      </td>
    )
  }
  return (
    <td
      className={cn(
        'border-b border-border px-2 py-1.5 align-top',
        figure
          ? 'text-right font-mono whitespace-nowrap tabular-nums'
          : 'text-left [overflow-wrap:anywhere]',
        tone && TONE[tone]
      )}
    >
      {children}
    </td>
  )
}
